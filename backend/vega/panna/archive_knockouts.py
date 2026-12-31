"""Reviewed second-leg scores on archive sheets with restored club identities.

The edition id and first-leg pair refer to the return fixture, in its order.
A shoot-out is not evidence that extra time was played. Those rows have their
own match reports. For the other ties, reuse the reviewed regulation ledger.
"""

from collections import Counter, defaultdict
from functools import cache
import hashlib
import json
from pathlib import Path
import re
from typing import NamedTuple

from .. import archive_regulation
from . import archive_sides as sides


BOOK = Path(__file__).resolve().parents[1] / "sources/data/reviewed_archive_knockouts.json"
_PROOF = "a9f70cfc3b62880341f8e2f14d9d89273bd984db7599b0ed26c8d3a2193937fa"
_COLUMNS = ("home_score_90", "away_score_90", "home_score_et", "away_score_et", "home_penalty_score", "away_penalty_score")


class Record(NamedTuple):
    sheet: sides.Sheet
    edition_id: int
    provider: str
    owners: tuple
    phases: tuple


@cache
def _book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed knockout scores")
    data = json.loads(raw)
    registry = sides._book()
    records = {}
    anchors = {}
    for key, entry in data["matches"].items():
        sheet = registry["sheets"][key]
        provider = "worldclub" if sheet.edition.startswith("g:") else "engsoccerdata"
        owners = tuple(registry["clubs"][k].owner for k in sides._keys(key, sheet))
        anchors[key] = [sheet, owners]
        first, regular, final, kicks = (entry[k] for k in ("first", "regulation", "final", "kicks"))
        if (len(set((*owners, sheet.legacy))) != 3 or len(sheet.lines) != sum(final)
                or final != [sheet.beneficiaries.count(s) for s in "ha"]
                or regular != [sheet.beneficiaries[:sum(regular)].count(s) for s in "ha"]
                or first[0] + regular[0] != first[1] + regular[1]):
            raise ValueError("conflicting knockout result")
        prior = archive_regulation.reviewed().get(key)
        if kicks is None:
            if (not prior or regular == final or
                    (prior["provider"], prior["edition"], prior["season"], prior["date"], prior["home"], prior["away"],
                     prior["regulation"], prior["final"], prior["kicks"], prior["evidence"]["goals"]["lines"])
                    != (provider, sheet.edition, sheet.season, key.split(":")[2], sheet.home, sheet.away,
                        regular, final, None, sheet.lines)):
                raise ValueError("knockout differs from reviewed regulation sheet")
        elif (prior or regular != final or kicks[0] == kicks[1] or len(entry["urls"]) < 2):
            raise ValueError("incomplete or conflicting shoot-out evidence")
        phases = (*regular, *final, *(kicks or [None, None]))
        records[key] = Record(sheet, entry["edition_id"], provider, owners, phases)
    if sides._digest(anchors) != data["sides_sha256"]:
        raise ValueError("knockout club or goal evidence changed")
    return records


def replay_hold(key, mid, revision, before, row):
    """Ordinary reimports cannot fill just the shoot-out or just the extra-time pair."""
    record = _book().get(key)
    if not record:
        return
    stored = before["row"]
    if (mid != record.sheet.mid or revision != 3 or stored["decided_on_penalties"] is not None
            or stored["competition_season_id"] != str(record.edition_id)
            or (stored["home_team_id"], stored["away_team_id"]) != tuple(map(str, record.owners))
            or (stored["home_team_name"], stored["away_team_name"]) != (record.sheet.home, record.sheet.away)
            or stored["source"] != record.provider or stored["match_date"] != key.split(":")[2]
            or stored["status"] != "finished" or stored["date_unverified"] is not None
            or row["decided_on_penalties"] and record.phases[4] is None):
        return "reviewed_knockout"
    for column, score in zip(_COLUMNS, record.phases):
        if stored[column] != (None if score is None else str(score)) or row[column] not in (None, score):
            return "reviewed_knockout"
    # The reviewed published observation is complete. An omission is harmless
    # only on this very fixture, whose sides and full goal list are also checked.
    row.update(zip(_COLUMNS, record.phases))
    row["decided_on_penalties"] = None


