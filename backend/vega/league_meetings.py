"""Calendar sources may confirm a reviewed match. Nearby fixtures require a check."""

from datetime import date, datetime
from functools import cache
import json
from pathlib import Path


@cache
def _original_dates():
    # A provider may reissue a match with a different key on the former day.
    # A dated sheet covers those two dates, not the intervening return legs.
    reviews = json.loads((Path(__file__).parent / "sources/data/historical_league_results.json").read_text())
    return {
        ("league-sheet:" + s["evidence"], date.fromisoformat(s["kickoff"][:10])): date.fromisoformat(s["previous"][0])
        for r in reviews for s in r["sheets"]
        if s["decision"] == "finish" and s["previous"][0] and s["previous"][0] != s["kickoff"][:10]
    }


class ReviewedMeetings:
    def __init__(self, conn, edition=None):
        self.ids = set()
        self.by_pair = {}
        self._holds = None
        self.previous = {}
        for mid, ed, day, home, away, status, h, a, key in conn.execute(
            """SELECT m.id,m.competition_season_id,m.match_date,m.home_team_id,m.away_team_id,
                      m.status::text,m.home_score,m.away_score,p.provider_key
               FROM core.provider_ids p JOIN core.matches m ON m.id=p.entity_id
               WHERE p.entity_type='match' AND p.provider='vega' AND p.is_current
                 AND p.provider_key LIKE 'league-sheet:%%' AND m.source='vega'"""
            + (" AND m.competition_season_id=%s" if edition is not None else ""),
            (edition,) if edition is not None else (),
        ):
            self.ids.add(mid)
            self.previous[mid] = _original_dates().get((key, day))
            self.by_pair.setdefault((ed, frozenset((home, away))), []).append((mid, day, home, away, status, h, a))

    def permits(self, conn, provider, key, mid):
        """Check candidate ownership even when the import runs outside a native batch."""
        if self._holds is None:
            from .panna.native_identity import _identity_holds
            self._holds = _identity_holds(conn, "match")
        return (provider, key) not in self._holds.provider_keys and mid not in self._holds.blocked_entities

    def find(self, edition, day, home, away, status, h, a):
        """Return the sole exact match or IDs to hold out of fuzzy matching and insertion."""
        games = self.by_pair.get((edition, frozenset((home, away))))
        if not games:
            return None, []
        if isinstance(day, datetime):
            day = day.date()
        elif isinstance(day, str):
            try:
                day = date.fromisoformat(day[:10])
            except ValueError:
                day = None
        exact = [g for g in games if g[1] == day and day is not None]
        if exact:
            if len(exact) == 1 and exact[0][2:] == (home, away, status, h, a):
                return exact[0][0], []
            return None, [g[0] for g in exact]
        # Cover the calendar matchers' two-day drift and their longer same-score
        # window. With reversed sides a week later the return leg is a separate game.
        close = []
        for mid, played, ht, at, _, hs, ag in games:
            if (not day or not played or abs((day - played).days) <= 2 or
                    (day == self.previous.get(mid) and (home, away) == (ht, at)) or
                    (abs((day - played).days) <= 14 and (home, away, h, a) == (ht, at, hs, ag))):
                close.append(mid)
        return None, close
