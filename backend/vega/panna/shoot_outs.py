"""The score of a shoot-out, from the kicks the base holds (FAILURE_MODES.md section 25)."""

from collections import Counter
from typing import NamedTuple

AFTER_EXTRA_TIME, AT_ONCE = 115, 106  # the first kick: from this minute, extra time was played; before that one, it was not


def shoot_out_score(kicks) -> tuple[int, int] | None:
    """The score of `kicks`, (home side?, scored?) in order, when they prove that none is missing (PN-190)."""
    taken, scored, over = [0, 0], [0, 0], False
    for i, (home, goal) in enumerate(kicks):
        if goal is None:
            return None  # counting an unknown outcome as a miss could decide the shoot-out
        if over or (i % 2 and home == kicks[i - 1][0]):
            return None  # a kick after the end, or two of one side in a round
        side = 0 if home else 1
        taken[side] += 1
        scored[side] += bool(goal)
        left = [max(5 - n, 0) for n in taken]
        over = (scored[0] > scored[1] + left[1] or scored[1] > scored[0] + left[0]) and (min(taken) < 5 or taken[0] == taken[1])
    return (scored[0], scored[1]) if over else None


class Kick(NamedTuple):
    team: int | None
    player: int | None
    minute: int | None
    goal: bool | None


# A key reused anywhere in the match cannot prove a kick. Keep that row in the
# sequence with an unknown outcome. Removing it could make the rest look complete.
# A source without shot identifiers can still give a complete ordered shoot-out.
KICKS_SQL = """SELECT s.match_id, s.period = 'penalties', s.team_id, s.player_id, s.minute,
                      CASE WHEN duplicate.found IS NULL THEN s.outcome = 'goal' END
               FROM core.shots s
               LEFT JOIN LATERAL (
                 SELECT true AS found FROM core.shots other
                 WHERE other.season_id = %(sid)s AND other.match_id = s.match_id
                   AND s.provider_shot_key IS NOT NULL AND other.provider_shot_key = s.provider_shot_key
                   AND other.shot_no <> s.shot_no LIMIT 1
               ) duplicate ON true
               WHERE s.season_id = %(sid)s AND s.match_id = ANY(%(mids)s)
                 AND (s.period = 'penalties' OR (%(fallback)s AND s.minute >= 90 AND s.situation = 'penalty'))
               ORDER BY s.match_id, s.shot_no"""


def kicks_by_match(conn, sid, mids, *, fallback=False) -> dict[int, list[Kick]]:
    named, late = {}, {}
    for mid, explicit, *row in conn.execute(KICKS_SQL, {"sid": sid, "mids": mids, "fallback": fallback}):
        (named if explicit else late).setdefault(mid, []).append(Kick(*row))
    if late:
        from .halves import Row, _kicks

        # A run of late penalties helps only where Opta named no kicks (PN-135).
        for mid, attempts in late.items():
            if mid not in named:
                indices = _kicks([Row("shot", k.minute, penalty=True) for k in attempts])
                named[mid] = [attempts[i] for i in sorted(indices)]
    return named


def score_from_kicks(taken: list[Kick], home, away) -> tuple[int, int] | None:
    if None in (home, away) or home == away or any(k.team not in (home, away) for k in taken):
        return None
    return shoot_out_score([(k.team == home, k.goal) for k in taken])


def _legal_order(rows, order, home):
    """The attempts must be ordered down to a second, even across a long interruption."""
    for a, b in zip(order, order[1:]):
        if rows[a].team == rows[b].team or (rows[a].minute, rows[a].second) >= (rows[b].minute, rows[b].second):
            return None
    return shoot_out_score([(rows[i].team == home, rows[i].goal) for i in order])


def attested_kicks(rows, order, keys, raw, facts, takers, clubs, *, stored=False):
    """Verify membership, not timing, when the two feeds repeat a crossed clock.

    Every attempt must already be an explicit period-five action. Use the
    numeric event sequence only to cross-check the published decision. It
    cannot supply a missing action, a score, a new shot order or a clock.
    """
    if (not raw or not facts.shoot_out or None in facts.penalties or len(order) < 6
            or len(order) != len(raw.kick_keys) or set(raw.kick_keys) != {keys[i] for i in order}):
        return False
    for i in order:
        key, row = keys[i], rows[i]
        if (not key or not key.isascii() or not key.isdecimal() or key[0] == "0"
                or row.minute < (120 if facts.extra else 90) or row.second is None
                or clubs and key in raw.kick_clubs and clubs[i] != raw.kick_clubs[key]):
            return False
        taker = takers.get(key) if takers else None
        if raw.matching_kick_clock(key, row, taker, stored=stored) != row.second:
            return False
    sequence = sorted(order, key=lambda i: (len(keys[i]), keys[i]))
    if any(rows[i].team == rows[j].team for i, j in zip(sequence, sequence[1:])):
        return False
    return shoot_out_score([(rows[i].team == facts.home, rows[i].goal) for i in sequence]) == facts.penalties


