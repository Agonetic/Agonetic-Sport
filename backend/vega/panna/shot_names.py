"""Restore a reporter's text only. Never transfer an attempt to a player or change its result."""

from collections import Counter, defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import NamedTuple

import psycopg

from .halves import _by_season, _stored_actions
from .ingest import _bump_matches_tx, _lock_and_verify_current_opta_matches, _opta_team_map
from .missing_shot_periods import _LOCK, _OWNERS
from .native_identity import _identity_holds
from .ownership import _opta_shot_key, _scan_opta_shots_for_omids
from .shot_evidence import goal_action, reviewed_goal_keys, taker_label

MISSING_SQL = """SELECT match_id FROM core.shots WHERE season_id = %s
                 AND player_id IS NULL AND reported_player_name IS NULL AND provider_shot_key IS NOT NULL"""
SHOTS_SQL = """SELECT match_id, shot_no, provider_shot_key, team_id, player_id, minute, second, period::text,
                      outcome::text, x, y, is_blocked, is_own_goal, reported_player_name, reported_player_key
               FROM core.shots WHERE season_id = %s AND match_id = ANY(%s) ORDER BY match_id, shot_no"""


class Candidate(NamedTuple):
    season: int
    match: int
    owner: str
    number: int
    key: str
    team: int
    minute: int
    second: int | None
    period: str
    outcome: str
    x: float | None
    y: float | None
    blocked: bool
    own: bool
    fixture: tuple
    action: tuple | None
    actor: str | None


@contextmanager
def _asset(local):
    """Use a supplied snapshot for rehearsals or exactly one digest-verified release asset."""
    if local is not None:
        path = Path(local)
        with path.open("rb") as f:
            yield path, hashlib.file_digest(f, "sha256").hexdigest()
        return
    from . import sync

    token = os.environ.get("GITHUB_TOKEN")
    assets = [a for a in sync.discover_github_assets(token=token, releases=("opta-latest",))
              if a["release_tag"] == "opta-latest" and a["name"] == "opta_shot_events.parquet"]
    if len(assets) != 1:
        raise sync.PannaIntegrityError("Missing or repeated shot asset")
    asset, = assets
    expected = str(asset.get("sha256") or "").lower().removeprefix("sha256:")
    if not re.fullmatch("[0-9a-f]{64}", expected) or int(asset.get("size") or 0) <= 0:
        raise sync.PannaIntegrityError("Missing input digest or size")
    with TemporaryDirectory() as root:
        path, _, digest, size = sync._materialize_ephemeral(asset, Path(root), token=token)
        if digest != expected or size != asset["size"]:
            raise sync.PannaIntegrityError("Shot input mismatch")
        yield path, digest


def _scope(conn):
    for sid, in conn.execute("SELECT id FROM core.seasons ORDER BY id").fetchall():
        yield sid, sorted({mid for mid, in conn.execute(MISSING_SQL, (sid,))})


def _read(conn, scope, *, lock=False):
    holds = _identity_holds(conn, "match")
    for sid, mids in scope:
        for i in range(0, len(mids), 100):
            owners = {}
            for mid, owner, *facts in conn.execute(
                _OWNERS + (" FOR SHARE OF p, f" if lock else ""), (sid, mids[i:i+100])
            ):
                owners[mid] = None if mid in owners or holds.blocked(owner, mid) else (owner, *facts)
            if not owners:
                continue
            rows = conn.execute(SHOTS_SQL + (" FOR UPDATE" if lock else ""), (sid, sorted(owners))).fetchall()
            counts = Counter((mid, key) for mid, _, key, *_ in rows)
            targets = sorted({mid for mid, _, key, *_ in rows if key in reviewed_goal_keys()})
            evidence = _stored_actions(conn, sid, targets, reviewed_goal_keys(), lock=lock) if targets else {}
            for mid, number, key, team, player, minute, second, period, outcome, x, y, blocked, own, name, actor in rows:
                fixture = owners[mid]
                if (not fixture or player is not None or name is not None or not _opta_shot_key(key)
                        or counts[mid, key] != 1 or None in (team, minute, period, outcome)
                        or team not in fixture[1:3]):
                    continue
                yield Candidate(sid, mid, fixture[0], number, key, team, minute, second, period,
                                outcome, x, y, blocked, own, fixture, goal_action(evidence.get((sid, mid)), key), actor)


def _same_position(a, b):
    return a == b or a is not None and b is not None and abs(a - b) <= 0.00011


