"""Apply reviewed cup corrections to complete original records, under a bound preview."""

from collections import Counter, defaultdict
import re

import psycopg

from .archive_decision_proof import aliases, fields, reordered, reviewed
from .archive_regulation import _SHEETS, _digest
from .archive_sides import _LINKS
from .missing_shot_periods import _LOCK


# No ownership transfers. The secondary check covers rows where a different
# feed, a manual selection or a retired identity has since taken over.
# Restrict matches before the team joins. Otherwise a merge join can read
# the entire away-team index and only then filter it by reviewed match id.
_CONTEXT = """
SELECT m.id,cs.archive_country,r.name,m.archive_position,
       m.is_neutral IS NOT NULL OR m.note IS NOT NULL
       OR (m.round_id IS NOT NULL AND r.id IS NULL)
       OR EXISTS (SELECT 1 FROM core.team_side_corrections a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.league_match_links a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.archive_match_attestations a
                  WHERE a.former_id=m.id OR (a.season_id=m.season_id AND a.former_key=m.archive_key))
       OR EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match' AND p.entity_id=m.id
                  AND p.provider IN ('pitchapi','opta'))
       OR h.merged_into IS NOT NULL OR a.merged_into IS NOT NULL
FROM (SELECT id,competition_season_id,season_id,home_team_id,away_team_id,round_id,archive_key,
             archive_position,is_neutral,note
      FROM core.matches WHERE id=ANY(%s::integer[]) OFFSET 0) m
JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
JOIN core.teams h ON h.id=m.home_team_id
JOIN core.teams a ON a.id=m.away_team_id
LEFT JOIN core.rounds r ON r.id=m.round_id AND r.competition_season_id=m.competition_season_id
ORDER BY m.id
"""

_EVENTS = """
SELECT match_id,seq,source_minute,minute,player_name,team_id,score_home,score_away,
       event_type IS DISTINCT FROM 'goal' OR period IS NOT NULL OR minute_added IS NOT NULL
       OR score_disagreement IS NOT NULL OR is_own_goal IS NOT NULL OR is_penalty IS NOT NULL
       OR player_id IS NOT NULL OR related_player_id IS NOT NULL
FROM core.match_events WHERE season_id=%s AND match_id=ANY(%s::integer[])
ORDER BY match_id,seq
"""

_WINDOW = """
SELECT id,archive_key,match_date::text,archive_position,revision
FROM core.matches WHERE season_id=%s AND archive_key IS NOT NULL
  AND match_date BETWEEN %s::date AND %s::date
ORDER BY archive_position LIMIT 1201
"""


def _positions(conn, row, target, lock):
    if row[14] == target:
        return [], []
    window = conn.execute(_WINDOW + (" FOR UPDATE" if lock else ""),
                          (row[2], *sorted((row[14], target)))).fetchall()
    if not window or len(window) > 1200:
        return None
    shifted = reordered([(r[1], r[2]) for r in window], row[4], target)
    slots = [r[3] for r in window]
    if not shifted or None in slots or len(set(slots)) != len(window):
        return None
    # A retired sheet can leave an empty slot. Permute only occupied slots,
    # after checking that no other date sits inside this part of the season.
    overlap = conn.execute("""
        SELECT 1 FROM core.matches
        WHERE season_id=%s AND archive_key IS NOT NULL AND archive_position BETWEEN %s AND %s
          AND NOT (id=ANY(%s::integer[])) LIMIT 1""",
        (row[2], slots[0], slots[-1], [r[0] for r in window])).fetchone()
    if overlap:
        return None
    positions = dict(zip(shifted, slots, strict=True))
    return window, [(mid, pos, positions[key]) for mid, key, _, pos, _ in window if pos != positions[key]]


def _events(row, sheet, corrected=False):
    for i, (raw, player, side, home, away, verified) in enumerate(sheet["goals"]):
        minute = verified if corrected else raw
        yield [i, minute, int(minute), player, row[5 if side == "home" else 6], home, away, False]


def _reason(row, sheet, context, events, bindings):
    (_, _, _, _, _, home, away, ht, at, hr, ar, status, source, edition, day, h, a, fh, fa, eh, ea,
     ph, pa, undated, pens, protected) = row
    if protected or not context or context[-1]:
        return "protected"
    if [bindings.get(k) for k in aliases(sheet)] != [home, away]:
        return "identity"
    if (home == away or undated is not None or pens is not None or status != "finished"
            or (source, edition, h, a) != tuple(sheet[x] for x in ("provider", "edition", "home", "away"))
            or (context[0], context[1] or "") != (sheet["country"], sheet["round"])
            or ht is not None or at is not None):
        return "changed"
    t = sheet["verified"]
    expected = fields(sheet)
    if (day == t["date"] and [fh, fa, hr, ar, eh, ea, ph, pa] == list(expected.values())
            and events == list(_events(row, sheet, True))):
        return "known"
    # Formerly unparsed return legs can still have an empty extra period
    # after the two sides were repaired. Require the exact first-leg evidence.
    known_clock = (any(g[0] != g[-1] for g in sheet["goals"]) and [hr, ar] == t["regulation"])
    if (day != sheet["date"] or [fh, fa] != sheet["final"]
            or ([eh, ea] != sheet["final"] and not ("first_leg" in sheet and eh is None and ea is None))
            or [ph, pa] != (sheet["kicks"] or [None, None])
            or ((hr is not None or ar is not None) and not known_clock)):
        return "changed"
    if events != list(_events(row, sheet)):
        return "changed_goals"


