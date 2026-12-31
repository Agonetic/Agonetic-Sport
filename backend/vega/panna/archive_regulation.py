"""Backfill independently reviewed archive splits with a bound, read-only preview."""

from collections import Counter, defaultdict
import hashlib
import json
import re

import psycopg

from ..archive_regulation import reviewed
from .missing_shot_periods import _LOCK


# One lookup per reviewed (season, archive key). Never walk the archive looking
# for a matching club name. Outside sources and manual selections retain control.
_FIELDS = """
SELECT m.id,m.revision,m.season_id,m.competition_season_id,m.archive_key,
       m.home_team_id,m.away_team_id,m.home_score_ht,m.away_score_ht,
       m.home_score_90,m.away_score_90,m.status::text,m.source::text,cs.archive_key,m.match_date::text,
       m.home_team_name,m.away_team_name,m.home_score,m.away_score,m.home_score_et,m.away_score_et,
       m.home_penalty_score,m.away_penalty_score,m.date_unverified,m.decided_on_penalties,
       m.computed_shootout IS NOT NULL
       OR EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id=m.id AND a.season_id=m.season_id)
       OR EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id OR r.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.match_score_selections s WHERE s.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id AND f.family='summary'
                   AND f.provider IN ('pitchapi','opta'))
       OR EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match' AND p.entity_id=m.id
                   AND p.provider IN ('pitchapi','opta') AND p.is_current IS NOT FALSE)
"""
_EDITION = """JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
"""
_SHEETS = _FIELDS + """FROM unnest(%s::smallint[], %s::text[]) k(sid, key)
JOIN core.matches m ON m.season_id=k.sid AND m.archive_key=k.key AND m.archive_key IS NOT NULL
""" + _EDITION + "ORDER BY m.id\n"
_BY_ID = _FIELDS + "FROM core.matches m\n" + _EDITION + "WHERE m.id=ANY(%s::int[]) ORDER BY m.id\n"
_GOALS = """
SELECT match_id,source_minute,score_home,score_away,team_id,score_disagreement,minute,minute_added,period::text,seq
FROM core.match_events
WHERE season_id=%s AND match_id=ANY(%s) AND event_type='goal'
ORDER BY match_id,seq
"""


def _digest(items):
    return hashlib.sha256(json.dumps(items, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _reason(row, sheet):
    _, _, _, _, _, home, away, ht, at, hr, ar, status, source, edition, day, h, a, fh, fa, eh, ea, ph, pa, undated, pens, protected = row
    if protected:
        return "protected"
    if (status != "finished" or undated or pens or (home is not None and home == away)
            or (source, edition, day, h, a) != tuple(sheet[x] for x in ("provider", "edition", "date", "home", "away"))
            or [fh, fa] != sheet["final"] or [eh, ea] != sheet["final"]
            or [ph, pa] != (sheet["kicks"] or [None, None])):
        return "changed"
    if (ht is None) != (at is None) or (ht is not None and (ht > sheet["regulation"][0] or at > sheet["regulation"][1])):
        return "half_time"
    if hr is not None or ar is not None:
        return "known" if [hr, ar] == sheet["regulation"] else "existing_score"


def _same_goals(row, sheet, goals):
    timeline = sheet["evidence"]["timeline"]
    if len(goals) != len(timeline):
        return False
    last_home = 0
    for i, ((minute, h, a), (raw, left, right, team, disputed, clock, added, period, seq)) in enumerate(zip(timeline, goals)):
        expected = row[5] if h > last_home else row[6]
        # A typed period is additional evidence. In particular 90+4 is
        # regulation even when a goal in extra time has an earlier clock.
        allowed = ("first_half", "second_half") if i < sum(sheet["regulation"]) else ("extra_time",)
        parts = re.fullmatch(r"\s*(\d{1,3})(?:\s*\+\s*(\d{1,2}))?\s*'?\s*", minute)
        if (not parts or disputed or seq != i or (minute, h, a) != (raw, left, right)
                or (period is not None and period not in allowed)
                or (team is not None and team != expected)
                or (clock, added) != (int(parts[1]), int(parts[2]) if parts[2] else None)):
            return False
        last_home = h
    return True


def _plan(conn, *, lock):
    book = reviewed()
    rows = conn.execute(_SHEETS + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""),
                        ([sheet["season"] for sheet in book.values()], list(book))).fetchall()
    held = Counter()
    changes = []
    observations = {}
    by_season = defaultdict(list)
    for row in rows:
        sheet = book[row[4]]
        reason = _reason(row, sheet)
        if reason:
            held[reason] += 1
        else:
            by_season[row[2]].append(row)
    for season, candidates in sorted(by_season.items()):
        goals = defaultdict(list)
        for mid, *goal in conn.execute(_GOALS + (" FOR SHARE" if lock else ""), (season, [row[0] for row in candidates])):
            goals[mid].append(goal)
        for row in candidates:
            sheet = book[row[4]]
            if _same_goals(row, sheet, goals[row[0]]):
                observations[row[0]] = goals[row[0]]
                changes.append((*row[:9], *sheet["regulation"]))
            else:
                held["changed_goals"] += 1
    changes.sort()
    report = dict(status="ok", matches=len(changes), known=held.pop("known", 0), held=dict(held), absent=len(book)-len(rows),
                  targets_sha256=_digest([[r[0], r[4], *r[-2:]] for r in changes]),
                  plan_sha256=_digest([book, changes, observations]))
    return report, changes


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    if (dry_run and (at_most is not None or plan_sha256 is not None)) or (not dry_run and (
            type(at_most) is not int or not 1 <= at_most <= 2000 or not re.fullmatch("[0-9a-f]{64}", plan_sha256 or ""))):
        return {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='2s'")
            if dry_run:
                conn.execute("SET TRANSACTION READ ONLY")
            elif not conn.execute(f"""SELECT pg_try_advisory_xact_lock({_LOCK})
                                    AND pg_try_advisory_xact_lock(hashtext('vega.archives.apply'))""").fetchone()[0]:
                return {"status": "locked"}
            report, changes = _plan(conn, lock=not dry_run)
            report.update(dry_run=dry_run, updated=0)
            if dry_run:
                return report
            if report["plan_sha256"] != plan_sha256 or len(changes) > at_most:
                return report | {"status": "plan_changed"}
            if not changes:
                return report
            result = conn.execute("""
                UPDATE core.matches m SET home_score_90=v.h,away_score_90=v.a,revision=m.revision+1,updated_at=now()
                FROM unnest(%s::int[],%s::smallint[],%s::smallint[]) v(mid,h,a)
                WHERE m.id=v.mid AND m.home_score_90 IS NULL AND m.away_score_90 IS NULL
                RETURNING m.id,m.home_score_90,m.away_score_90""",
                ([row[0] for row in changes], [row[-2] for row in changes], [row[-1] for row in changes]))
            if sorted(result.fetchall()) != [(row[0], *row[-2:]) for row in changes]:
                raise RuntimeError("archive rows changed under lock")
            conn.execute("""
                INSERT INTO ops.resource_versions(resource_kind, resource_id)
                SELECT 'archive_season',sid FROM unnest(%s::int[]) AS t(sid) ORDER BY sid
                ON CONFLICT (resource_kind,resource_id) DO UPDATE SET
                    version=ops.resource_versions.version+1, updated_at=now()""",
                (sorted({row[2] for row in changes}),))
            return report | {"updated": len(changes)}
    except psycopg.errors.LockNotAvailable:
        return {"status": "locked"}
