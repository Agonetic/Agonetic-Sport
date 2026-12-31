"""Correct only the periods of a verified, complete Opta shoot-out. Do not rewrite the result."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
import re
from typing import NamedTuple

import psycopg

from . import shot_clock_proof
from .halves import Row, _by_season, _stored_actions, facts_of
from .ingest import (_bump_matches_tx, _drain_shots_agg_pending, _journal_shots_agg_tx,
                     _lock_and_verify_current_opta_matches, _opta_team_map)
from .missing_shot_periods import _LOCK, _OWNERS, _can_refresh_shot_xg, _pending
from .native_identity import _identity_holds, sealed_candidate_clubs
from .ownership import _scan_opta_shots_for_omids
from .reviewed_own_goals import confirmed_owners
from .shoot_outs import confirmed_conversions, confirmed_periods, conversion_owners
from .shot_names import _asset, _same_block_marker, _same_position

SHOTS_SQL = """SELECT match_id, shot_no, provider_shot_key, team_id, player_id, reported_player_key, minute,
                      second, period::text, situation::text, outcome::text, x, y, is_blocked, is_own_goal
               FROM core.shots WHERE season_id=%s AND match_id=ANY(%s) ORDER BY match_id, shot_no"""
EVENTS_SQL = """SELECT match_id, player_id, minute, period::text, team_id, is_own_goal
                FROM core.match_events WHERE season_id=%s AND match_id=ANY(%s)
                  AND event_type='goal' AND period IS DISTINCT FROM 'penalties' ORDER BY match_id, seq"""


class Change(NamedTuple):
    season: int
    match: int
    owner: str
    witness: str
    moves: list


def _digest(obj):
    return sha256(json.dumps(obj, default=str, allow_nan=False).encode()).hexdigest()


def _owners(conn, scope, *, lock=False):
    holds = _identity_holds(conn, "match")
    for sid, ids in scope.items():
        seen = {}
        for mid, key, *facts in conn.execute(_OWNERS + (" FOR SHARE OF p, f" if lock else ""), (sid, ids)):
            seen[mid] = None if mid in seen or holds.blocked(key, mid) else (key, *facts)
        for mid, owner in seen.items():
            if owner:
                yield sid, mid, owner


def _changes(facts, shots, events, source, raw, links, teams, confirmed, *, opta_events=False, clock_links=None):
    """Match the entire file by key, then read the provider's order independently of shot_no."""
    rows, keys, credits, takers = [], [], {}, {}
    stored = {s[1]: s for s in shots}
    if not shots or len(stored) != len(shots) or stored.keys() != {s[2] for s in source} or len(shots) != len(source):
        return []
    for attempt in source:
        _, sec, key, club, _, minute, actor, x, y, _, _, _, _, _, outcome, situation, _, blocked, own, _ = attempt
        no, _, team, player, label, clock, second, period, how, result, sx, sy, saved, og = stored[key]
        if (team not in (facts.home, facts.away) or teams.get(club) != team or ("team", club, team) not in links
                or confirmed.get(("team", club)) != team
                or (clock, result, how) != (minute, outcome, situation) or None in (clock, result)
                or second is not None and second != sec or bool(og) != own or not _same_block_marker(saved, blocked)
                or not _same_position(sx, x) or not _same_position(sy, y)
                or label is not None and label != actor
                or player is not None and ("player", actor, player) not in links):
            return []
        rows.append(Row("shot", minute, sec, team, player, period, how == "penalty", outcome == "goal", own, outcome, x, y))
        keys.append(key)
        # The complete shot file and the raw action may agree on an external
        # key even when neither row has a player profile. Do not assign one.
        if actor:
            takers[key] = actor
        if player is not None and minute >= 90 and outcome == "goal" and not own:
            credits.setdefault((player, minute), []).append(len(rows) - 1)
    played = (raw.played_goal_clocks(rows, keys, takers, facts, events, clock_links,
                                     clubs=[s[3] for s in source]) if raw and opta_events else {})
    if raw:
        for i, key in enumerate(keys):
            row = rows[i]
            if (key in raw.unlinked_clocks and row.goal and not row.own and row.minute >= 90
                    and row.player is not None and confirmed.get(("player", source[i][6])) != row.player
                    and key not in played):
                return []  # missing or changed independent in-play credit
            if key in raw.kick_clubs and raw.kick_clubs[key] != source[i][3]:
                return []
            if played and key in raw.kick_keys:
                # Check all attempts, including those already linked to a profile.
                if row.second is None or raw.matching_kick_clock(key, row, takers.get(key)) != row.second:
                    return []
    goals = {}
    for player, minute, phase, club, own in events:
        if player is not None and not own and club in (facts.home, facts.away):
            k = player, minute
            if k in credits and (phase == "first_half" or phase == "extra_time" and not facts.extra
                                 or any(rows[i].team != club or (
                                     confirmed.get(("player", source[i][6])) != player
                                     and (len(credits[k]) != 1 or keys[i] not in played)) for i in credits[k])):
                return []
            goals[k] = None if k in goals else phase
    clocks = raw.kick_clocks(rows, keys, takers, facts) if raw else {}
    phases = confirmed_periods(rows, facts, goals, keys, raw, clocks=clocks, played_clocks=played)
    conversions = not phases and opta_events and not played
    if conversions:
        phases = confirmed_conversions(rows, facts, events, keys, raw, clocks=clocks)
        if phases and any(source[i][6] is not None and rows[i].player is None for i in phases):
            return []
    if not phases:
        return []
    kicks = [i for i in sorted(phases) if phases[i] == "penalties"]
    if (not conversions and len(kicks) < 6) or kicks != list(range(len(rows) - len(kicks), len(rows))):
        return []
    if any(phase == "extra_time" and not facts.extra for phase in phases.values()):
        return []
    # The independent file has to end with these very kicks in this order.
    if any((rows[i].minute, rows[i].second) >= (rows[j].minute, rows[j].second) for i, j in zip(kicks, kicks[1:])):
        return []
    changes = []
    for i, row in enumerate(rows):
        if row.period == "penalties" and i not in phases:
            return []
        target = phases.get(i)
        if target is None or target == row.period:
            continue
        if "penalties" not in (target, row.period) or row.period not in ("second_half", "extra_time", "penalties"):
            return []
        changes.append((stored[keys[i]][0], keys[i], row.player, row.period, target))
    return changes