def rebound_periods(rows, goals, keys, raw, previous=None):
    """A penalty followed by the same player's in-play goal is a save in play.

    Check the provider's original order. After sorting on a stored replay,
    also require a prior in-play label. The clock can restart inside a minute.
    """
    found = {}
    if not goals or keys is None:
        return found
    for i, row in enumerate(rows[:-1]):
        if (not row.penalty or row.outcome != "saved" or row.minute is None or row.minute < 90
                or row.second is None or row.player is None or row.team is None):
            continue
        goal = rows[i+1]
        period = goals.get((row.player, row.minute))
        if (period in ("second_half", "extra_time") and goal.goal and not goal.penalty and not goal.own
                and goal.player == row.player and goal.team == row.team and goal.minute == row.minute
                and goal.second is not None and row.second < goal.second
                and (previous is None or previous[i] == period)
                and (raw is None or keys[i] not in raw.shots)
                and None not in keys and len(set(keys)) == len(rows)):
            found[i] = period
    return found


def confirmed_periods(rows, facts, goals, keys, raw, *, previous=None, clocks=None, played_clocks=None,
                      takers=None, clubs=None, verified_score=False):
    """Split late penalties only when both the played score and the whole decision agree.

    The provider's clock restarts at 90 or 120. An equaliser and a kick can even
    share a second. Remove only an independently identified in-play penalty
    before ordering the kicks. A stored period by itself is not a raw action.
    """
    teams = facts.home, facts.away
    if (None in facts.final or None in teams or facts.home == facts.away or keys is None
            or facts.shoot_out and None in facts.penalties):
        return None
    late = [i for i, r in enumerate(rows) if r.penalty and r.minute is not None and r.minute >= 90]
    if len(late) < 6 or None in keys or len(set(keys)) != len(rows):
        return None
    if raw is not None and (len(raw.kick_keys) != len(set(raw.kick_keys))
                            or not set(raw.kick_keys).issubset(keys[i] for i in late)):
        return None
    if any((r.goal and r.team not in teams) or (r.period == "penalties" and i not in late)
           or (r.penalty and r.minute is None) for i, r in enumerate(rows)):
        return None
    actors = Counter((r.player, r.minute) for r in rows if r.goal)
    rebounds = rebound_periods(rows, goals, keys, raw, previous)
    periods, order, certain = dict(rebounds), [], set()
    for i in late:
        if i in periods:
            continue
        row, key = rows[i], keys[i]
        if (row.own or row.team not in teams or row.outcome not in ("goal", "miss", "saved", "post")
                or row.second is None or not 0 <= row.second < 60):
            return None
        explicit = None
        if raw is not None and key in raw.shots:
            explicit = ("penalties" if clocks and key in clocks else
                        played_clocks[key] if played_clocks and key in played_clocks else raw.shot(key, row))
            if explicit not in ("second_half", "extra_time", "penalties"):
                return None  # conflicting ID, clock, taker or outcome
        actor = row.player, row.minute
        event = goals.get(actor) if row.goal and row.player is not None and actors[actor] == 1 else None
        if explicit == "penalties":
            certain.add(i)
            order.append(i)
        elif explicit:
            periods[i] = explicit
        elif event in ("second_half", "extra_time"):
            periods[i] = event
        elif facts.extra and row.minute < 120:
            # A kick after 120 minutes cannot be one taken at 118. The
            # ambiguous interval still needs its own separate evidence.
            periods[i] = "extra_time" if row.minute > 102 else row.period if row.period != "penalties" else None
        else:
            order.append(i)
    order.sort(key=lambda i: (rows[i].minute, rows[i].second))
    score = _legal_order(rows, order, facts.home)
    if previous is not None and rebounds and facts.shoot_out and score != facts.penalties:
        # A mislabelled shoot-out save can sort just before the same
        # player's earlier goal. Check whether it is needed to finish.
        longer = sorted([*order, *rebounds], key=lambda i: (rows[i].minute, rows[i].second))
        if _legal_order(rows, longer, facts.home) == facts.penalties:
            order, score = longer, facts.penalties
    if len(order) < 6:
        return None
    if score is None and previous is not None and facts.shoot_out:
        # A chronological replay can lack yesterday's labels. A save
        # followed by a rebound is not enough on its own: a kick at a
        # reset clock could also precede the goal. Require the complete
        # decision to be impossible with it, and exact without it.
        saves = rebound_periods(rows, goals, keys, raw)
        remaining = [i for i in order if i not in saves]
        if len(remaining) < len(order) and _legal_order(rows, remaining, facts.home) == facts.penalties:
            periods.update(saves)
            order, score = remaining, facts.penalties
    # After the clock reset, a miss from play can appear later than the
    # deciding kick. Check the original file order, or on a sorted replay
    # require the earlier in-play period or the published decision.
    if score is None and len(order) > 6:
        last = order[-1]
        played = "extra_time" if facts.extra or rows[order[0]].minute >= 120 else "second_half"
        shorter = _legal_order(rows, order[:-1], facts.home)
        if (last not in certain and not rows[last].goal
                and (previous is None and order[:-1] == list(range(len(rows) - len(order) + 1, len(rows)))
                     or previous is not None and (previous[last] == played or facts.shoot_out))
                and shorter is not None and (not facts.shoot_out or shorter == facts.penalties)):
            periods[order.pop()] = played
            score = shorter
    if (score is None and verified_score and certain == set(order)
            and attested_kicks(rows, order, keys, raw, facts, takers, clubs, stored=previous is not None)):
        score = facts.penalties
    if score is None or facts.shoot_out and score != facts.penalties:
        return None
    if (order[0] not in certain and not rows[order[0]].goal
            and _legal_order(rows, order[1:], facts.home) == score):
        # Both possible starts prove every subsequent kick. Never move an
        # existing first attempt based on the other attempts alone.
        first = order[0]
        known = previous[first] if previous is not None else rows[first].period
        # A previous miss may have happened in extra time even before
        # that score is published. Let the clock rule settle it in play.
        if 102 < rows[first].minute < AFTER_EXTRA_TIME and rows[order[1]].minute >= 120:
            periods[order.pop(0)] = "extra_time"
        elif known is not None or rows[first].minute < 120 <= rows[order[1]].minute:
            periods[order.pop(0)] = known
    if (clocks or played_clocks) and {keys[i] for i in order} != set(raw.kick_keys):
        return None
    periods.update(dict.fromkeys(order, "penalties"))
    played = [r for i, r in enumerate(rows) if r.goal and periods.get(i) != "penalties"]
    if tuple(sum((r.team == team) != bool(r.own) for r in played) for team in teams) != facts.final:
        return None
    return periods


