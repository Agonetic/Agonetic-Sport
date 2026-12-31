"""Calendar sources may confirm a reviewed match. Nearby fixtures require a check."""

from datetime import date, datetime
from functools import cache
import json
from pathlib import Path


def published_goal_keys(conn, mids):
    """A reviewed score alone does not make the first event feed authoritative."""
    if not mids:
        return {}
    return dict(conn.execute("""
        SELECT p.entity_id,p.provider_key FROM core.provider_ids p
        WHERE p.entity_type='match' AND p.provider='vega' AND p.is_current
          AND p.entity_id=ANY(%s) AND p.provider_key LIKE 'league-sheet:%%'
          AND (EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=p.entity_id
                       AND f.family='events' AND f.provider='vega')
            OR EXISTS (SELECT 1 FROM ops.match_observations o WHERE o.match_id=p.entity_id
                       AND o.provider='vega' AND o.family='events' AND o.provider_key=p.provider_key
                       AND o.good_at IS NOT NULL))
        UNION ALL
        SELECT m.id,CASE WHEN f.match_id IS NULL OR core.reviewed_league_goals(m.season_id,m.id)
                         THEN o.provider_key END
        FROM core.matches m
        LEFT JOIN ops.family_provenance f ON f.match_id=m.id AND f.family='events' AND f.provider='vega'
        LEFT JOIN ops.match_observations o ON o.match_id=m.id AND o.provider='vega' AND o.family='events'
            AND o.good_at IS NOT NULL AND o.provider_key LIKE 'matchday-sheet:%%'
        WHERE m.id=ANY(%s) AND m.source='open_matchday' AND (f.match_id IS NOT NULL OR o.match_id IS NOT NULL)
        """, (sorted(mids), sorted(mids))).fetchall())


def permits_event_refresh(conn, sid, mid, batch):
    """Check under the incoming key locks, before a spelling update can rename a scorer."""
    keys = published_goal_keys(conn, [mid])
    if mid not in keys:
        return True
    key = keys[mid]
    if not key:
        return False  # A suspended report is still protected from partial replays.
    from .panna.native_identity import _identity_holds

    stored = conn.execute("""
        SELECT t.provider_key,e.minute,coalesce(e.minute_added,0),e.period::text,
               e.score_home,e.score_away,coalesce(e.is_own_goal,false),coalesce(e.is_penalty,false),
               e.player_id,coalesce(e.player_name,p.name)
        FROM core.match_events e
        LEFT JOIN core.players p ON p.id=e.player_id
        LEFT JOIN core.provider_ids t ON t.entity_type='team' AND t.entity_id=e.team_id
             AND t.provider='pitchapi' AND t.is_current
        WHERE e.season_id=%s AND e.match_id=%s AND e.event_type='goal' ORDER BY e.seq
        """, (sid, mid)).fetchall()
    goals = [r for r in batch.rows.get("core.match_events", ()) if r["event_type"] == "goal"]
    if not stored or batch.coverage != "ok" or len(goals) != len(stored):
        return False
    players = {r["player_id"] for r in goals}
    if None in players:
        return False
    owners = {k: (pid, name, current) for k, pid, name, current in conn.execute("""
        SELECT p.provider_key,p.entity_id,x.name,p.is_current AND x.merged_into IS NULL
        FROM core.provider_ids p JOIN core.players x ON x.id=p.entity_id
        WHERE p.entity_type='player' AND p.provider='pitchapi' AND p.provider_key=ANY(%s)
        """, (sorted(players),))}
    holds = _identity_holds(conn, "player")
    for r, old in zip(goals, stored):
        facts = (r["team_id"], r.get("minute"), r.get("minute_added") or 0, r.get("period"),
                 r.get("score_home"), r.get("score_away"), bool(r.get("is_own_goal")), bool(r.get("is_penalty")))
        if not facts[0] or facts != old[:8] or not old[9]:
            return False
        actor = r["player_id"]
        pid, name, current = owners.get(actor, (None, None, True))
        # A secondary spelling cannot fill an Opta-owned blank. An existing
        # profile must already identify its player before the printed name goes.
        if (not current or (pid is not None and not name)
                or ("pitchapi", actor) in holds.provider_keys or pid in holds.blocked_entities
                or old[8] is not None and pid != old[8]):
            return False
        # A provider must identify the scorer independently. A printed name can
        # veto a conflicting key, but is never used to look up or link a player.
        names = {ref.fields["name"] for ref in batch.references if ref.entity_type == "player"
                 and ref.provider_key == actor and ref.fields.get("name") is not None}
        if name is not None:
            names.add(name)
        if {v.strip().casefold() for v in names} != {old[9].strip().casefold()}:
            return False
    # Keep the sheet's provenance across a full transfer. This is committed
    # together with the event list and never refreshed by an identical replay.
    conn.execute("""
        INSERT INTO ops.match_observations(match_id,provider,family,provider_key,checked_at,outcome,good_at)
        VALUES (%s,'vega','events',%s,now(),'ok',now())
        ON CONFLICT (match_id,provider,family) DO NOTHING""", (mid, key))
    return True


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


@cache
def _matchday_keys():
    reviews = json.loads((Path(__file__).parent / "sources/data/reviewed_league_results.json").read_text())
    return [s["match"] for r in reviews for s in r.get("matchday_goals", ()) if "scorers" in s]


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
               WHERE p.entity_type='match' AND p.is_current AND (
                 (p.provider='vega' AND p.provider_key LIKE 'league-sheet:%%' AND m.source='vega')
                 OR (p.provider='open_matchday' AND p.provider_key=ANY(%s) AND m.source='open_matchday'
                     AND (EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id
                                  AND f.family='events' AND f.provider='vega')
                       OR EXISTS (SELECT 1 FROM ops.match_observations o WHERE o.match_id=m.id
                                  AND o.family='events' AND o.provider='vega' AND o.good_at IS NOT NULL
                                  AND o.provider_key LIKE 'matchday-sheet:%%'))))"""
            + (" AND m.competition_season_id=%s" if edition is not None else ""),
            (_matchday_keys(), edition) if edition is not None else (_matchday_keys(),),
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
