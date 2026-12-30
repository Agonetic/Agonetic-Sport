"""Protect the published event list when Opta replays a reviewed cup result."""

from collections import Counter, defaultdict

from . import reviewed_own_goals, reviewed_results
from .catalog import safe_str


class Replays:
    """Keep the original player keys until the current match and its actors are checked."""

    def __init__(self):
        self.book = reviewed_results.reports()
        self.actors = defaultdict(set)

    def goal(self, key, cols, i, player):
        if key in self.book and player is not None:
            self.actors[key].add((safe_str(cols["player_id"][i]), player))

    def sheets(self, conn, keys, own_reviews, *, lock):
        """Read only the exact, still reviewed fixtures. The signed own-goal lists
        already have a stricter replay check including raw seconds and player keys.
        """
        picked = {mid: (sid, key) for sid, mid, key, *_ in keys if key in self.book and mid not in own_reviews}
        if not picked:
            return {}
        mids = sorted(reviewed_results.applied(conn, picked))
        if not mids:
            return {}
        actors = {mid: self.actors.get(picked[mid][1], ()) for mid in mids}
        names = {("player", key) for items in actors.values() for key, _ in items}
        owners = reviewed_own_goals._owners(conn, names) if names else {}
        held = {mid for mid, items in actors.items() if any(owners.get(("player", k)) != p for k, p in items)}
        # A reviewed score gives no authority over another provider's events.
        held.update(mid for mid, in conn.execute(
            """SELECT match_id FROM ops.family_provenance WHERE match_id=ANY(%s)
               AND family IN ('summary','events') AND provider<>'opta'
               UNION ALL SELECT match_id FROM core.archive_match_attestations WHERE match_id=ANY(%s)""", (mids, mids)))
        sheets = {mid: None if mid in held else Counter() for mid in mids}
        by_season = defaultdict(list)
        for mid in mids:
            if mid not in held:
                by_season[picked[mid][0]].append(mid)
        for sid, ids in by_season.items():
            for mid, *event in conn.execute(
                """SELECT match_id,team_id,event_type::text,minute,period::text,player_id,related_player_id,
                          coalesce(is_own_goal,false),coalesce(is_penalty,false)
                   FROM core.match_events WHERE season_id=%s AND match_id=ANY(%s)
                   ORDER BY match_id,seq""" + (" FOR NO KEY UPDATE" if lock else ""), (sid, ids)):
                sheets[mid][tuple(event)] += 1
        return sheets


def permits(sheets, mid, events, facts):
    """Accept an addition or an unambiguous missing detail. A replay has no
    licence to change the credited side, scorer or known period of a stored event.
    """
    if mid not in sheets:
        return True
    stored = sheets[mid]
    if stored is None or len(events) > 32767:
        return False
    goals = Counter(e[2] for e in events if e[3] == "goal" and e[5] != "penalties")
    if not goals <= Counter(dict(zip((facts.home, facts.away), facts.final))):
        return False
    incoming = Counter(e[2:10] for e in events)
    # Sequence numbers are reassigned by the file. Match exact occurrences first
    # so a named actor cannot also fill an anonymous goal at the same minute.
    additions = incoming - stored
    for old, count in (stored - incoming).items():
        possible = [new for new in additions if additions[new] >= count
                    and all(a is None or a == b for a, b in zip(old, new))]
        if len(possible) != 1:
            return False
        additions[possible[0]] -= count
    return True