def conversion_owners(conn, mids, *, lock=False):
    """Only Opta's own recorded game goals can corroborate an anonymous series."""
    if not mids:
        return set()
    return {mid for mid, in conn.execute(
        """SELECT m.id FROM core.matches m JOIN ops.family_provenance f ON f.match_id=m.id
           WHERE m.id=ANY(%s) AND m.source='opta' AND m.status='finished' AND m.computed_shootout IS NULL
             AND m.home_score_90<=m.home_score AND m.away_score_90<=m.away_score
             AND m.home_score-m.home_score_90=m.away_score-m.away_score_90
             AND ((m.home_score_et,m.away_score_et)=(m.home_score,m.away_score)
                  OR (m.home_score_et IS NULL AND m.away_score_et IS NULL AND m.home_score=m.home_score_90))
             AND f.family='events' AND f.provider='opta' ORDER BY m.id""" + (" FOR SHARE OF f" if lock else ""),
        (sorted(mids),))}


def confirmed_conversions(rows, facts, events, keys, raw, *, by_clock=False, clocks=None, retained=None):
    """Some Opta files contain only successful kicks, even labelled OpenPlay.

    Never infer a decision from that list. Require a reported score, a period-five
    action for every conversion, and the complete played score in two other lists.
    No missing attempt or taker is reconstructed.
    """
    if (not events or not facts.shoot_out or raw is None or not raw.kick_keys or not keys
            or None in facts.penalties or None in facts.final or None in (facts.home, facts.away)
            or facts.home == facts.away or facts.penalties[0] == facts.penalties[1]
            or len(keys) != len(rows) or len(set(keys)) != len(rows) or not all(keys)):
        return None
    n = len(raw.kick_keys)
    identities = set(raw.kick_keys)
    if n != sum(facts.penalties) or n != len(identities) or not identities.issubset(keys):
        return None
    # Only the original file has the two clocks in separate blocks. A sorted
    # replay can interleave stoppage time and the first few conversions.
    # A refreshed file may permute an existing decision. Allow this only
    # when every raw conversion still matches its previously published shot.
    replay = identities == retained
    if not replay and not by_clock and identities != set(keys[-n:]):
        return None
    teams = facts.home, facts.away
    scored, played, attempts = Counter(), Counter(), Counter()
    phases = {}
    minute_only = True
    last, seen = None, set()
    for i, row in enumerate(rows):
        if row.team not in teams or row.own:
            return None
        if keys[i] not in identities:
            # A late miss could be an unmarked part of the decision.
            if row.period == "penalties" or not row.goal and (row.minute is None or row.minute >= 90):
                return None
            if row.goal:
                # This goal can have the same club and clock as an actual kick.
                if not replay and last is not None and raw.shot(keys[i], row) not in ("second_half", "extra_time"):
                    return None
                minute_only &= row.second in (None, 0)
                played[row.team] += 1
                attempts[row.team, row.player, row.minute] += 1
            continue
        action = raw.shots.get(keys[i])
        if not row.goal or row.outcome != "goal" or row.minute is None or row.minute < 90:
            return None
        if action:
            team, actor, minute, kind, period, _, _, second = action
            if (team, actor, minute, kind, period) != (row.team, row.player, row.minute, 16, 5):
                return None
        elif clocks and keys[i] in clocks:
            team, minute, second = row.team, row.minute, clocks[keys[i]]
        else:
            return None
        if (second is None or not 0 <= second < 60 or row.second not in (None, second)
                or (minute, second) in seen or not replay and last is not None and (minute, second) <= last):
            return None
        last = minute, second
        seen.add(last)
        scored[team] += 1
        phases[i] = "penalties"
    if tuple(scored[t] for t in teams) != facts.penalties or tuple(played[t] for t in teams) != facts.final:
        return None
    if any(own or club not in teams or minute is None for player, minute, phase, club, own in events):
        return None
    if attempts != Counter((club, player, minute) for player, minute, phase, club, own in events):
        # A minute-only sheet can report the minute being played. The same
        # offset must explain every named scorer on both teams, without gaps.
        if (not minute_only or len(played) != 2 or any(p is None for p, *_ in events)
                or attempts != Counter((t, p, m + 1) for p, m, _, t, _ in events)):
            return None
    return phases


