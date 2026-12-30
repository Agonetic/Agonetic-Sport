"""Fill missing Opta shot periods from the same match's actions or a reviewed historical report."""

from collections import Counter, defaultdict
from functools import cache
import json
from pathlib import Path
from typing import NamedTuple

import psycopg

from .catalog import normalize_opta_shot_coords
from .halves import PERIODS, _by_season
from .ingest import (
    _SHOTS_AGG_PENDING_TAG, _bump_matches_tx, _drain_shots_agg_pending, _journal_shots_agg_tx,
    _lock_and_verify_current_opta_matches, _map_shot_outcome,
)
from .native_identity import _identity_holds
from .reconcile import _can_delete_agg, _run_tx_with_retry


_LOCK = "hashtextextended('vega_v2_panna_sync', 0)"
_MAX_SHOTS = 1000
MISSING_SQL = """SELECT match_id FROM core.shots WHERE season_id = %s AND period IS NULL"""
SHOTS_SQL = """SELECT match_id, shot_no, provider_shot_key, team_id, player_id, minute, outcome::text, x, y, period
               FROM core.shots WHERE season_id = %s AND match_id = ANY(%s) ORDER BY match_id, shot_no"""
ACTIONS_SQL = """SELECT match_id, event_id::text, team_id, player_id, minute, type_code, period_code, x, y
                 FROM core.match_actions WHERE season_id = %s AND match_id = ANY(%s)
                   AND event_id::text = ANY(%s)"""
_OWNERS = """SELECT m.id, p.provider_key, m.home_team_id, m.away_team_id, m.match_date, m.home_score, m.away_score
             FROM core.matches m
             JOIN core.provider_ids p ON p.entity_type = 'match' AND p.provider = 'opta' AND p.entity_id = m.id AND p.is_current
             JOIN ops.family_provenance f ON f.match_id = m.id AND f.family = 'shots' AND f.provider = 'opta'
             WHERE m.season_id = %s AND m.id = ANY(%s) AND m.status = 'finished'
               AND NOT EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id = m.id)
               AND NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id = m.id)
             ORDER BY m.id"""


class _Shot(NamedTuple):
    season: int
    match: int
    owner: str
    number: int
    key: str
    team: int
    player: int | None
    minute: int
    outcome: str
    x: float | None
    y: float | None
    action: tuple | None
    period: str


@cache
def _reviews():
    path = Path(__file__).parents[1] / "sources" / "data" / "reviewed_shot_periods.json"
    reviews = {}
    for record in json.loads(path.read_text())["matches"]:
        for shot in record["shots"]:
            key = record["match"], shot["event"]
            if (key in reviews or not record["source"] or shot["period"] not in ("first_half", "second_half")
                    or shot["side"] not in ("home", "away") or shot["outcome"] not in ("saved", "miss", "post")):
                raise ValueError("Invalid or duplicate historical shot review")
            reviews[key] = (record["date"], tuple(record["score"]), shot)
    return reviews


def _reviewed_period(fixture, key, team, player, minute, outcome, x, y):
    owner, home, away, day, h, a = fixture
    review = _reviews().get((owner, key))
    if review is None or None in (player, day, h, a, x, y):
        return None
    date, score, shot = review
    if (day.isoformat() == date and (h, a) == score and team == (home if shot["side"] == "home" else away)
            and minute == shot["minute"] and outcome == shot["outcome"]
            and abs(x - shot["x"]) <= 0.00011 and abs(y - shot["y"]) <= 0.00011):
        return shot["period"]
    return None


def _supported_period(action, team, player, minute, outcome, x, y):
    side, taker, clock, kind, code, ax, ay = action
    if (kind not in (13, 14, 15, 16) or side != team or taker is None or clock is None or clock != minute
            or _map_shot_outcome(False, kind) != outcome):
        return None
    if player is not None:
        return PERIODS.get(code) if taker == player else None
    # When the shot lacks a player link, require the same precise location in both feeds.
    # Keep goals and shoot-outs out of this fallback. Never infer or write a player.
    if kind == 16 or code == 5:
        return None
    mx, my, _, _ = normalize_opta_shot_coords(ax, ay, None, None)
    if (None not in (x, y, mx, my) and abs(mx - x) <= 0.00011 and abs(my - y) <= 0.00011):
        return PERIODS.get(code)
    return None


def _scope(conn, provider_key):
    if provider_key is not None:
        for sid, mid in conn.execute(
            """SELECT m.season_id, m.id FROM core.provider_ids p JOIN core.matches m ON m.id = p.entity_id
               WHERE p.entity_type = 'match' AND p.provider = 'opta' AND p.is_current AND p.provider_key = %s""", (provider_key,)):
            yield sid, [mid]
        return
    for sid, in conn.execute("SELECT id FROM core.seasons ORDER BY id").fetchall():
        yield sid, sorted({mid for mid, in conn.execute(MISSING_SQL, (sid,))})


