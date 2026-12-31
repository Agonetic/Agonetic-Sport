"""Fixture-scoped FA Cup corrections. Never transfer an archive alias.

The four appearances filed as Hereford Town form one bound identity decision.
Only those fixtures can move. Oxford's regulation score is independent of
that decision and carries no permission to edit its scorer list.
"""

from collections import Counter, defaultdict
from functools import cache
import hashlib
import json
import re

from . import archive_club_proof as clubs
from . import archive_sides as sides

BOOK = sides.BOOK.with_name("reviewed_archive_cup_ties.json")
_PROOF = "f585241e10b285a4bebf7200bb3ebed7b938ef1241a317439b861897d558fdc4"
_TOWN, _UNITED = 8371, 5980
_LABEL = "fa-cup-hereford-united"


@cache
def _book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed FA Cup evidence")
    return json.loads(raw)


def replay_hold(key):
    # A stale CSV can still resolve the old owner correctly for its *label*.
    # It cannot approve a reversal of this match-specific decision.
    return key in _book()["sheets"]


def _correction(record):
    side = record["side"]
    if not side:
        return []
    aliases = _book()["clubs"]
    return [(side, _TOWN, _UNITED, aliases[str(_TOWN)][0], aliases[str(_UNITED)][0], _LABEL, _PROOF)]


def _target(record):
    """Project the exact expected state, including which original goal moves."""
    row = list(record["before"])
    row[1] += 1
    if record["regulation"]:
        row[9:11] = record["regulation"]
    if record["side"]:
        offset = int(record["side"] == "away")
        row[5 + offset] = _UNITED
        row[15 + offset] = _book()["clubs"][str(_UNITED)][1]
    goals = []
    score = [0, 0]
    order = record["chronology"] or [(i, g[1]) for i, g in enumerate(record["goals"])]
    for original, minute in order:
        owner, _, _, _, name_hash = record["goals"][original]
        team = _UNITED if owner == _TOWN else owner
        score[row[5:7].index(team)] += 1
        goals.append([team, minute, *score, name_hash])
    if score != row[17:19]:
        raise ValueError("unbalanced cup proof")
    return row, goals


_ALL_LINKS = """
SELECT p.provider_key,p.entity_id,p.is_current,t.name,p.provider::text,p.xmin::text,t.xmin::text,
       t.merged_into IS NOT NULL OR t.is_national IS TRUE OR blocked.entity_id IS NOT NULL
FROM core.provider_ids p JOIN core.teams t ON t.id=p.entity_id
LEFT JOIN ops.identity_blocked_entities blocked ON blocked.entity_type='team' AND blocked.entity_id=p.entity_id
WHERE p.entity_type='team' AND p.entity_id=ANY(%s::integer[])
ORDER BY p.entity_id,p.provider,p.provider_key
"""


def _owners(conn, lock):
    """Verify both separate, sealed Hereford keys and the opponent aliases.

    A blocked secondary alias counts even if its reported owner is another
    team. Include all the observed bindings in the approved digest.
    """
    required = {int(k): tuple(v) for k, v in _book()["clubs"].items()}
    ids = sorted(required)
    links = conn.execute(_ALL_LINKS + (" FOR SHARE OF p,t" if lock else ""), (ids,)).fetchall()
    pairs = sorted((r[4], r[0]) for r in links)
    sealed = {r[:2]: r[2:] for r in conn.execute(
        clubs._REGISTRY, ([p for p, _ in pairs], [k for _, k in pairs]))}
    invalid = set()
    eligible = set()
    inventory = defaultdict(list)
    for key, tid, current, name, provider, _, _, blocked in links:
        inventory[tid].append([provider, key, current])
        linked = tid if provider == "transfermarkt" else None
        if blocked or sealed[provider, key] != (tid, current, False, None, None, False, linked):
            invalid.add(tid)
        if provider == "vega" and current and (key, name) == required[tid]:
            eligible.add(tid)
    # Bind the inactive aliases too. An alias moved to an unrelated team
    # vanishes from the query and would otherwise look like a clean record.
    for tid, items in inventory.items():
        if sides._digest(sorted(items)) != _book()["binding_sha256"][str(tid)]:
            invalid.add(tid)
    return eligible - invalid, [links, sorted(sealed.items())]


# Modern ownership and non-summary facts disqualify even a fully matching
# archive label. The season-scoped goal/fact probes are shared with the
# other reviewed club operator below.
_CONTEXT = """
SELECT m.id,cs.archive_country,r.name,m.xmin::text,cs.xmin::text,r.xmin::text,
       m.note IS NOT NULL OR m.is_neutral IS NOT NULL OR m.kickoff_at IS NOT NULL
       OR m.referee_id IS NOT NULL OR m.venue_id IS NOT NULL OR cs.cup_key IS NOT NULL
       OR EXISTS (SELECT 1 FROM core.league_match_links a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.archive_match_attestations a
                  WHERE a.former_id=m.id OR (a.season_id=m.season_id AND a.former_key=m.archive_key))
       OR EXISTS (SELECT 1 FROM ops.archive_removals a WHERE a.kind='match'
                  AND (a.id=m.id OR a.archive_key=m.archive_key))
       OR EXISTS (SELECT 1 FROM ops.match_observations a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.stat_observations a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.match_reports a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.provider_games a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.match_highlights a WHERE a.match_id=m.id)
FROM core.matches m JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
JOIN core.rounds r ON r.id=m.round_id AND r.competition_season_id=cs.id
WHERE m.id=ANY(%s::int[]) ORDER BY m.id
"""