def first_kick_minute(minutes) -> int | None:
    """Ordered attempts can omit a later clock. Never infer the start from a later kick alone."""
    if not minutes or minutes[0] is None:
        return None
    return min(m for m in minutes if m is not None)


def played_extra_time(first_kick: int | None) -> bool | None:
    """Whether the kicks came after extra time (PN-193)."""
    if first_kick is None or AT_ONCE <= first_kick < AFTER_EXTRA_TIME:
        return None
    return first_kick >= AFTER_EXTRA_TIME


# Revisit a decision when the times or goals needed for the score after 90 can still arrive.
_BARE = "num_nulls(m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et) = 4"
_TO_READ = f"""SELECT m.id, m.home_team_id, m.away_team_id, m.home_score, m.away_score,
     m.home_penalty_score, m.away_penalty_score, {_BARE}
   FROM core.matches m
   WHERE m.season_id = %(sid)s AND (%(mids)s::integer[] IS NULL OR m.id = ANY(%(mids)s)) AND m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
     AND ((m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL)
          OR (m.home_penalty_score IS NOT NULL AND m.away_penalty_score IS NOT NULL AND {_BARE}))
     AND (%(days)s::integer IS NULL OR m.match_date >= current_date - %(days)s::integer)
     AND (m.source IS DISTINCT FROM 'opta' OR EXISTS (
       SELECT 1 FROM core.provider_ids o WHERE o.entity_type = 'match' AND o.provider = 'pitchapi' AND o.entity_id = m.id))
     AND NOT EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id = m.id)
     AND EXISTS (SELECT 1 FROM core.shots s WHERE s.season_id = %(sid)s AND s.match_id = m.id AND s.period = 'penalties')
   ORDER BY m.id"""


