"""Replay consumed substitution reports without authorising a new score or a team link."""

from datetime import date
import json
from pathlib import Path

from . import reviewed_results as results
from .reviewed_own_goals import confirmed_owners

_SOURCE = Path(__file__).parents[1] / "sources/data/reviewed_cup_restarts.json"


def sheets():
    book = {}
    for r in json.loads(_SOURCE.read_text()):
        key = r["match"]
        side, off, on, actor = r["restart"]
        game, code, home, away = r["report"]
        final, regular, extra, penalties = results._line(r["result"])
        if (set(r) != {"match", "date", "season", "competition", "clubs", "half", "result", "report", "restart", "source"}
                or not all((key, game, code, home, away, off, on, actor)) or home == away or off == on
                or side not in ("home", "away") or len(r["clubs"]) != 2 or len(set(r["clubs"])) != 2
                or key in book or key in results.reports() or not results._reference(r["source"])
                or extra != final or None in regular or penalties != results._NONE
                or any(x < y for x, y in zip(final, regular))):
            raise ValueError("Invalid cup restart evidence")
        date.fromisoformat(r["date"])
        # There is only one acceptable score. Never manufacture an earlier result.
        r["result"] = final, regular, extra, penalties
        book[key] = r
    return book


def verified(conn, change, pairs, *, lock):
    """Require the very same fixture, official substitution and previously applied report."""
    c, r = change, change.sheet
    if c.computed is not None or c.decider is not None or tuple(r["half"]) != c.half:
        return False
    side, off, on, actor = r["restart"]
    home = side == "home"
    owners = confirmed_owners(conn, {("player", off), ("player", on)})
    players = owners.get(("player", off)), owners.get(("player", on))
    if None in players or players[0] == players[1]:
        return False
    # A sequence change may place a 90+ goal before the restart. Only the
    # independently identified substitution may change period.
    sub, placed = pairs[-1]
    if ((sub.kind, sub.team, sub.player, sub.related, sub.minute, sub.period)
            != ("substitution", c.home if home else c.away, *players, 90, "second_half")):
        return False
    seat = sub.seq
    for old, new in pairs[:-1]:
        if (old.period != "second_half" or (old.minute or 0) < 90
                or old.seq <= seat or old._replace(seq=seat) != new):
            return False
        seat = old.seq
    if placed != sub._replace(seq=seat, period="extra_time"):
        return False
    proof = conn.execute(
        """SELECT g.game_key,g.competition_code,g.home_club,g.away_club,a.player_key
           FROM ops.match_reports p
           JOIN ops.provider_games g ON g.match_id=p.match_id AND g.game_key=p.game_key
           JOIN ops.match_report_actions a ON a.season_id=p.season_id AND a.match_id=p.match_id
           JOIN core.matches m ON m.id=p.match_id AND m.season_id=p.season_id
           WHERE p.season_id=%s::smallint AND p.match_id=%s AND p.applied_at IS NOT NULL
             AND g.season_year=m.season_id AND g.played_on=m.match_date
             AND (p.minutes,p.shoot_out,g.minutes,g.shoot_out)=(120,false,120,false)
             AND (p.home_score,p.away_score)=(m.home_score,m.away_score)
             AND (g.home_score,g.away_score)=(m.home_score,m.away_score)
             AND m.computed_extra_time IS NULL AND NOT EXISTS (SELECT FROM core.match_redirects x WHERE x.match_id=m.id)
             AND a.kind='substitution' AND a.home=%s AND a.minute=91 AND a.added=0"""
        + (" FOR SHARE OF p,g,a" if lock else ""), (c.sid, c.mid, home)).fetchall()
    return proof == [(*r["report"], actor)]


def repair(conn, **options):
    return results.repair(conn, **options, restarts=True)
