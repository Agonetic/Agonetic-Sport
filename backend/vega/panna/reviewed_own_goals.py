"""Credit one documented own goal in a complete Opta list without resolving anyone by name.

The consolidated file has no action identifier for these goals. Read the original
keys and seconds before translation. The stored events lack seconds, so require a
unique projection of the entire list onto (scorer's club, player, minute) too.
"""

from collections import Counter
from datetime import date
from functools import cache
import json
from pathlib import Path
from typing import NamedTuple

from .catalog import safe_smallint, safe_str


@cache
def reports():
    path = Path(__file__).parents[1] / "sources/data/reviewed_own_goals.json"
    out = {}
    for r in json.loads(path.read_text()):
        key, goals = r["match"], r["goals"]
        date.fromisoformat(r["date"])
        if (not key or key in out or len(r["clubs"]) != 2 or len(set(r["clubs"])) != 2 or not r["sources"]
                or not all(url.startswith("https://") for url in r["sources"])
                or len({tuple(g[:3]) for g in goals}) != len(goals)
                or sum(g[:4] == r["own"] for g in goals) != 1):
            raise ValueError("Ambiguous own goal report")
        totals = Counter()
        for phase, score in (("first_half", "half"), ("second_half", "regular"), ("extra_time", "final")):
            for team, player, minute, second, period in goals:
                if team not in ("home", "away") or not player or minute < 0 or not 0 <= second < 60:
                    raise ValueError("Incomplete goal signature")
                if phase == period:
                    own = [team, player, minute, second] == r["own"]
                    totals[(team == "away") != own] += 1
            if [totals[False], totals[True]] != r[score]:
                raise ValueError("Inconsistent own goal report")
        if sum(r["final"]) != len(goals):
            raise ValueError("Unknown goal period")
        penalties = r.get("scored_penalties", [])
        if (len({tuple(g) for g in penalties}) != len(penalties)
                or any(p == r["own"] or not any(g[:4] == p for g in goals) for p in penalties)):
            raise ValueError("A converted penalty must identify one ordinary goal")
        out[key] = r
    return out


def observe(raw, key, columns, i):
    """For the reviewed matches only. A retired alias may map to the very same local player."""
    if key not in reports():
        return
    r = reports()[key]
    team = safe_str(columns["team_id"][i])
    side = "home" if team == r["clubs"][0] else "away" if team == r["clubs"][1] else None
    if (columns["event_type"][i] != "goal"
            or any(field in columns and columns[field][i] != r[field] for field in ("competition", "season"))):
        side = None
    raw[key].append((side, safe_str(columns["player_id"][i]),
                     safe_smallint(columns["minute"][i], strict_exact=True),
                     safe_smallint(columns["second"][i], strict_exact=True)))


class Review(NamedTuple):
    periods: dict
    own: tuple
    other_events: Counter
    scored_penalties: frozenset = frozenset()

    def place(self, rows, evidence):
        """Check all the goals, without relying on sequence or on who scored last."""
        if self.other_events and not self.other_events <= Counter(
            (row.kind, row.team, row.minute) for row in rows if row.kind != "goal"
        ):
            return None
        seen, placed = set(), list(rows)
        for i, row in enumerate(rows):
            if row.kind != "goal":
                continue
            key = row.team, row.player, row.minute
            period = self.periods.get(key)
            if (not period or key in seen or row.period not in (None, period)
                    or (row.own and key != self.own) or (key == self.own and row.penalty)):
                return None
            seen.add(key)
            placed[i] = row._replace(period=period, own=key == self.own)
        if (len(seen) != len(self.periods) or self.own in evidence.goal_shots
                or any(shot != self.own for shot in evidence.shots)
                or evidence.figures and evidence.figures != {self.own[1]: 1}):
            return None
        return placed


def confirmed_owners(conn, keys, *, provider="opta"):
    """The actual current owner must be unmerged, undisputed and consistent with prior decisions."""
    if not keys:
        return {}
    return {(kind, key): ident for kind, key, ident in conn.execute(
        """SELECT k.entity_type::text,k.provider_key,k.entity_id
           FROM unnest(%s::core.entity_type[],%s::text[]) AS pick(entity_type,provider_key)
           JOIN ops.identity_live_keys k USING(entity_type,provider_key)
           WHERE k.provider=%s AND k.is_current AND NOT k.withheld AND NOT k.redirected
             AND NOT EXISTS (SELECT 1 FROM ops.identity_baseline_keys b
               WHERE (b.entity_type,b.provider,b.provider_key)=(k.entity_type,k.provider,k.provider_key)
               AND (b.withheld OR b.redirected OR NOT b.is_current OR b.entity_id<>k.entity_id))
             AND NOT EXISTS (SELECT 1 FROM ops.native_identity_conflicts c
               WHERE (c.entity_type,c.provider,c.provider_key)=(k.entity_type,k.provider,k.provider_key))
             AND NOT EXISTS (SELECT 1 FROM ops.native_identity_additions a
               WHERE (a.entity_type,a.provider,a.provider_key)=(k.entity_type,k.provider,k.provider_key)
               AND (a.retired_at IS NOT NULL OR a.entity_id IS DISTINCT FROM k.entity_id))
             AND NOT EXISTS (SELECT 1 FROM ops.identity_corrected_keys c
               WHERE (c.entity_type,c.provider,c.provider_key)=(k.entity_type,k.provider,k.provider_key)
               AND (c.entity_id,c.is_current) IS DISTINCT FROM (k.entity_id,k.is_current))
             AND NOT EXISTS (SELECT 1 FROM ops.native_identity_candidates c
               WHERE k.provider='opta' AND (c.entity_type,c.provider_key)=(k.entity_type,k.provider_key)
               AND c.reason='contradictory_lineup')""", (*map(list, zip(*sorted(keys))), provider))}


