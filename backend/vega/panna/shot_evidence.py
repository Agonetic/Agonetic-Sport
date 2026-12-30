"""The same evidence rules for an Opta import, a replay and a bounded historical repair."""
from functools import cache
import json
from pathlib import Path

from ..shot_labels import shot_label
from .catalog import normalize_opta_shot_coords

PERIODS = {1: "first_half", 2: "second_half", 3: "extra_time", 4: "extra_time", 5: "penalties"}


def shot_outcome(is_goal: bool, type_id: int | None) -> str | None:
    if is_goal or type_id == 16:
        return "goal"
    if type_id == 14:
        return "post"
    if type_id == 15:
        return "saved"
    if type_id == 13:
        return "miss"
    return None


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


def has_review(owner, key):
    return (owner, key) in _reviews()


def reviewed_period(fixture, key, team, player, minute, outcome, x, y, second=None):
    owner, home, away, day, h, a = fixture
    review = _reviews().get((owner, key))
    if review is None or None in (player, day, h, a, x, y):
        return None
    date, score, shot = review
    if (day.isoformat() == date and (h, a) == score and team == (home if shot["side"] == "home" else away)
            and (second is None or second == shot["second"]) and minute == shot["minute"] and outcome == shot["outcome"]
            and abs(x - shot["x"]) <= 0.00011 and abs(y - shot["y"]) <= 0.00011):
        return shot["period"]
    return None


def supported_period(action, team, player, minute, outcome, x, y, second=None):
    side, taker, clock, kind, code, ax, ay, tick = action
    if team is None or (second is not None and tick is not None and second != tick):
        return None
    if (kind not in (13, 14, 15, 16) or side != team or taker is None or clock is None or clock != minute
            or shot_outcome(False, kind) != outcome):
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


@cache
def _reviewed_keys():
    return frozenset(k for _, k in (*_reviews(), *_goal_names()))


def reviewed_fixtures(conn, mids, incoming):
    """Probe only historical reports that could cover an incoming attempt, including a full rebuild."""
    if incoming is not None:
        keys = _reviewed_keys()
        mids = [mid for mid in mids if any(k in keys for k, _ in incoming.get(mid, ()))]
    if not mids:
        return {}
    owners = {owner for owner, _ in (*_reviews(), *_goal_names())}
    rows = conn.execute(
        """SELECT m.id,p.provider_key,m.home_team_id,m.away_team_id,m.match_date,m.home_score,m.away_score
           FROM core.matches m JOIN core.provider_ids p
             ON p.entity_type='match' AND p.provider='opta' AND p.entity_id=m.id AND p.is_current
           WHERE m.id=ANY(%s) AND p.provider_key=ANY(%s) AND m.status='finished'
           AND NOT EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id=m.id)
           AND NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id)""",
        (list(mids), sorted(owners))).fetchall()
    if not rows:
        return {}
    from .native_identity import _identity_holds
    holds = _identity_holds(conn, "match")
    return {mid: (owner, *facts) for mid, owner, *facts in rows if not holds.blocked(owner, mid)}


@cache
def _goal_names():
    path = Path(__file__).parents[1] / "sources" / "data" / "reviewed_shot_names.json"
    records = {}
    for r in json.loads(path.read_text())["shots"]:
        key = r["match"], r["event"]
        if (key in records or not r["source"] or not r["evidence"] or not r["team"]
                or r["side"] not in ("home", "away") or r["period"] not in ("first_half", "second_half", "extra_time")
                or not r["name"] or shot_label(r["name"]) != r["name"]):
            raise ValueError("Invalid or duplicate historical scorer review")
        records[key] = r
    return records


@cache
def reviewed_goal_keys():
    return frozenset(k for (_, k), r in _goal_names().items() if r.get("period_verified"))


def _reviewed_goal(fixture, key, team, minute, second, own_goal, x, y):
    owner, home, away, day, h, a = fixture
    record = _goal_names().get((owner, key))
    if record is None or day is None or team is None:
        return None
    if (day.isoformat() != record["date"] or [h, a] != record["score"]
            or team != (home if record["side"] == "home" else away) or own_goal != record["own_goal"]
            or minute != record["minute"] or second != record["second"]):
        return None
    for actual, expected in ((x, record["x"]), (y, record["y"])):
        if actual != expected and (actual is None or expected is None or abs(actual - expected) > 0.00011):
            return None
    return record


def reviewed_goal_period(fixture, key, row, raw):
    """Only a review of the period itself can outrank the clock. Never override an explicit conflict."""
    if not fixture or row.player is not None or not row.goal:
        return None
    r = _reviewed_goal(fixture, key, row.team, row.minute, row.second, row.own, row.x, row.y)
    if not r or not r.get("period_verified"):
        return None
    if raw is not None and key in raw.shots:
        action = raw.shots[key]
        if not action:
            return None
        team, player, minute, kind, code, ax, ay, tick = action
        if (team != row.team or player is not None or minute != row.minute or kind != 16
                or PERIODS.get(code) != r["period"] or tick != row.second):
            return None
    return r["period"]


def taker_label(source, fixture, key, team, minute, second, period, outcome, own_goal, x, y):
    """Use a name on this attempt, or a separately corroborated goal when the feed omits the taker."""
    if source is None:
        return None
    raw_team, raw_player, name = source
    if name or raw_player or not fixture or outcome != "goal":
        return shot_label(name)
    r = _reviewed_goal(fixture, key, team, minute, second, own_goal, x, y)
    if r and raw_team == r["team"] and period == r["period"]:
        return r["name"]
    return None