_SHEETS = """
SELECT m.id,m.season_id,m.archive_key,m.revision,m.competition_season_id,m.xmin::text,
       m.home_team_id,m.away_team_id,m.home_team_name,m.away_team_name,
       m.home_score,m.away_score,m.source::text,cs.archive_key,cs.archive_country,m.match_date::text,
       m.status IS DISTINCT FROM 'finished' OR m.date_unverified IS NOT NULL
       OR m.decided_on_penalties IS NOT NULL OR m.computed_shootout IS NOT NULL
       OR m.home_score_ht IS NOT NULL OR m.away_score_ht IS NOT NULL
       OR EXISTS (SELECT 1 FROM core.archive_match_attestations a
                  WHERE a.match_id=m.id OR a.former_id=m.id OR (a.season_id=m.season_id AND a.former_key=m.archive_key))
       OR EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id OR r.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.match_score_selections s WHERE s.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.team_side_corrections a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match' AND p.entity_id=m.id
                  AND p.provider IN ('pitchapi','opta')),
       m.home_score_90,m.away_score_90,m.home_score_et,m.away_score_et,m.home_penalty_score,m.away_penalty_score
FROM core.matches m JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
WHERE m.id=ANY(%s::integer[]) ORDER BY m.id
"""


def _reason(row, record):
    if (not record or row[4] != record.edition_id or sides._reason(row[:17], record.sheet) != "known"):
        return "fixture"
    if row[16]:
        return "protected"
    if row[3] == 2 and row[17:] == (None,) * len(_COLUMNS):
        return None
    if row[3] == 3 and row[17:] == record.phases:
        return "known"
    return "revision_or_phases"


def _events_agree(key, record, events):
    sheet = record.sheet
    # The digest binds sequence, both clocks, added time, player and running
    # scores. Only the beneficiary has changed since the one-label sheet.
    if len(events) != len(sheet.lines) or sides._digest([e[:7] for e in events]) != sheet.goals_sha256:
        return False
    if record.phases[4] is None:
        timeline = archive_regulation.reviewed()[key]["evidence"]["timeline"]
        if [[e[1], e[5], e[6]] for e in events] != timeline:
            return False
    score = [0, 0]
    for seq, (event, beneficiary) in enumerate(zip(events, sheet.beneficiaries)):
        side = "ha".index(beneficiary)
        score[side] += 1
        if event[0] != seq or event[5:9] != (*score, record.owners[side], False):
            return False
    return True


class Patch(NamedTuple):
    mid: int
    season: int
    key: str
    phases: tuple

    @property
    def revision(self):
        return 2  # Immediately after the two-club repair.


def _plan(conn, *, lock):
    book = _book()
    rows = conn.execute(_SHEETS + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""),
                        (sorted(r.sheet.mid for r in book.values()),)).fetchall()
    held, candidates = Counter(), []
    for row in rows:
        record = book.get(row[2])
        reason = _reason(row, record)
        if reason and reason != "known":
            held[reason] += 1
        else:
            candidates.append((row, record.sheet))
    owners = sides._owners(conn, candidates, lock) if candidates else {}
    # _owners also recognizes an old one-label key without a witness. Once
    # the row has two clubs, row[8] is the home name, so accepting mere key
    # presence would also accept that key on a renamed old owner.
    witnessed = {alias for alias, proof in owners.items()
                 if isinstance(proof, tuple) and proof[1][0] == sides._book()["clubs"][alias].witness}
    seasons = defaultdict(list)
    for row, sheet in candidates:
        if all(k in witnessed for k in sides._keys(row[2], sheet)):
            seasons[sheet.season].append(row)
        else:
            held["identity"] += 1
    changes, facts, known = [], [], set()
    for season, fixtures in sorted(seasons.items()):
        events = defaultdict(list)
        for event in conn.execute(sides._EVENTS + (" FOR SHARE" if lock else ""),
                                  (season, [row[0] for row in fixtures])):
            events[event[0]].append(event[1:])
        for row in fixtures:
            mid, _, key, revision = row[:4]
            record = book[key]
            if not _events_agree(key, record, events[mid]):
                held["events"] += 1
                continue
            facts.append([row, events[mid]])
            if revision == 3:
                known.add(mid)
            else:
                changes.append(Patch(mid, season, key, record.phases))
    changes.sort()
    report = dict(status="ok", matches=len(changes), known=len(known), held=dict(held), absent=len(book)-len(rows),
                  shootouts=sum(p.phases[4] is not None for p in changes),
                  targets_sha256=sides._digest([[p.mid, p.key, *p.phases] for p in changes]),
                  plan_sha256=sides._digest([_PROOF, rows, changes, owners, facts]))
    return report, changes, known