def _facts(conn, rows, lock):
    groups = defaultdict(list)
    for row in rows:
        groups[row[2]].append(row[0])
    events = defaultdict(list)
    observed = []
    blocked = set()
    for season, mids in sorted(groups.items()):
        blocked.update(r[0] for r in conn.execute(clubs._OTHER, {"sid":season, "mids":mids}))
        for table in ("core.match_h2h_meetings", "ops.match_report_actions"):
            blocked.update(r[0] for r in conn.execute(
                f"SELECT match_id FROM {table} WHERE season_id=%s AND match_id=ANY(%s::int[])",
                (season, mids)))
        for mid, seq, raw, minute, added, name, h, a, owner, enriched, version in conn.execute(
                sides._EVENTS + (" FOR UPDATE" if lock else ""), (season, mids)):
            if (not name or enriched or added is not None or raw != str(minute)
                    or seq != len(events[mid])):
                blocked.add(mid)
            events[mid].append([owner, minute, h, a, hashlib.sha256((name or "").encode()).hexdigest()])
            observed.append([mid, seq, version])
    return events, blocked, observed


def _group(conn, rows, lock):
    """Require the sole four original occurrences, plus the same-season
    fixtures on both sides of the Woking tie. Never infer a new owner by
    approximate name, historical count or a match on the same day.
    """
    book = _book()
    clause = " FOR SHARE" if lock else ""
    old = conn.execute("""SELECT id FROM core.matches WHERE home_team_id=%s OR away_team_id=%s
                          ORDER BY id LIMIT 5""" + clause, (_TOWN, _TOWN)).fetchall()
    expected = sorted((r[0],) for r in rows if _TOWN in r[5:7])
    return old == expected and all(v in rows for v in book["witnesses"].values())


def _collision(conn, target, lock):
    teams = target[5:7]
    return conn.execute("""
        SELECT id FROM core.matches WHERE season_id=%s AND match_date=%s AND id<>%s
        AND (home_team_id=ANY(%s::int[]) OR away_team_id=ANY(%s::int[])) LIMIT 1"""
        + (" FOR SHARE" if lock else ""), (target[2], target[14], target[0], teams, teams)).fetchone()


def _plan(conn, lock):
    from .archive_regulation import _SHEETS

    book = _book()
    sheets = book["sheets"]
    wanted = [s["before"] for s in sheets.values()] + list(book["witnesses"].values())
    rows = [list(r) for r in conn.execute(_SHEETS + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""),
                                        ([r[2] for r in wanted], [r[4] for r in wanted]))]
    mids = [r[0] for r in rows]
    context = {r[0]:r[1:] for r in conn.execute(_CONTEXT + (" FOR SHARE OF r" if lock else ""), (mids,))}
    owners, bindings = _owners(conn, lock)
    corrections = defaultdict(list)
    for row in conn.execute("""SELECT match_id,side,from_team,to_team,from_key,to_key,correction,proof_sha256
            FROM core.team_side_corrections WHERE match_id=ANY(%s::int[]) ORDER BY match_id,side""", (mids,)):
        corrections[row[0]].append(row[1:])
    targets = [r for r in rows if r[4] in sheets]
    events, blocked, versions = _facts(conn, rows, lock)
    complete = (_group(conn, rows, lock)
                and all(v[0] not in blocked and not corrections.get(v[0])
                        and v[0] in context and not context[v[0]][-1]
                        and context[v[0]][:2] == ("Angleterre", book["witness_rounds"][key])
                        for key, v in book["witnesses"].items()))
    pending, known, held = [], set(), Counter()
    for row in targets:
        mid, key = row[0], row[4]
        record = sheets[key]
        target, goals = _target(record)
        ids = set(record["before"][5:7]+target[5:7])
        if (mid not in context or context[mid][-1] or mid in blocked or row[-1]
                or context[mid][:2] != ("Angleterre", record["round"])):
            held["protected"] += 1
        elif not ids <= owners or _collision(conn, target, lock):
            held["identity"] += 1
        elif row == target and events[mid] == goals and corrections[mid] == _correction(record):
            known.add(mid)
        elif row != record["before"] or corrections[mid] or events[mid] != record["goals"]:
            held["changed"] += 1
        else:
            pending.append(mid)
    # Oxford is independent. A missing, disputed or partly corrected member
    # of the other group can never license the remaining identity transfers.
    group = {r["before"][0] for r in sheets.values() if r["side"]}
    if not complete or not (group <= set(pending) or group <= known):
        refused = group.intersection(set(pending) | known)
        if refused:
            held["witness"] += len(refused)
            known.difference_update(group)
            pending = [mid for mid in pending if mid not in group]
    changes = [sheets[r[4]] for r in targets if r[0] in pending]
    report = dict(status="ok", matches=len(changes), known=len(known), held=dict(held),
                  absent=len(sheets)-len(targets), sides=sum(bool(r["side"]) for r in changes),
                  regulation=sum(bool(r["regulation"]) for r in changes),
                  targets_sha256=sides._digest([_target(r) for r in changes]),
                  plan_sha256=sides._digest([_PROOF, rows, sorted(context.items()), bindings, sorted(corrections.items()),
                                             sorted(events.items()), versions, sorted(blocked), complete, pending]))
    return report, changes, known


