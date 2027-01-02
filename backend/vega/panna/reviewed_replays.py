"""Protect published evidence when Opta replays a reviewed result."""

from collections import Counter, defaultdict
from typing import NamedTuple

from . import reviewed_own_goals, reviewed_results
from .catalog import safe_str
from ..league_meetings import published_goal_keys


class Sheet(NamedTuple):
    events: Counter
    result: bool
    signed_goals: bool


class Replays:
    """Keep the original player keys until the current match and its actors are checked."""

    def __init__(self):
        self.book = reviewed_results.reviewed_keys()
        self.actors = defaultdict(set)

    def goal(self, key, cols, i, player):
        if key in self.book and player is not None:
            self.actors[key].add((safe_str(cols["player_id"][i]), player))

    def sheets(self, conn, keys, own_reviews, *, lock):
        """The signed own-goal check covers goals, not substitutions or cards."""
        picked = {mid: (sid, key) for sid, mid, key, *_ in keys}
        applied = reviewed_results.applied(conn, [m for m, (_, k) in picked.items() if k in self.book])
        signed = {m for m in picked if own_reviews.get(m)}
        documented = {m for m, (_, k) in picked.items() if k in reviewed_own_goals.reports()}
        # A newly attached Opta key cannot reproduce the printed name, added time
        # or running score of a league report. Apply this to regular and repair reads.
        sources = conn.execute(
            """SELECT id,archive_key IS NOT NULL,source IN ('vega','open_matchday') FROM core.matches
               WHERE id=ANY(%s) AND (archive_key IS NOT NULL OR source IN ('vega','open_matchday'))""",
            (sorted(picked),)).fetchall()
        archives = {mid for mid, archive, _ in sources if archive}
        reports = published_goal_keys(conn, [mid for mid, _, own in sources if own])
        mids = sorted(applied | signed | archives | documented)
        if not mids:
            return dict.fromkeys(reports)
        actors = {mid: self.actors.get(picked[mid][1], ()) for mid in mids}
        names = {("player", key) for items in actors.values() for key, _ in items}
        owners = reviewed_own_goals.confirmed_owners(conn, names)
        held = {mid for mid, items in actors.items() if any(owners.get(("player", k)) != p for k, p in items)}
        conversions = {m: picked[m][1] for m in signed if own_reviews[m].scored_penalties}
        if conversions:
            from . import reviewed_clocks
            held.update(reviewed_clocks.held_conversions(conn, conversions, lock=lock))
        # A reviewed score gives no authority over another provider's events.
        held.update(mid for mid, in conn.execute(
            """SELECT match_id FROM ops.family_provenance WHERE match_id=ANY(%s)
               AND family IN ('summary','events') AND provider<>'opta'
               UNION ALL SELECT match_id FROM core.archive_match_attestations WHERE match_id=ANY(%s)""", (mids, mids)))
        sheets = {mid: None if mid in held else Sheet(Counter(), mid in applied, mid in signed) for mid in mids}
        by_season = defaultdict(list)
        for mid in mids:
            if mid not in held:
                by_season[picked[mid][0]].append(mid)
        for sid, ids in by_season.items():
            for mid, enriched, *event in conn.execute(
                """SELECT match_id, num_nonnulls(source_minute,minute_added,score_home,score_away,
                            player_name,score_disagreement)>0,
                          team_id,event_type::text,minute,period::text,player_id,related_player_id,
                          coalesce(is_own_goal,false),coalesce(is_penalty,false)
                   FROM core.match_events WHERE season_id=%s AND match_id=ANY(%s)
                   ORDER BY match_id,seq""" + (" FOR NO KEY UPDATE" if lock else ""), (sid, ids)):
                if enriched and (mid in archives or mid in documented):
                    # The consolidated file cannot reproduce printed details.
                    sheets[mid] = None
                elif mid in documented and mid not in signed and event[1] == "goal" and any(event[-2:]):
                    # A provisional score may not yet qualify for the complete
                    # report. Never erase a credit already on the match.
                    sheets[mid] = None
                elif sheets[mid] is not None and (mid not in signed or event[1] != "goal" or event[-1]):
                    sheets[mid].events[tuple(event)] += 1
        for mid in (archives | documented) - applied - signed:
            if sheets[mid] is not None:
                del sheets[mid]
        return sheets | dict.fromkeys(reports)


