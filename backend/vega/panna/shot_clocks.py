"""Restore only missing periods, using two matching Opta observations. Leave credits alone."""

from collections import Counter, defaultdict
import re
from typing import NamedTuple

import psycopg

from . import shot_boundaries
from . import shot_clock_proof as proof
from .halves import Row, _action_ids, _by_season
from .ingest import _bump_matches_tx, _lock_and_verify_current_opta_matches
from .kick_periods import _digest, _owners
from .missing_shot_periods import _LOCK, MISSING_SQL
from .ownership import _scan_opta_shots_for_omids
from .shot_evidence import PERIODS, has_reviewed_goal_period, taker_label
from .shot_names import _asset, _same_block_marker, _same_position

SHOTS_SQL = """SELECT s.match_id,s.shot_no,s.provider_shot_key,s.team_id,s.player_id,s.minute,s.second,
                      s.outcome::text,s.x,s.y,s.is_blocked,s.is_own_goal,s.situation::text,
                      s.reported_player_key,m.revision,s.period::text
               FROM core.shots s
               JOIN LATERAL (SELECT revision FROM core.matches
                             WHERE id=s.match_id AND season_id=s.season_id LIMIT 1) m ON true
               WHERE s.season_id=%s AND s.match_id=ANY(%s) ORDER BY s.match_id,s.shot_no"""
ACTIONS_SQL = """SELECT match_id,event_id::text,team_id,player_id,minute,type_code,period_code,x,y,second,
                        source_team_key,source_player_key
                 FROM core.match_actions WHERE season_id=%s AND match_id=ANY(%s)
                   AND event_id=ANY(%s::bigint[])"""


class Change(NamedTuple):
    season: int
    match: int
    owner: str
    number: int
    key: str
    target: str
    witness: str


def _period(stored, action, attempt, fixture, links, boundary=None):
    mid, no, key, team, player, minute, second, result, x, y, blocked, own, how, label, revision, prior = stored
    _, tick, _, club, ordered, at, actor, sx, sy, _, _, _, _, _, outcome, situation, _, block, og, name = attempt
    side = links.get(("team", club))
    if (prior is not None or not side or side not in fixture[1:3] or team not in (None, side)
            or action.team not in (None, side) or action.club not in (None, club)
            or action.code not in (1, 2, 3, 4) or at is None or tick is None
            or (minute, result, how) != (at, outcome, situation) or second not in (None, tick)
            or label not in (None, actor) or own != og or not _same_block_marker(blocked, block)
            or not _same_position(x, sx) or not _same_position(y, sy)
            or ordered not in (None, PERIODS[action.code])):
        return None
    row = Row("shot", at, tick, team, player, penalty=how == "penalty", goal=result == "goal",
              own=own, outcome=result, x=x, y=y)
    if key in shot_boundaries.catalog():
        if not boundary or boundary.clock != action:
            return None
        return shot_boundaries.period(key, boundary, row, source=(club, actor, situation, block), stored=(label, how, blocked))
    if not actor:
        # Only a goal with its own independently reviewed period is admissible without a taker.
        if (not has_reviewed_goal_period(fixture[0], key) or action.actor or player is not None
                or action.player is not None or result != "goal" or action.kind != 16 or action.team != team
                or not proof.agrees(action, row)):
            return None
        phase = PERIODS[action.code]
        confirmed, reviewed = taker_label((club, actor, name), fixture, key, team, at, tick, phase, result, own, sx, sy,
                                          action=action[:8])
        return phase if confirmed and reviewed else None
    if any(p is not None and links.get(("player", actor)) != p for p in (player, action.player)):
        return None
    return proof.clock_period(action, row, links, fixture[1:3], club=club, actor=actor)