class _PlanChanged(Exception):
    """Rollback the batch, including any publication, if the evidence drifts."""


def _write_goals(conn, record):
    row, goals = _target(record)
    mid, season = row[0], row[2]
    # The PK is (season,match,seq). Park the two swapping rows beyond
    # the complete, locked goal list. Keep the player and every unrelated
    # field on the same row. No deletion, recreation or new attribution.
    order = record["chronology"] or [(i, g[1]) for i, g in enumerate(goals)]
    moved = [old for i,(old, _) in enumerate(order) if i != old]
    if moved:
        changed = conn.execute("""UPDATE core.match_events SET seq=seq+%s
            WHERE season_id=%s AND match_id=%s AND seq=ANY(%s::smallint[])""",
            (len(goals), season, mid, moved))
        if changed.rowcount != len(moved):
            raise _PlanChanged
    for i, (old, _) in enumerate(order):
        if i == old and goals[i] == record["goals"][old]:
            continue
        owner, minute, home, away, name_hash = goals[i]
        changed = conn.execute("""UPDATE core.match_events
            SET team_id=%s,seq=%s,source_minute=%s,minute=%s,score_home=%s,score_away=%s,updated_at=now()
            WHERE season_id=%s AND match_id=%s AND event_type='goal' AND seq=%s
              AND encode(sha256(convert_to(player_name,'UTF8')),'hex')=%s""",
            (owner, i, str(minute), minute, home, away, season, mid, old + len(goals) if old in moved else old, name_hash))
        if changed.rowcount != 1:
            raise _PlanChanged


def _apply(conn, changes):
    for record in changes:
        row, _ = _target(record)
        mid, season, key = row[0], row[2], row[4]
        if record["side"]:
            result = conn.execute("""
                UPDATE core.matches SET home_team_id=%s,away_team_id=%s,home_team_name=%s,away_team_name=%s,
                    home_score_90=%s,away_score_90=%s,revision=revision+1,updated_at=now()
                WHERE id=%s AND season_id=%s AND archive_key=%s AND revision=1
                  AND home_team_id=%s AND away_team_id=%s""",
                (*row[5:7], *row[15:17], *row[9:11], mid, season, key, *record["before"][5:7]))
            if result.rowcount != 1:
                raise _PlanChanged
            _write_goals(conn, record)
            conn.execute("""INSERT INTO core.team_side_corrections
                (match_id,season_id,side,from_team,to_team,from_key,to_key,correction,proof_sha256)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (mid, season, *_correction(record)[0]))
        else:
            result = conn.execute("""UPDATE core.matches SET home_score_90=%s,away_score_90=%s,
                revision=revision+1,updated_at=now()
                WHERE id=%s AND season_id=%s AND archive_key=%s AND revision=1
                  AND home_score_90 IS NULL AND away_score_90 IS NULL""", (*row[9:11], mid, season, key))
            if result.rowcount != 1:
                raise _PlanChanged
    conn.execute("""
        INSERT INTO ops.resource_versions(resource_kind, resource_id)
        SELECT 'archive_season',sid FROM unnest(%s::int[]) AS t(sid) ORDER BY sid
        ON CONFLICT (resource_kind,resource_id) DO UPDATE SET
            version=ops.resource_versions.version+1, updated_at=now()""",
        (sorted({r["before"][2] for r in changes}),))


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    import psycopg
    from .missing_shot_periods import _LOCK

    if (dry_run and (at_most is not None or plan_sha256 is not None)) or (not dry_run and (
            type(at_most) is not int or not 1 <= at_most <= len(_book()["sheets"])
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
            report, changes, known = _plan(conn, not dry_run)
            report.update(dry_run=dry_run, updated=0)
            if dry_run:
                return report
            if report["plan_sha256"] != plan_sha256 or len(changes) > at_most:
                return report | {"status":"plan_changed"}
            if changes:
                if _plan(conn, False)[0]["plan_sha256"] != plan_sha256:
                    raise _PlanChanged
                _apply(conn, changes)
                _, pending, confirmed = _plan(conn, False)
                if pending or confirmed != known | {r["before"][0] for r in changes}:
                    raise _PlanChanged
            return report | {"updated":len(changes)}
    except _PlanChanged:
        return {"status":"plan_changed","updated":0}
    except psycopg.errors.LockNotAvailable:
        return {"status":"locked"}