def _same_block_marker(stored, reported):
    # Older imports wrote False for an absent marker. This compatibility is
    # one-way, only for matching evidence. Never rewrite the stored flag.
    return stored == reported or (reported is None and stored is False)


def _plan(conn, candidates, source, *, lock=False):
    # A provider key re-assigned to another team or left behind by a merger is not proof.
    team_map = _opta_team_map(conn)
    ids = sorted({s.team for s in candidates})
    current = set(conn.execute(
        """SELECT provider_key, entity_id FROM core.provider_ids WHERE entity_type='team'
           AND provider='opta' AND is_current AND entity_id=ANY(%s) ORDER BY entity_id"""
        + (" FOR SHARE" if lock else ""), (ids,)).fetchall()) if ids else set()
    for s in candidates:
        raw = source.get((s.owner, s.key))
        if raw is None:
            continue
        _, sec, _, club, _, minute, taker, x, y, _, _, _, _, _, outcome, _, _, blocked, own, label = raw
        if ((club, s.team) not in current or team_map.get(club) != s.team or s.minute != minute
                or s.second is not None and s.second != sec or s.outcome != outcome
                or s.actor is not None and s.actor != taker
                or not _same_block_marker(s.blocked, blocked) or s.own != own
                or not _same_position(s.x, x) or not _same_position(s.y, y)):
            continue
        name, reviewed = taker_label((club, taker, label), s.fixture, s.key, s.team, minute, sec, s.period,
                                     outcome, own, x, y, action=s.action)
        if name:
            yield s, name, reviewed


def _apply(conn, planned, source):
    conn.execute("SET LOCAL lock_timeout = '2s'")
    owners = {(s.owner, s.match) for s, _, _ in planned}
    if _lock_and_verify_current_opta_matches(conn, owners) != owners:
        return "changed"
    scope = _by_season((s.season, s.match) for s, _, _ in planned)
    frozen = list(_read(conn, scope.items(), lock=True))
    if list(_plan(conn, frozen, source, lock=True)) != planned:
        return "changed"
    batches = defaultdict(list)
    for s, name, reviewed in planned:
        batches[s.season].append((s.match, s.number, name, reviewed, source[s.owner, s.key][6]))
    for sid, rows in batches.items():
        updated = conn.execute(
            """UPDATE core.shots s SET reported_player_name = n.name, reviewed_scorer = n.reviewed,
                      reported_player_key = n.actor, updated_at = now()
               FROM unnest(%s::integer[], %s::smallint[], %s::text[], %s::boolean[], %s::text[])
                    AS n(mid, no, name, reviewed, actor)
               WHERE s.season_id = %s AND s.match_id = n.mid AND s.shot_no = n.no
                 AND s.player_id IS NULL AND s.reported_player_name IS NULL""",
            (*map(list, zip(*rows)), sid))
        if updated.rowcount != len(rows):
            raise RuntimeError("Shot names changed during the repair")
    _bump_matches_tx(conn, {s.match for s, _, _ in planned}, calculate=set())
    return "ok"


def repair(conn, *, path=None, dry_run=False, at_most=None, plan_sha256=None):
    """Bind the write to the source file AND the exact reviewed match and shot facts."""
    report = dict(status="ok", dry_run=dry_run, shots=0, matches=0, periods={}, updated=0)
    if (dry_run and (at_most is not None or plan_sha256 is not None)
            or not dry_run and (at_most is None or not 1 <= at_most <= 10000
                                or not re.fullmatch("[a-f0-9]{64}", plan_sha256 or ""))):
        return report | {"status": "invalid_scope"}
    if not conn.execute(f"SELECT pg_try_advisory_lock({_LOCK})").fetchone()[0]:
        return report | {"status": "locked"}
    try:
        candidates = list(_read(conn, _scope(conn)))
        if not candidates:
            return report if dry_run else report | {"status": "changed"}
        with _asset(path) as (asset, digest):
            _, files, _ = _scan_opta_shots_for_omids(asset, dict.fromkeys(s.owner for s in candidates))
            source = {(owner, r[2]): r for owner, rows in files.items() for r in rows}
        planned = list(_plan(conn, candidates, source))
        token = hashlib.sha256(json.dumps([digest, planned], default=str, allow_nan=False).encode()).hexdigest()
        report.update(plan=token, shots=len(planned), matches=len({s.match for s, _, _ in planned}),
                      periods=dict(Counter(s.period for s, _, _ in planned)))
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