class _PlanChanged(Exception):
    """A claim or a target changed during application. Roll back this entire batch."""


def _apply(conn, changes):
    params = list(zip(*[(p.mid, p.season, p.key, *p.phases, p.revision) for p in changes]))
    result = conn.execute("""
        UPDATE core.matches m SET home_score_90=v.h90,away_score_90=v.a90,home_score_et=v.het,away_score_et=v.aet,
                                  home_penalty_score=v.hp,away_penalty_score=v.ap,revision=m.revision+1,updated_at=now()
        FROM unnest(%s::integer[],%s::smallint[],%s::text[],%s::smallint[],%s::smallint[],%s::smallint[],
                    %s::smallint[],%s::smallint[],%s::smallint[],%s::integer[]) v(mid,sid,key,h90,a90,het,aet,hp,ap,rev)
        WHERE m.id=ANY(%s::integer[]) AND m.id=v.mid AND m.season_id=v.sid AND m.archive_key=v.key
          AND m.revision=v.rev AND m.home_score_90 IS NULL AND m.away_score_90 IS NULL
          AND m.home_score_et IS NULL AND m.away_score_et IS NULL
          AND m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL
        RETURNING m.id,m.home_score_90,m.away_score_90,m.home_score_et,m.away_score_et,
                  m.home_penalty_score,m.away_penalty_score""", (*map(list, params), list(params[0])))
    if sorted(result.fetchall()) != [(p.mid, *p.phases) for p in changes]:
        raise _PlanChanged
    _publish(conn, changes)


def _publish(conn, changes):
    conn.execute("""
        INSERT INTO ops.resource_versions(resource_kind, resource_id)
        SELECT 'archive_season',sid FROM unnest(%s::int[]) AS t(sid) ORDER BY sid
        ON CONFLICT (resource_kind,resource_id) DO UPDATE SET
            version=ops.resource_versions.version+1, updated_at=now()""", (sorted({p.season for p in changes}),))


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    return _repair(conn, _plan, len(_book()), dry_run=dry_run, at_most=at_most, plan_sha256=plan_sha256)


def _repair(conn, plan, limit, *, dry_run, at_most, plan_sha256, apply=_apply):
    """Bind the entire approval, then check every resulting sheet under the same locks."""
    import psycopg
    from .missing_shot_periods import _LOCK

    if (dry_run and (at_most is not None or plan_sha256 is not None)) or (not dry_run and (
            type(at_most) is not int or not 1 <= at_most <= limit
            or not re.fullmatch("[0-9a-f]{64}", plan_sha256 or ""))):
        return {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='2s'")
            if dry_run:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            elif not conn.execute(f"""SELECT pg_try_advisory_xact_lock({_LOCK})
                                    AND pg_try_advisory_xact_lock(hashtext('vega.archives.apply'))""").fetchone()[0]:
                return {"status": "locked"}
            report, changes, known = plan(conn, lock=not dry_run)
            report.update(dry_run=dry_run, updated=0)
            if dry_run:
                return report
            if report["plan_sha256"] != plan_sha256 or len(changes) > at_most:
                return report | {"status": "plan_changed"}
            if changes:
                # A non-FK claim can arrive while a club or event lock is pending.
                if plan(conn, lock=False)[0]["plan_sha256"] != plan_sha256:
                    raise _PlanChanged
                apply(conn, changes)
                _, pending, confirmed = plan(conn, lock=False)
                if pending or confirmed != known | {p.mid for p in changes}:
                    raise _PlanChanged
            return report | {"updated": len(changes)}
    except _PlanChanged:
        return {"status": "plan_changed", "updated": 0}
    except psycopg.errors.LockNotAvailable:
        return {"status": "locked"}