def load(conn, mids, facts, *, incoming=None):
    """Map reviewed fixtures to their signatures. A held report must not fall through to a guess by score."""
    if not mids:
        return {}
    book = reports()
    candidates = conn.execute(
        """SELECT p.provider_key,m.id,m.season_id,m.match_date,cs.competition_id,m.home_team_id,m.away_team_id,
                  m.home_score_ht,m.away_score_ht,m.home_score,m.away_score,m.home_score_90,m.away_score_90,
                  m.home_score_et,m.away_score_et,m.home_penalty_score,m.away_penalty_score,cs.cup_key,
                  (m.source='opta' AND m.status='finished' AND m.archive_key IS NULL
                   AND cs.archive_key IS NULL AND m.computed_shootout IS NULL
                   AND NOT EXISTS (SELECT 1 FROM core.provider_ids a WHERE a.entity_type='match'
                                   AND a.provider='pitchapi' AND a.entity_id=m.id)
                   AND NOT EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id
                                   AND f.family IN ('events','summary') AND f.provider<>'opta')
                   AND NOT EXISTS (SELECT 1 FROM core.team_side_corrections a WHERE a.match_id=m.id)
                   AND NOT EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id=m.id)
                   AND NOT EXISTS (SELECT 1 FROM core.match_score_selections a WHERE a.match_id=m.id))
           FROM core.provider_ids p JOIN core.matches m ON m.id=p.entity_id
           JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
           WHERE p.entity_type='match' AND p.provider='opta' AND p.is_current
             AND p.provider_key=ANY(%s) AND p.entity_id=ANY(%s)""", (list(book), sorted(mids))).fetchall()
    if not candidates:
        return {}
    keys = set()
    for key, *_ in candidates:
        r = book[key]
        keys.update([("match", key), ("competition", r["competition"])])
        keys.update(("team", club) for club in r["clubs"])
        keys.update(("player", goal[1]) for goal in r["goals"])
    owners = confirmed_owners(conn, keys)
    out = {}
    for key, mid, sid, day, cid, home, away, *rest in candidates:
        r, f = book[key], facts[mid]
        # An initial load with just the regular-time score still needs its ordinary events.
        if f.final != tuple(r["final"]):
            continue
        out[mid] = None
        if incoming is not None and Counter(incoming.get(key, ())) != Counter(tuple(g[:4]) for g in r["goals"]):
            continue
        scores, cup, allowed = rest[:-2], rest[-2], rest[-1]
        before = [*r["regular"], *([None] * 6)]
        after = [*r["final"], *r["regular"], *r["final"], *(r["penalties"] or [None, None])]
        if (not allowed or cup != r.get("cup") or day != date.fromisoformat(r["date"]) or sid != int(r["season"][:4])
                or scores[:2] != r["half"] or scores[2:] not in (before, after)
                or f.at_break != tuple(r["half"]) or f.at_90 != tuple(r["regular"])
                or not f.extra or f.shoot_out != bool(r["penalties"]) or (f.home, f.away) != (home, away)
                or owners.get(("match", key)) != mid or owners.get(("competition", r["competition"])) != cid
                or [owners.get(("team", club)) for club in r["clubs"]] != [home, away]
                or any(("player", g[1]) not in owners for g in r["goals"])):
            continue
        def local(goal):
            return (home if goal[0] == "home" else away, owners["player", goal[1]], goal[2])

        own = local(r["own"])
        beneficiary = away if own[0] == home else home
        penalties = frozenset(local(g) for g in r.get("scored_penalties", ()))
        # A credited goal names the beneficiary. A file with no such flag
        # cannot overturn another decision, even for the very same scorer.
        if any((penalty and (team, player, minute) not in penalties)
               or (credited and (team, player, minute) != (beneficiary, own[1], own[2]))
               for team, player, minute, credited, penalty in conn.execute(
                   """SELECT team_id,player_id,minute,is_own_goal,is_penalty FROM core.match_events
                      WHERE season_id=%s::smallint AND match_id=%s AND event_type='goal'
                        AND (is_own_goal OR is_penalty)""", (sid, mid))):
            continue
        # A reviewed list vouches for the goals only. Neither replacing reader
        # may drop the cards or substitutions that the previous file contained.
        others = Counter(conn.execute(
            """SELECT event_type::text,team_id,minute FROM core.match_events
               WHERE season_id=%s AND match_id=%s AND event_type<>'goal'""",
            (sid, mid),
        )) if incoming is not None else Counter()
        # A miss and a rebound are different shots. Never turn the latter into a
        # penalty, even if a report and a scoring shot use the same minute.
        periods = {local(g): g[4] for g in r["goals"]}
        if penalties:
            kicks = {(team, minute) for team, _, minute in penalties}
            shots = conn.execute(
                """SELECT team_id,player_id,minute,situation::text,is_own_goal,period::text FROM core.shots
                   WHERE season_id=%s::smallint AND match_id=%s AND outcome='goal'
                     AND period IS DISTINCT FROM 'penalties'""", (sid, mid))
            if any((team, minute) in kicks and (
                    (team, player, minute) not in penalties or situation != "penalty" or is_own
                    or phase not in (None, periods[team, player, minute]))
                   for team, player, minute, situation, is_own, phase in shots):
                continue
        out[mid] = Review(periods, own, others, penalties)
    return out
