"""Paired starts and ends of play for individually reviewed historical attempts.

An action and a shot can report different seconds or coordinates. Validate each
against its own record. The result is a period, never an identity or a new event.
"""

from collections import defaultdict
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
from typing import NamedTuple

from . import shot_clock_proof as proof
from .catalog import safe_bigint, safe_smallint, safe_str
from .shot_evidence import PERIODS, shot_outcome


_BOOK = Path(__file__).parents[1] / "sources/data/reviewed_shot_boundaries.json"
_DIGEST = "bb7596701be977d415bcc342bc386539bbec50ea196524eaf7c3f0cabd0a8292"


def _hash(value):
    return sha256(value.encode()).hexdigest() if value else None


@cache
def catalog():
    raw = _BOOK.read_bytes()
    if sha256(raw).hexdigest() != _DIGEST:
        raise ValueError("unreviewed shot periods")
    index = {}
    for owner, game in json.loads(raw).items():
        bounds = game["bounds"]
        if (len(bounds) != 8 or len({r[5] for r in bounds}) != 8 or bounds != sorted(bounds)
                or len(set(game["clubs"])) != 2):
            raise ValueError("unpaired period markers")
        for i, (a, b) in enumerate(zip(bounds[::2], bounds[1::2])):
            if (b[0] != a[0]+1 or a[1:5] != b[1:5] or a[1:3] != [(32, 30)[i % 2], i//2+1]):
                raise ValueError("inconsistent period markers")
        for key, entry in game["attempts"].items():
            code = entry["phase"]
            start, end = bounds[(code-1)*4+1:(code-1)*4+3]
            ordinal, minute, second, *_ = entry["action"]
            if (key in index or not entry["urls"] or code not in (1, 2)
                    or entry["outcome"] != shot_outcome(False, entry["kind"])
                    or entry["side"] not in ("home", "away")
                    or not start[0] < ordinal < end[0]
                    or not start[3:5] <= [minute, second] <= end[3:5]
                    or not start[3:5] <= entry["shot"][:2] <= end[3:5]):
                raise ValueError("unverified break")
            index[key] = (owner, game, entry)
    return index


class Evidence(NamedTuple):
    team: int
    player: int | None
    clock: proof.Clock
    markers: list
    ordinal: int


def _same(x, y):
    # The database stores real coordinates. No tolerance for clock disagreements.
    return x == y or x is not None and y is not None and abs(x - y) <= 0.00011


def _verified(key, ordinal, c, marks, fixture, clubs, active):
    owner, game, entry = catalog()[key]
    home, away = [clubs.get(("team", k)) for k in game["clubs"]]
    if (None in (home, away) or home == away or not fixture or fixture[:3] != (owner, home, away)
            or str(fixture[3]) != game["day"] or list(fixture[4:]) != game["score"]
            or marks != game["bounds"]):
        return None
    side = int(entry["side"] == "away")
    team = (home, away)[side]
    pos, minute, sec, x, y = entry["action"]
    if (c.team != team or c.club not in (None, game["clubs"][side])
            or (ordinal, c.kind, c.code, c.minute, c.second) != (pos, entry["kind"], entry["phase"], minute, sec)
            or not _same(c.x, x) or not _same(c.y, y)):
        return None
    # Compare against an existing credit only. A moved profile must not
    # create a credit on a previously anonymous shot.
    actor = entry["actor_sha256"]
    person = active.get(actor) if actor else None
    if (actor and not person or c.player not in (None, person)
            or c.actor and _hash(c.actor) != actor or actor and c.player is None and not c.actor):
        return None
    return Evidence(team, person, c, marks, ordinal)


_BOUNDARIES = """
SELECT match_id,ordinal,type_code,period_code,minute,second,event_id,
       team_id,player_id,x,y,source_team_key,source_player_key
FROM core.match_actions WHERE season_id=%s AND match_id=ANY(%s::integer[])
  AND ((type_code IN (30,32) AND period_code IN (1,2)) OR event_id=ANY(%s::bigint[]))
ORDER BY match_id,ordinal
"""


def load(conn, sid, pairs, *, lock=False):
    """Only probe matches containing a registered key, including on re-import."""
    from .kick_periods import _owners

    reviewed = catalog()
    wanted = {(mid, key) for mid, key in pairs if key in reviewed}
    if not wanted:
        return {}
    ids = sorted({mid for mid, _ in wanted})
    fixtures = {mid: f for _, mid, f in _owners(conn, {sid: ids}, lock=lock)}
    keys = sorted({int(k) for _, k in wanted} | {r[-1] for _, k in wanted for r in reviewed[k][1]["bounds"]})
    marks, actions = defaultdict(list), defaultdict(list)
    suffix = " FOR SHARE" if lock else ""
    for mid, pos, kind, code, minute, sec, event, team, player, x, y, club, actor in conn.execute(
            _BOUNDARIES + suffix, (sid, ids, keys)):
        if (mid, str(event)) in wanted:
            actions[mid, str(event)].append((pos, proof.Clock(team, player, minute, kind, code, x, y, sec, club, actor)))
        else:
            # Also keep collisions between a marker and an unrelated raw action.
            marks[mid].append([pos, kind, code, minute, sec, event])
    clubs = proof.bindings(conn, (), clubs={c for _, k in wanted for c in reviewed[k][1]["clubs"]}, lock=lock)
    clocks = [clock for rows in actions.values() for _, clock in rows]
    linked = sorted({c.player for c in clocks if c.player})
    external = sorted({c.actor for c in clocks if c.actor})
    active = {}
    if linked or external:
        active = {_hash(k): pid for k, pid in conn.execute("""
            SELECT p.provider_key,p.entity_id FROM core.provider_ids p JOIN core.players v ON v.id=p.entity_id
            WHERE p.entity_type='player' AND p.provider='opta' AND p.is_current AND v.merged_into IS NULL
              AND (p.entity_id=ANY(%s::integer[]) OR p.provider_key=ANY(%s::text[]))
            ORDER BY p.provider_key""" + (" FOR SHARE OF p,v" if lock else ""), (linked, external))}
    result = {}
    for (mid, key), rows in actions.items():
        if len(rows) == 1:
            witness = _verified(key, *rows[0], marks[mid], fixtures.get(mid), clubs, active)
            if witness:
                result[mid, key] = witness
    return result


def same_attempt(key, row, *, source=None, stored=None):
    """Validate the incoming shot file or the stored shot before accepting a clock."""
    _, game, entry = catalog()[key]
    minute, tick, x, y = entry["shot"]
    if (row.minute != minute or row.second not in (None, tick) or row.goal != (entry["kind"] == 16)
            or row.own or row.penalty or row.outcome != entry["outcome"]
            or not _same(row.x, x) or not _same(row.y, y)):
        return False
    if stored:
        actor, situation, blocked = stored
        if (actor and _hash(actor) != entry["actor_sha256"]
                or situation != entry["situation"] or blocked != entry["blocked"]):
            return False
    if source:
        club, actor, situation, blocked = source
        if (club != game["clubs"][int(entry["side"] == "away")] or _hash(actor) != entry["actor_sha256"]
                or situation != entry["situation"] or row.second != tick
                or blocked != entry["blocked"] and not (blocked is None and entry["blocked"] is False)):
            return False
    return True


def period(key, witness, row, *, source=None, raw=None, stored=None):
    if (not witness or row.team != witness.team or row.player != witness.player
            or not same_attempt(key, row, source=source, stored=stored)):
        return None
    _, game, entry = catalog()[key]
    if raw is not None:
        action = raw.unlinked_clocks.get(key) or raw.shots.get(key)
        c = witness.clock
        if (not action or action[0] != c.team or action[1] not in (None, witness.player)
                or action[2:5] != c[2:5] or action[7] != c.second
                or not _same(action[5], c.x) or not _same(action[6], c.y)
                or len(action) > 8 and action[8] not in (None, game["clubs"][int(entry["side"] == "away")])
                or action[1] is None and _hash(action[9] if len(action) > 8 else None) != entry["actor_sha256"]):
            return None
    return PERIODS[entry["phase"]]


def check_file(data, match_map, halves):
    """A standalone action replay has not published its new ordinals to the database.

    Check just the reviewed fixtures in this file. Keep absent keys distinct from
    collisions. An unrelated partial publication must not erase a verified half.
    """
    import pyarrow.dataset as ds

    selected = {}
    for key, (owner, game, _) in catalog().items():
        target = match_map.get(owner)
        if target and (raw := halves.get((target[1], target[0]))) is not None:
            selected[owner] = (game, raw)
    if not selected:
        return
    columns = ["match_id", "event_id", "type_id", "period_id", "minute", "team_id", "player_id"]
    if "second" in data.schema.names:
        columns.append("second")
    offsets, markers, attempts = defaultdict(int), defaultdict(list), defaultdict(list)
    marker_ids = {owner: {v[5] for v in game["bounds"]} for owner, (game, _) in selected.items()}
    for batch in data.to_batches(columns=columns, filter=ds.field("match_id").isin(list(selected))):
        for owner, event, kind, phase, minute, club, actor, *ticks in zip(*batch.to_pydict().values()):
            pos = offsets[owner]
            offsets[owner] += 1
            event = safe_bigint(event, strict_exact=True)
            code = safe_smallint(phase, strict_exact=True)
            kind = safe_smallint(kind, strict_exact=True)
            if event in marker_ids[owner] or kind in (30, 32) and code in (1, 2):
                markers[owner].append([pos, kind, code, safe_smallint(minute, strict_exact=True),
                                       safe_smallint(ticks[0], strict_exact=True) if ticks else None, event])
            if str(event) in selected[owner][0]["attempts"]:
                attempts[owner, str(event)].append((pos, safe_str(club), _hash(safe_str(actor))))
    for owner, (game, raw) in selected.items():
        for key, entry in game["attempts"].items():
            rows = attempts[owner, key]
            if not rows and key not in raw.shots:
                continue
            club = game["clubs"][int(entry["side"] == "away")]
            if markers[owner] != game["bounds"] or rows != [(entry["action"][0], club, entry["actor_sha256"])]:
                raw.discard(key)