def _read(conn, scope, provider_key, counts, *, lock=False):
    holds = _identity_holds(conn, "match")
    for sid, mids in scope:
        for start in range(0, len(mids), 100):
            batch = mids[start:start + 100]
            owners = {mid: (key, *facts) for mid, key, *facts in conn.execute(
                _OWNERS + (" FOR SHARE OF p, f" if lock else ""), (sid, batch))
                if (provider_key is None or key == provider_key) and not holds.blocked(key, mid)}
            counts["held_matches"] += len(batch) - len(owners)
            if not owners:
                continue
            shots = conn.execute(SHOTS_SQL + (" FOR UPDATE" if lock else ""), (sid, sorted(owners))).fetchall()
            keys = Counter((mid, key) for mid, _, key, *_ in shots)
            missing = [row for row in shots if row[-1] is None]
            counts["missing"] += len(missing)
            if not missing:
                continue
            raw = {}
            params = sid, sorted({row[0] for row in missing}), sorted({row[2] for row in missing if row[2]})
            for mid, key, *details in conn.execute(ACTIONS_SQL + (" FOR SHARE" if lock else ""), params):
                raw[mid, key] = None if (mid, key) in raw else tuple(details)
            for mid, number, key, team, player, minute, outcome, x, y, _ in missing:
                owner, home, away = owners[mid][:3]
                action = raw.get((mid, key))
                if not key or keys[mid, key] != 1 or team is None or team not in (home, away):
                    continue
                if (mid, key) not in raw:
                    # A duplicate, a different type, or a contradiction is never missing evidence.
                    period = _reviewed_period(owners[mid], key, team, player, minute, outcome, x, y)
                elif action is not None:
                    period = _supported_period(action, team, player, minute, outcome, x, y)
                else:
                    continue
                if period is not None:
                    counts["reviewed"] += int(action is None)
                    yield _Shot(sid, mid, owner, number, key, team, player, minute, outcome, x, y, action, period)


def _pending(conn):
    return conn.execute(
        "SELECT EXISTS (SELECT 1 FROM ops.panna_sync_state WHERE release_tag = %s AND status = 'pending')",
        (_SHOTS_AGG_PENDING_TAG,)).fetchone()[0]


def _apply(conn, planned, kicks):
    """Lock as the loaders do. Re-read all evidence under the locks before writing any season."""
    conn.execute("SET LOCAL lock_timeout = '2s'")
    owners = {(row.owner, row.match) for row in planned}
    if _lock_and_verify_current_opta_matches(conn, owners) != owners:
        return "changed"
    scope = _by_season((row.season, row.match) for row in planned)
    if list(_read(conn, scope.items(), None, Counter(), lock=True)) != planned:
        return "changed"
    by_season = defaultdict(list)
    for row in planned:
        by_season[row.season].append((row.match, row.number, row.period))
    for sid, rows in by_season.items():
        changed = conn.execute(
            """UPDATE core.shots s SET period = n.period::core.period, updated_at = now()
               FROM unnest(%s::integer[], %s::smallint[], %s::text[]) AS n(mid, no, period)
               WHERE s.season_id = %s AND s.match_id = n.mid AND s.shot_no = n.no AND s.period IS NULL""",
            (*map(list, zip(*rows)), sid))
        if changed.rowcount != len(rows):
            raise RuntimeError("Shot periods changed during the repair")
    _bump_matches_tx(conn, {row.match for row in planned}, calculate={mid for _, mid in kicks},
                     players={row.player for row in planned if row.player is not None})
    if kicks:
        _journal_shots_agg_tx(conn, sorted(kicks), asset_prefix="missing_periods")
    return "ok"


def repair_missing_shot_periods(conn, *, provider_key=None, at_most=None, dry_run=False, calc_conn=None):
    """Preview all seasons, or apply one bounded plan. No score, event, existing period or shot number is rewritten."""
    report = dict(status="ok", dry_run=dry_run, matched_seasons=0, matches=0, shots=0, shoot_outs=0, updated=0)
    if (provider_key is not None and not provider_key.strip()
            or at_most is not None and not 1 <= at_most <= _MAX_SHOTS
            or not dry_run and provider_key is None and at_most is None):
        return report | {"status": "invalid_scope", "error": "Select --provider-key or bound writes with --at-most 1..1000"}
    if not conn.execute(f"SELECT pg_try_advisory_lock({_LOCK})").fetchone()[0]:
        return report | {"status": "locked"}
    try:
        scope = _scope(conn, provider_key)
        if provider_key is not None:
            scope = list(scope)
            if not scope:
                return report | {"status": "not_found"}
        planned, matches, kicks = [], set(), set()
        counts, periods, by_season = Counter(missing=0, held_matches=0, reviewed=0), Counter(), Counter()
        limit = at_most or 128
        for row in _read(conn, scope, provider_key, counts):
            matches.add((row.season, row.match))
            periods[row.period] += 1
            by_season[row.season] += 1
            if row.period == "penalties":
                kicks.add((row.season, row.match))
            if not dry_run and len(planned) < limit:
                planned.append(row)
        report.update(counts, matched_seasons=len(by_season), matches=len(matches), shots=sum(periods.values()),
                      shoot_outs=len(kicks), periods=dict(periods), shots_by_season=dict(by_season))
        if dry_run or not planned:
            return report
        if report["shots"] > limit:
            return report | {"status": "too_many"}
        # The shared drain processes its whole queue. Never take another import's pending work.
        if kicks and _pending(conn):
            return report | {"status": "pending_calculations"}
        if kicks and not _can_delete_agg(calc_conn or conn):
            return report | {"status": "calculation_access_required"}
        try:
            status = _run_tx_with_retry(conn, lambda: _apply(conn, planned, kicks), label="missing_shot_periods")
        except psycopg.errors.LockNotAvailable:
            return report | {"status": "locked"}
        if status != "ok":
            return report | {"status": status}
        report["updated"] = len(planned)
        if kicks:
            _drain_shots_agg_pending(conn, calc_conn=calc_conn)
            if _pending(conn):
                report["status"] = "incomplete"
        return report
    finally:
        if not conn.closed:
            conn.execute(f"SELECT pg_advisory_unlock({_LOCK})")