def within_scores(goals, facts):
    """A missing goal can still arrive. A known period cannot gain more than its score."""
    counts = Counter()
    regular = Counter()
    for team, phase, minute in goals:
        if team not in (facts.home, facts.away):
            return False
        counts[team, phase] += 1
        # A shot near half-time may belong to either half. It still
        # counts towards the 90-minute score, without choosing a half.
        if phase is None and minute is not None and minute < 90:
            regular[team] += 1
    for i, team in enumerate((facts.home, facts.away)):
        half, normal, final, kicks = (pair[i] for pair in (facts.at_break, facts.at_90, facts.final, facts.penalties))
        first, second, extra, pens = (counts[team, p] for p in ("first_half", "second_half", "extra_time", "penalties"))
        if (pens > (kicks or 0) or first + second + extra + counts[team, None] > final
                or half is not None and first > half
                or normal is not None and (first + second + regular[team] > normal or extra > final - normal)
                or half is not None and normal is not None and second > normal - half):
            return False
    return True


def permits(sheets, mid, events, facts):
    """Accept an addition or an unambiguous missing detail. A replay has no
    licence to change the credited side, scorer or known period of a stored event.
    """
    if mid not in sheets:
        return True
    sheet = sheets[mid]
    if sheet is None or len(events) > 32767:
        return False
    if sheet.result and not within_scores(((e[2], e[5], e[4]) for e in events if e[3] == "goal"), facts):
        return False
    stored = sheet.events
    incoming = Counter(e[2:10] for e in events if not sheet.signed_goals or e[3] != "goal" or e[9])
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


def preserve_shots(conn, checked, rows, touched, facts):
    """A complete schema does not imply a complete list. Check each published
    attempt under the match lock before replacing its list and provenance.
    """
    if not checked:
        return rows
    ids = sorted(checked)
    held = {mid for mid, in conn.execute(
        """SELECT match_id FROM ops.family_provenance WHERE match_id=ANY(%s)
           AND family IN ('summary','shots') AND provider<>'opta'
           UNION ALL SELECT match_id FROM core.archive_match_attestations WHERE match_id=ANY(%s)""", (ids, ids))}
    proposed = {}
    goals = defaultdict(list)
    for row in rows:
        mid, team, key, period = row[1], row[3], row[4], row[5]
        if mid not in checked:
            continue
        game = facts[mid]
        if not key or (mid, key) in proposed or team not in (game.home, game.away):
            held.add(mid)
            continue
        proposed[mid, key] = row
        if row[15] != "goal":
            continue
        if row[19]:
            team = game.away if team == game.home else game.home
        goals[mid].append((team, period, row[6]))
    held.update(mid for mid, scorers in goals.items() if not within_scores(scorers, facts[mid]))
    seasons = defaultdict(list)
    for mid, sid in touched:
        if mid in checked and mid not in held:
            seasons[sid].append(mid)
    for sid, mids in seasons.items():
        for mid, key, name, actor, *old in conn.execute(
            """SELECT match_id,provider_shot_key,reported_player_name,reported_player_key,
                      team_id,period::text,minute,player_id,outcome::text,is_own_goal,second
               FROM core.shots WHERE season_id=%s AND match_id=ANY(%s)
               ORDER BY match_id,shot_no FOR NO KEY UPDATE""", (sid, sorted(mids))):
            row = proposed.pop((mid, key), None)
            if row is None:
                held.add(mid)
                continue
            new = (row[3], row[5], row[6], row[7], row[15], row[19], row[20])
            if any(value is not None and value != given for value, given in zip(old, new)):
                held.add(mid)
            if row[7] is None and ((name and not row[21]) or (actor and actor != row[23])):
                held.add(mid)
    if not held:
        return rows
    touched.difference_update([(m, s) for m, s in touched if m in held])
    return [r for r in rows if r[1] not in held]