def _candidate_clubs(conn, keys):
    """Keep PN-201 limited to the sealed, still current club. Never confirm a player this way."""
    sealed = sealed_candidate_clubs(conn)
    if not sealed:
        return {}
    return {("team", key): team for key, team in conn.execute(
        """SELECT k.provider_key,k.entity_id FROM ops.identity_live_keys k
           JOIN core.teams t ON t.id=k.entity_id AND t.merged_into IS NULL
           WHERE k.entity_type='team' AND k.provider='opta' AND k.provider_key=ANY(%s::text[])
             AND k.is_current AND k.withheld AND NOT k.redirected
             AND NOT EXISTS (SELECT 1 FROM ops.identity_corrected_keys c
               WHERE (c.entity_type,c.provider,c.provider_key)=(k.entity_type,k.provider,k.provider_key)
               AND c.entity_id IS DISTINCT FROM k.entity_id)""", (sorted(keys),))
        if (key, team) in sealed}


def _plan(conn, owners, files, *, lock=False):
    teams = _opta_team_map(conn)
    candidates = None
    for sid, mids in _by_season(owners).items():
        for offset in range(0, len(mids), 50):
            batch = mids[offset:offset+50]
            facts = facts_of(conn, batch)
            shots, events = defaultdict(list), defaultdict(list)
            for mid, *shot in conn.execute(SHOTS_SQL + (" FOR UPDATE" if lock else ""), (sid, batch)):
                shots[mid].append(shot)
            for mid, *event in conn.execute(EVENTS_SQL + (" FOR SHARE" if lock else ""), (sid, batch)):
                events[mid].append(event)
            ids = {s[1] for rows in shots.values() for s in rows}
            raw = _stored_actions(conn, sid, batch, ids, lock=lock)
            links = set()
            for kind, at in (("team", 2), ("player", 3)):
                entities = sorted({s[at] for rows in shots.values() for s in rows if s[at] is not None})
                links.update(conn.execute(
                    """SELECT entity_type::text, provider_key, entity_id FROM core.provider_ids WHERE provider='opta'
                       AND entity_type=%s AND entity_id=ANY(%s) AND is_current ORDER BY entity_id, provider_key"""
                    + (" FOR SHARE" if lock else ""), (kind, entities)).fetchall())
            needed = {("team", s[3]) for mid in batch for s in files[owners[sid, mid][0]] if s[3]}
            needed.update(("player", s[6]) for mid in batch for s in files[owners[sid, mid][0]]
                          if s[6] and s[5] is not None and s[5] >= 90 and s[14] == "goal")
            confirmed = confirmed_owners(conn, needed)
            missing = {key for kind, key in needed - confirmed.keys() if kind == "team"}
            if missing:
                if candidates is None:
                    candidates = _candidate_clubs(conn, {s[3] for rows in files.values() for s in rows if s[3]})
                confirmed.update((("team", key), candidates["team", key]) for key in missing
                                 if ("team", key) in candidates)
            independent = conversion_owners(conn, {m for (_, m), r in raw.items() if r.kick_keys}, lock=lock)
            clock_links = shot_clock_proof.bindings(conn, (
                c for (_, m), r in raw.items() if m in independent
                for c in r.unlinked_clocks.values() if c.kind == 16 and c.minute >= 90), lock=lock)
            for mid in batch:
                owner = owners[sid, mid]
                actions = raw.get((sid, mid))
                moves = _changes(facts[mid], shots[mid], events[mid], files[owner[0]], actions, links, teams, confirmed,
                                 opta_events=mid in independent, clock_links=clock_links)
                if moves:
                    relevant = [(s[1], actions.shots[s[1]]) for s in shots[mid] if actions and s[1] in actions.shots]
                    if actions and actions.unlinked_kicks:
                        relevant.extend(sorted(actions.unlinked_kicks.items()))
                    if actions and actions.unlinked_clocks:
                        relevant.extend(sorted(actions.unlinked_clocks.items()))
                    if actions and actions.kick_clubs:
                        relevant.extend(sorted(actions.kick_clubs.items()))
                    if actions and actions.linked_kick_sources:
                        relevant.extend(sorted(actions.linked_kick_sources.items()))
                    proof = _digest([owner, facts[mid], shots[mid], events[mid], relevant])
                    yield Change(sid, mid, owner[0], proof, moves)