def _plan(conn, lock, *, only=None):
    book = reviewed()
    if only is not None:
        book = {only: book[only]}
    rows = conn.execute(_SHEETS + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""),
                        ([sheet["season"] for sheet in book.values()], list(book))).fetchall()
    context = {mid: data for mid, *data in conn.execute(
        _CONTEXT + (" FOR SHARE OF h,a" if lock else ""), ([r[0] for r in rows],))}
    teams = sorted({team for row in rows for team in row[5:7] if team is not None})
    links = conn.execute(_LINKS + (" FOR SHARE OF p,t" if lock else ""), (teams,)).fetchall()
    current = {r[1] for r in links if r[4] != "vega" and r[2] and not r[-1]}
    bindings = {r[0]: r[1] for r in links if r[4] == "vega" and not r[-1] and (r[2] or r[1] in current)}
    seasons = defaultdict(list)
    for row in rows:
        seasons[row[2]].append(row[0])
    events = defaultdict(list)
    for season, mids in sorted(seasons.items()):
        for mid, *event in conn.execute(_EVENTS + (" FOR UPDATE" if lock else ""), (season, mids)):
            events[mid].append(event)
    changes, targets, observations = [], [], []
    moved = set()
    held = Counter()
    for row in rows:
        mid, key = row[0], row[4]
        sheet = book[key]
        reason = _reason(row, sheet, context.get(mid), events[mid], bindings)
        if reason:
            held[reason] += 1
            continue
        target = sheet["verified"]
        result = _positions(conn, row, target["date"], lock)
        if result is None:
            held["order"] += 1
            continue
        window, positions = result
        if moved.intersection(r[0] for r in window):
            raise ValueError("overlapping archive moves")
        moved.update(r[0] for r in window)
        minutes = [(seq, raw, new) for seq, (raw, *_, new) in enumerate(sheet["goals"]) if raw != new]
        changes.append((mid, row[2], target["date"], fields(sheet), minutes, positions))
        targets.append([mid, key, target, minutes, positions])
        observations.append([row, context[mid], events[mid], window])
    return dict(status="ok", matches=len(changes), positions=sum(len(c[-1]) for c in changes),
                clocks=sum(len(c[-2]) for c in changes), known=held.pop("known", 0), held=dict(held),
                absent=len(book)-len(rows), targets_sha256=_digest(targets),
                plan_sha256=_digest([book, changes, observations])), changes


def confirmed_clock(conn, key, mid, *, lock):
    """Require the same ownership, old goal list and published fields as the operator."""
    _, changes = _plan(conn, lock, only=key)
    return (len(changes) == 1 and changes[0][0] == mid and bool(changes[0][4])
            and not changes[0][5])


def _apply(conn, changes):
    for mid, season, day, values, minutes, positions in changes:
        for seq, old, new in minutes:
            result = conn.execute("""
                UPDATE core.match_events SET minute=%s, source_minute=%s
                WHERE season_id=%s AND match_id=%s AND event_type='goal' AND seq=%s
                  AND minute=%s AND source_minute=%s""", (int(new), new, season, mid, seq, int(old), old))
            if result.rowcount != 1:
                raise RuntimeError("archive event changed under lock")
        if positions:
            ids, before, after = map(list, zip(*positions))
            result = conn.execute("""
                UPDATE core.matches m SET archive_position=p.new_pos
                FROM unnest(%s::int[],%s::int[],%s::int[]) p(mid,old_pos,new_pos)
                WHERE m.id=p.mid AND m.archive_position=p.old_pos AND m.season_id=%s""",
                (ids, before, after, season))
            if result.rowcount != len(positions):
                raise RuntimeError("archive order changed under lock")
        result = conn.execute("""
            UPDATE core.matches SET match_date=%(day)s,home_score=%(home_score)s,away_score=%(away_score)s,
              home_score_90=%(home_score_90)s,away_score_90=%(away_score_90)s,
              home_score_et=%(home_score_et)s,away_score_et=%(away_score_et)s,
              home_penalty_score=%(home_penalty_score)s,away_penalty_score=%(away_penalty_score)s,
              revision=revision+1,updated_at=now()
            WHERE id=%(mid)s AND season_id=%(sid)s AND archive_key IS NOT NULL""",
            dict(values, mid=mid, sid=season, day=day))
        if result.rowcount != 1:
            raise RuntimeError("archive result changed under lock")
    conn.execute("""
        INSERT INTO ops.resource_versions(resource_kind, resource_id)
        SELECT 'archive_season',sid FROM unnest(%s::int[]) AS t(sid) ORDER BY sid
        ON CONFLICT (resource_kind,resource_id) DO UPDATE SET
            version=ops.resource_versions.version+1, updated_at=now()""",
        (sorted({row[1] for row in changes}),))


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    if (dry_run and (at_most is not None or plan_sha256 is not None)) or (not dry_run and (
            type(at_most) is not int or not 1 <= at_most <= len(reviewed())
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
            report, changes = _plan(conn, not dry_run)
            report.update(dry_run=dry_run, updated=0)
            if dry_run:
                return report
            if (report["plan_sha256"] != plan_sha256 or len(changes) > at_most
                    or _plan(conn, False)[0]["plan_sha256"] != plan_sha256):
                return report | {"status": "plan_changed"}
            if changes:
                _apply(conn, changes)
            return report | {"updated": len(changes)}
    except psycopg.errors.LockNotAvailable:
        return {"status": "locked"}