def _after_90(final, home, away, played, goals):
    """(after 90 minutes, after extra time) of a match whose final score counts extra time, or Nones (PN-195)."""
    unknown = (None, None), (None, None)
    if played is None:
        return unknown
    if not played:
        return final, (None, None)
    sides = [[period for team, _minute, period in goals if team == side] for side in (home, away)]
    if len(goals) != sum(final) or tuple(map(len, sides)) != final or any(
            period is None and (minute is None or minute > 90) for _team, minute, period in goals):
        return unknown
    return tuple(sum(period != "extra_time" for period in side) for side in sides), final


def _settle(conn, sid: int, rows, dry_run: bool) -> Counter:
    from .ingest import _bump_matches_tx

    found: Counter = Counter(matches=0, unproven=0)
    ids = [row[0] for row in rows]
    kicks, goals = kicks_by_match(conn, sid, ids), {}
    for mid, *goal in conn.execute(
        """SELECT match_id, team_id, minute, period::text FROM core.match_events
           WHERE season_id = %s AND match_id = ANY(%s) AND event_type = 'goal' AND period IS DISTINCT FROM 'penalties'""", (sid, ids)).fetchall():
        goals.setdefault(mid, []).append(goal)
    writes = []
    for mid, home, away, h, a, hp, ap, bare in rows:
        taken = kicks.get(mid, [])
        score = score_from_kicks(taken, home, away)
        if hp is not None and score != (hp, ap):
            continue
        if score is None:
            found["unproven"] += 1
            continue
        played = played_extra_time(first_kick_minute([kick.minute for kick in taken]))
        at_90, after = _after_90((h, a), home, away, played, goals.get(mid, [])) if bare else ((None, None), (None, None))
        if hp is not None and at_90[0] is None:
            continue
        writes.append((mid, *score, *at_90, *after))
    found["matches"] = len(writes)
    if writes and not dry_run:
        changed = {mid for mid, in conn.execute(
            f"""UPDATE core.matches m
               SET home_penalty_score = n.hp, away_penalty_score = n.ap,
                   home_score_90 = coalesce(m.home_score_90, n.h90), away_score_90 = coalesce(m.away_score_90, n.a90),
                   home_score_et = coalesce(m.home_score_et, n.het), away_score_et = coalesce(m.away_score_et, n.aet)
               FROM unnest(%s::integer[], %s::smallint[], %s::smallint[], %s::smallint[], %s::smallint[], %s::smallint[], %s::smallint[])
                 AS n(id, hp, ap, h90, a90, het, aet)
               WHERE m.id = n.id AND m.season_id = %s
                 AND ((m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL)
                      OR (m.home_penalty_score = n.hp AND m.away_penalty_score = n.ap AND n.h90 IS NOT NULL AND {_BARE}))
               RETURNING m.id""", (*map(list, zip(*writes)), sid)).fetchall()}
        _bump_matches_tx(conn, changed, calculate=changed)
    return found


def settle_shoot_outs(conn, *, recent_days: int | None = None, dry_run: bool = False, chunk_size: int = 500) -> dict[str, int]:
    """Deduce missing shoot-out and regulation scores. `recent_days` leaves older matches to the repair."""
    from .reconcile import _run_tx_with_retry

    total: Counter = Counter(matches=0, unproven=0)
    for (sid,) in conn.execute("SELECT id FROM core.seasons ORDER BY id").fetchall():
        todo = [row[0] for row in conn.execute(_TO_READ, {"sid": sid, "mids": None, "days": recent_days}).fetchall()]
        for start in range(0, len(todo), chunk_size):
            chunk = todo[start:start + chunk_size]

            def _settle_chunk(sid=sid, chunk=chunk) -> Counter:
                if not dry_run:
                    conn.execute("SELECT id FROM core.matches WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", (chunk,))
                return _settle(conn, sid, conn.execute(_TO_READ, {"sid": sid, "mids": chunk, "days": recent_days}).fetchall(), dry_run)

            total.update(_run_tx_with_retry(conn, _settle_chunk, label=f"settle_shoot_outs:{sid}:{start}"))
    return dict(total)


def repair_shoot_outs(conn, *, dry_run: bool = False) -> dict:
    """The command `--mode repair-shoot-outs`, under the sync's lock (PN-198)."""
    lock = "hashtextextended('vega_v2_panna_sync', 0)"
    if not conn.execute(f"SELECT pg_try_advisory_lock({lock})").fetchone()[0]:
        return {"status": "skipped_locked", "dry_run": dry_run}
    try:
        return {"status": "ok", "dry_run": dry_run, **settle_shoot_outs(conn, dry_run=dry_run)}
    finally:
        if not conn.closed:
            conn.execute(f"SELECT pg_advisory_unlock({lock})")