def _apply(conn, planned, files):
    conn.execute("SET LOCAL lock_timeout = '2s'")
    pairs = {(change.owner, change.match) for change in planned}
    if _lock_and_verify_current_opta_matches(conn, pairs) != pairs:
        return "changed"
    if conn.execute("SELECT id FROM core.matches WHERE id=ANY(%s) AND computed_shootout IS NOT NULL",
                    ([c.match for c in planned],)).fetchone():
        return "changed"
    scope = _by_season((c.season, c.match) for c in planned)
    frozen = {(sid, mid): owner for sid, mid, owner in _owners(conn, scope, lock=True)}
    if {(o[0], mid) for (_, mid), o in frozen.items()} != pairs or list(_plan(conn, frozen, files, lock=True)) != planned:
        return "changed"
    updates, players = defaultdict(list), set()
    for change in planned:
        for no, key, player, old, target in change.moves:
            updates[change.season].append((change.match, no, key, old, target))
            if player is not None:
                players.add(player)
    for sid, rows in updates.items():
        result = conn.execute(
            """UPDATE core.shots s SET period=n.target::core.period, updated_at=now()
               FROM unnest(%s::integer[],%s::smallint[],%s::text[],%s::text[],%s::text[]) AS n(mid,no,key,prior,target)
               WHERE s.season_id=%s AND s.match_id=n.mid AND s.shot_no=n.no AND s.provider_shot_key=n.key
                 AND s.period=n.prior::core.period AND s.period IS DISTINCT FROM n.target::core.period""",
            (*map(list, zip(*rows)), sid))
        if result.rowcount != len(rows):
            raise RuntimeError("Shot changed during shoot-out repair")
    mids = {c.match for c in planned}
    _bump_matches_tx(conn, mids, calculate=mids, players=players)
    _journal_shots_agg_tx(conn, sorted(frozen), asset_prefix="kick_periods")
    return "ok"


def repair(conn, *, calc_conn=None, path=None, dry_run=False, at_most=None, plan_sha256=None):
    report = dict(status="ok", dry_run=dry_run, shots=0, matches=0, periods={}, updated=0)
    if (dry_run and (at_most is not None or plan_sha256 is not None)
            or not dry_run and (at_most is None or not 1 <= at_most <= 1000
                                or not re.fullmatch("[a-f0-9]{64}", plan_sha256 or ""))):
        return report | {"status": "invalid_scope"}
    if not conn.execute(f"SELECT pg_try_advisory_lock({_LOCK})").fetchone()[0]:
        return report | {"status": "locked"}
    try:
        if _pending(conn, periods_only=True):
            return report | {"status": "pending_calculations"}
        scope = _by_season(conn.execute(
            """SELECT season_id,id FROM core.matches WHERE status='finished' AND computed_shootout IS NULL
               AND home_penalty_score IS NOT NULL AND away_penalty_score IS NOT NULL
               AND home_penalty_score <> away_penalty_score"""))
        owners = {(s, m): o for s, m, o in _owners(conn, scope)}
        if not owners:
            return report if dry_run else report | {"status": "changed"}
        with _asset(path) as (asset, digest):
            _, files, _ = _scan_opta_shots_for_omids(asset, dict.fromkeys(o[0] for o in owners.values()))
        planned = list(_plan(conn, {k: o for k, o in owners.items() if o[0] in files}, files))
        changes = [(key, old, target) for c in planned for _, key, _, old, target in c.moves]
        report.update(plan=_digest([digest, planned]), shots=len(changes), matches=len(planned),
                      periods=dict(Counter(target for _, _, target in changes)), moves=changes[:1000])
        if dry_run:
            return report
        if len(changes) > at_most:
            return report | {"status": "too_many"}
        if report["plan"] != plan_sha256:
            return report | {"status": "changed"}
        if not planned:
            return report
        if _pending(conn):
            return report | {"status": "pending_calculations"}
        if not _can_refresh_shot_xg(calc_conn or conn):
            return report | {"status": "calculation_access_required"}
        try:
            with conn.transaction():
                result = _apply(conn, planned, files)
        except psycopg.errors.LockNotAvailable:
            return report | {"status": "locked"}
        if result != "ok":
            return report | {"status": result}
        report["updated"] = len(changes)
        _drain_shots_agg_pending(conn, calc_conn=calc_conn)
        if _pending(conn):
            report["status"] = "incomplete"
        return report
    finally:
        if not conn.closed:
            conn.execute(f"SELECT pg_advisory_unlock({_LOCK})")