def _plan(conn, owners, source, *, lock=False):
    for sid, ids in _by_season(owners).items():
        for i in range(0, len(ids), 120):
            batch = ids[i:i+120]
            rows = conn.execute(SHOTS_SQL + (" FOR UPDATE OF s" if lock else ""), (sid, batch)).fetchall()
            counts = Counter((s[0], s[2]) for s in rows)
            missing = [s for s in rows if s[-1] is None and s[2] and counts[s[0], s[2]] == 1]
            if not missing:
                continue
            raw = {}
            for mid, key, *facts in conn.execute(ACTIONS_SQL + (" FOR SHARE" if lock else ""),
                                                 (sid, batch, _action_ids(s[2] for s in missing))):
                raw[mid, key] = None if (mid, key) in raw else proof.Clock(*facts)
            checks = []
            for s in missing:
                mid, no, key = s[:3]
                fixture = owners[sid, mid]
                attempt, action = source.get((fixture[0], key)), raw.get((mid, key))
                if attempt and action:
                    checks.append((s, action, attempt, fixture))
            links = proof.bindings(conn, (a._replace(club=r[3], actor=r[6]) for _, a, r, _ in checks), lock=lock)
            boundaries = shot_boundaries.load(conn, sid, ((s[0], s[2]) for s, *_ in checks), lock=lock)
            for s, action, attempt, fixture in checks:
                boundary = boundaries.get((s[0], s[2]))
                if phase := _period(s, action, attempt, fixture, links, boundary):
                    evidence = [s, action, fixture]
                    if boundary:
                        evidence.append(boundary)
                    yield Change(sid, s[0], fixture[0], s[1], s[2], phase, _digest(evidence))


def _apply(conn, planned, source):
    conn.execute("SET LOCAL lock_timeout = '2s'")
    pairs = {(s.owner, s.match) for s in planned}
    if _lock_and_verify_current_opta_matches(conn, pairs) != pairs:
        return "changed"
    scope = _by_season((s.season, s.match) for s in planned)
    frozen = {(sid, mid): f for sid, mid, f in _owners(conn, scope, lock=True)}
    if list(_plan(conn, frozen, source, lock=True)) != planned:
        return "changed"
    batches = defaultdict(list)
    for s in planned:
        batches[s.season].append((s.match, s.number, s.key, s.target))
    for sid, rows in batches.items():
        updated = conn.execute(
            """UPDATE core.shots s SET period=n.phase::core.period,updated_at=now()
               FROM unnest(%s::integer[],%s::smallint[],%s::text[],%s::text[]) AS n(mid,no,key,phase)
               WHERE s.season_id=%s AND s.match_id=n.mid AND s.shot_no=n.no AND s.provider_shot_key=n.key
                 AND s.period IS NULL RETURNING s.match_id,s.shot_no,s.provider_shot_key,s.period::text""",
            (*map(list, zip(*rows)), sid))
        if sorted(updated.fetchall()) != sorted(rows):
            raise RuntimeError("Shot clocks changed under the match lock")
    _bump_matches_tx(conn, {s.match for s in planned}, calculate=set())
    return "ok"


def repair(conn, *, path=None, season=None, dry_run=False, at_most=None, plan_sha256=None):
    report = dict(status="ok", dry_run=dry_run, shots=0, matches=0, periods={}, updated=0)
    if (season is not None and not 1 <= season <= 32767 or dry_run and (at_most is not None or plan_sha256 is not None)
            or not dry_run and (at_most is None or not 1 <= at_most <= 3000
                                or not re.fullmatch("[a-f0-9]{64}", plan_sha256 or ""))):
        return report | {"status": "invalid_scope"}
    if not conn.execute(f"SELECT pg_try_advisory_lock({_LOCK})").fetchone()[0]:
        return report | {"status": "locked"}
    try:
        years = [season] if season else [v for v, in conn.execute("SELECT id FROM core.seasons ORDER BY id")]
        scope = {sid: sorted({mid for mid, in conn.execute(MISSING_SQL, (sid,))}) for sid in years}
        owners = {(sid, mid): f for sid, mid, f in _owners(conn, {k: v for k, v in scope.items() if v})}
        with _asset(path) as (asset, digest):
            _, files, _ = _scan_opta_shots_for_omids(asset, dict.fromkeys(f[0] for f in owners.values()))
            source = {(owner, r[2]): r for owner, rows in files.items() for r in rows}
        planned = list(_plan(conn, owners, source))
        token = _digest([digest, season, planned])
        report.update(plan=token, targets_sha256=_digest([s[:6] for s in planned]), shots=len(planned),
                      matches=len({s.match for s in planned}), periods=dict(Counter(s.target for s in planned)))
        if dry_run:
            return report
        if len(planned) > at_most:
            return report | {"status": "too_many"}
        if token != plan_sha256:
            return report | {"status": "changed"}
        if planned:
            try:
                with conn.transaction():
                    status = _apply(conn, planned, source)
            except psycopg.errors.LockNotAvailable:
                return report | {"status": "locked"}
            if status != "ok":
                return report | {"status": status}
            report["updated"] = len(planned)
        return report
    finally:
        if not conn.closed:
            conn.execute(f"SELECT pg_advisory_unlock({_LOCK})")
