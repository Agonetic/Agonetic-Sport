"""The same evidence rules for an Opta import, a replay and a bounded historical repair."""
from functools import cache
import json
from pathlib import Path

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
    return frozenset(k for _, k in _reviews())


def reviewed_fixtures(conn, mids, incoming):
    """Probe only historical reports that could cover an incoming attempt, including a full rebuild."""
    if incoming is not None:
        keys = _reviewed_keys()
        mids = [mid for mid in mids if any(k in keys for k, _ in incoming.get(mid, ()))]
    if not mids:
        return {}
    rows = conn.execute(
        """SELECT m.id,p.provider_key,m.home_team_id,m.away_team_id,m.match_date,m.home_score,m.away_score
           FROM core.matches m JOIN core.provider_ids p
             ON p.entity_type='match' AND p.provider='opta' AND p.entity_id=m.id AND p.is_current
           WHERE m.id=ANY(%s) AND p.provider_key=ANY(%s) AND m.status='finished'
           AND NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id)""",
        (list(mids), sorted({owner for owner, _ in _reviews()}))).fetchall()
    if not rows:
        return {}
    from .native_identity import _identity_holds
    holds = _identity_holds(conn, "match")
    return {mid: (owner, *facts) for mid, owner, *facts in rows if not holds.blocked(owner, mid)}
