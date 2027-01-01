"""The score of an Opta match that went to extra time or to a shoot-out (FAILURE_MODES.md sections 23 and 25).

`opta_fixtures.parquet` gives the score after 90 minutes. The goals say what extra time added: the first ones give that
score, the others come after it. A match they do not prove keeps the file's score.
"""

from collections import Counter
from typing import NamedTuple

from .halves import (EXTRA_ACTION, Row, _by_season, _events, _last_shots, _own_goal_evidence, _without_raw, credit_own_goals, event_rank, facts_of,
                     seat_events, went_to_extra_time)
from .own_goals import _by_figures, _named
from .shoot_outs import first_kick_minute, kicks_by_match, played_extra_time, score_from_kicks

LATE_PLAY = 112  # from this minute, a row of a cup match proves extra time by itself (PN-194)


class ShootOut(NamedTuple):
    """The kicks of a match, (player, minute), and whether it had any: a shoot-out follows a level score. `score`: when the
    kicks prove it; `first`: the minute they start."""

    kicks: frozenset = frozenset()
    held: bool = False
    score: tuple[int, int] | None = None
    first: int | None = None


def after_extra_time(rows, facts, evidence, shoot_out: ShootOut, went: bool | None) -> tuple[int, int] | None:
    """The score after extra time, or None when the goals `rows` (halves.Row, each with its scorer's team) prove none.
    `facts.at_90`: the file's score."""
    goals = [i for i, row in enumerate(rows) if row.kind == "goal" and row.period != "penalties"]
    if not went or None in facts.at_90 or len(goals) <= sum(facts.at_90):
        return None
    if any(rows[i].minute is None or rows[i].team not in (facts.home, facts.away) for i in goals):
        return None
    signed = [(rows[i].team, rows[i].player, rows[i].minute) for i in goals if rows[i].player is not None]
    if len(set(signed)) < len(signed):  # a goal counted twice
        return None
    own = _named(rows, goals, evidence) or {i for i in goals if rows[i].own} or _by_figures(rows, goals, evidence.figures)

    def take_shot(goal, available) -> bool:
        # Match in clock order. The earliest eligible shot leaves later
        # attempts available for the next goal by the same scorer.
        for minute in range(goal.minute - 1, goal.minute + 2):
            shot = goal.team, goal.player, minute
            if shot in available:
                available.remove(shot)
                return True
        return False

    def side_is_proven(i, some, available) -> bool:
        """An own goal is; an ordinary one by its shot, or when its player's figures leave no doubt (PN-157)."""
        goal = rows[i]
        if i in own:
            return True
        if goal.player is None:
            clock = goal.team, goal.minute
            return (evidence.goal_counts.get(clock) == 1
                    and sum((rows[j].team, rows[j].minute) == clock for j in some) == 1
                    and (goal.team, None, goal.minute) in evidence.goal_shots)
        if take_shot(goal, available):
            return True
        his = [j for j in some if rows[j].player == goal.player]
        against = sum(j in own for j in his)
        return (goal.player is not None and evidence.scored.get(goal.player, 0) >= len(his) - against
                and evidence.figures.get(goal.player, 0) == against)

    def total(some) -> tuple[int, int]:
        home = sum((rows[i].team == facts.home) != (i in own) for i in some)
        return home, len(some) - home

    def read(some) -> tuple[int, int] | None:
        some = sorted(some, key=lambda i: (event_rank(rows[i].period, rows[i].minute), rows[i].minute, i))
        regular, extra = some[:sum(facts.at_90)], some[sum(facts.at_90):]
        if total(regular) != tuple(facts.at_90) or not all(
                rows[i].period == "extra_time" or (rows[i].period is None and rows[i].minute > 90) for i in extra):
            return None
        available = set(evidence.goal_shots)
        for i in sorted(regular, key=lambda i: rows[i].minute):
            if i not in own and rows[i].player is not None:
                take_shot(rows[i], available)
        if extra and all(side_is_proven(i, some, available) for i in sorted(extra, key=lambda i: rows[i].minute)):
            return total(some)
        return None

    score = read(goals)
    if not shoot_out.held or (score and score[0] == score[1]):
        return score
    # A kick may be filed as a goal (PN-152). Level after 90 minutes, the match is level when the shoot-out starts.
    real = [i for i in goals if not _is_kick(rows[i], shoot_out)]
    if facts.at_90[0] != facts.at_90[1]:  # two legs: nothing tells a kick from a goal
        return score if len(real) == len(goals) else None
    score = read(real)
    return score if score and score[0] == score[1] else None



def _is_kick(goal, shoot_out: ShootOut) -> bool:
    return any(player == goal.player and abs(minute - goal.minute) <= 1 for player, minute in shoot_out.kicks)


def goalless_extra_time(rows, facts, evidence, shoot_out: ShootOut, last: int, raw: bool) -> bool:
    """Whether extra time was played and had no goal (PN-194). `last`: the last minute of play; `raw`: a raw row is in extra time."""
    played = played_extra_time(shoot_out.first)
    if played is None:
        played = raw or (not facts.league and last >= LATE_PLAY)
    if not played or None in facts.at_90 or facts.at_90[0] != facts.at_90[1]:
        return False
    goals = [i for i, row in enumerate(rows) if row.kind == "goal" and row.period != "penalties"]
    if any(rows[i].minute is None or rows[i].team not in (facts.home, facts.away) for i in goals):
        return False
    goals = [i for i in goals if not _is_kick(rows[i], shoot_out)]
    own = _named(rows, goals, evidence) or {i for i in goals if rows[i].own} or _by_figures(rows, goals, evidence.figures)
    home = sum((rows[i].team == facts.home) != (i in own) for i in goals)
    return (home, len(goals) - home) == tuple(facts.at_90) and all(rows[i].period != "extra_time" for i in goals)


# Opta's own finished matches whose rows may say more than the score: as the file gave it, or with scores deduced already.
_ALONE = """m.source = 'opta' AND NOT EXISTS (
           SELECT 1 FROM core.provider_ids o WHERE o.entity_type = 'match' AND o.provider = 'pitchapi' AND o.entity_id = m.id)"""
# An Opta 0-0 may have no events whatsoever. Check the kicks, including withdrawal of a computed decision.
_EVENTS = f"""(p.provider = 'opta' OR (
       p.match_id IS NULL AND m.home_score = 0 AND m.away_score = 0 AND {_ALONE}
       AND EXISTS (SELECT 1 FROM ops.family_provenance s WHERE s.match_id = m.id AND s.family = 'shots' AND s.provider = 'opta')
       AND (m.computed_shootout IS NOT NULL OR EXISTS (
         SELECT 1 FROM core.shots s WHERE s.season_id = %(sid)s AND s.match_id = m.id AND s.period = 'penalties'))
       AND NOT EXISTS (SELECT 1 FROM core.match_events e WHERE e.season_id = %(sid)s AND e.match_id = m.id)))"""
# The 90-minute score alone does not establish who supplied the shoot-out (PN-192).
_TO_READ = f"""SELECT m.id, m.home_score, m.away_score, m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et,
     m.home_penalty_score, m.away_penalty_score,
     CASE WHEN m.computed_extra_time IS NOT NULL AND raw.extra IS NULL
          THEN EXISTS (SELECT 1 FROM core.match_actions a WHERE a.season_id = %(sid)s AND a.match_id = m.id
                       AND a.period_code IN (3, 4) AND a.type_code IN (43, 84)) END AS withdrawn,
     m.computed_extra_time = ARRAY[m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et] AS inferred,
     m.computed_shootout = ARRAY[m.home_penalty_score, m.away_penalty_score] AS still_computed, raw.extra
   FROM core.matches m
   LEFT JOIN ops.family_provenance p ON p.match_id = m.id AND p.family = 'events'
   LEFT JOIN LATERAL (
     SELECT true AS extra FROM core.match_actions a
     WHERE m.home_score = m.away_score AND a.season_id = %(sid)s AND a.match_id = m.id AND {EXTRA_ACTION}
     LIMIT 1
   ) raw ON true
   WHERE m.id = ANY(%(mids)s) AND m.season_id = %(sid)s AND m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
     AND {_EVENTS}
     AND NOT EXISTS (SELECT 1 FROM ops.family_provenance s WHERE s.match_id = m.id AND s.family = 'summary' AND s.provider <> 'opta')
     AND NOT EXISTS (SELECT 1 FROM core.archive_match_attestations a WHERE a.match_id = m.id)
     AND CASE WHEN num_nulls(m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et) = 4 THEN
           (SELECT count(*) FROM core.match_events e WHERE e.season_id = %(sid)s AND e.match_id = m.id AND e.event_type = 'goal'
              AND e.period IS DISTINCT FROM 'penalties') > m.home_score + m.away_score
           OR (num_nulls(m.home_penalty_score, m.away_penalty_score) = 2 AND {_ALONE} AND (
             m.id = ANY(%(projected)s::integer[]) OR raw.extra
             OR EXISTS (SELECT 1 FROM core.shots s WHERE s.season_id = %(sid)s AND s.match_id = m.id
                       AND (s.period = 'penalties' OR (m.home_score = m.away_score AND (s.period = 'extra_time' OR s.minute >= {LATE_PLAY}))))
             OR (m.home_score = m.away_score AND EXISTS (
               SELECT 1 FROM core.match_events e WHERE e.season_id = %(sid)s AND e.match_id = m.id AND (e.period = 'extra_time' OR e.minute >= {LATE_PLAY})))))
         ELSE num_nulls(m.home_score_90, m.away_score_90) = 0
           AND num_nulls(m.home_penalty_score, m.away_penalty_score) <> 1
           AND (num_nulls(m.home_score_et, m.away_score_et) = 0
                OR (num_nulls(m.home_score_et, m.away_score_et) = 2 AND num_nulls(m.home_penalty_score, m.away_penalty_score) = 0))
           AND (({_ALONE}) OR (m.source = 'opta' AND m.home_score = m.home_score_et AND m.away_score = m.away_score_et
                AND m.computed_extra_time = ARRAY[m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et])) END
   ORDER BY m.id"""


def _shoot_outs(conn, sid: int, mids, facts) -> dict[int, ShootOut]:
    kicks = kicks_by_match(conn, sid, mids, fallback=True)
    out = {}
    for mid in mids:
        taken = kicks.get(mid, [])
        out[mid] = ShootOut(
            frozenset((row.player, row.minute) for row in taken if row.player is not None and row.minute is not None),
            bool(taken) or facts[mid].shoot_out,
            score_from_kicks(taken, facts[mid].home, facts[mid].away),
            first_kick_minute([row.minute for row in taken]))
    return out


def settle_extra_time(conn, pairs, *, dry_run: bool = False, changed_out: set | None = None, projected=None,
                      witnessed=(), withdrawals_only=False) -> Counter:
    """Deduce the scores of the matches `pairs` of (season, match) from their stored goals, then what reads them: own
    goals, halves, order (PN-155). Call it with the matches locked. Counts: matches changed, goals of extra time added,
    shoot-out scores and goalless extra times among them, matches with goals left out of a score that nothing explains.

    `changed_out` receives the (season, match) changed, for a caller with more to publish in its transaction: published
    here, their versions would be held while it queues the others, and the calculator does the reverse (deadlock)."""
    from .ingest import _bump_matches_tx
    from .reviewed_results import protected

    found: Counter = Counter(matches=0, goals=0, goalless=0, shoot_outs=0, unproven=0)
    moved: set[tuple[int, int]] = set()
    for sid, mids in _by_season(pairs).items():
        extra_ids = [mid for mid in mids if mid in witnessed or any(
            new.period == "extra_time" for _, new in (projected or {}).get(mid, ()))]
        read = conn.execute(_TO_READ, {"sid": sid, "mids": mids, "projected": extra_ids}).fetchall()
        stored = {mid: (tuple(row[:2]), tuple(row[2:4]), tuple(row[4:6]), tuple(row[6:8])) for mid, *row in read}
        level = {mid for mid, (final, regular, extra, _) in stored.items()
                 if final == regular == extra and final[0] == final[1]}
        withdrawn = {mid for mid, *_, removed, inferred, _, _ in read if removed and inferred and mid in level}
        reported = {mid for mid, *_, inferred, _, _ in read if not inferred and mid in level}
        if withdrawals_only:
            stored = {mid: stored[mid] for mid in withdrawn}
        supplied = {mid for mid, *_, same, _ in read if mid in stored and not same and stored[mid][3] != (None, None)}
        raw_extra = {mid for mid, *_, played in read if played}
        if not stored:
            continue
        ids = list(stored)
        # Deduced scores must not prove themselves: judge again from the 90 minutes.
        facts = {mid: f._replace(extra=False) for mid, f in facts_of(conn, ids).items()}
        events, evidence, last = _events(conn, sid, ids), _own_goal_evidence(conn, sid, ids), _last_shots(conn, sid, ids)
        bare, shoot_outs = _without_raw(conn, [(sid, mid) for mid in ids]), _shoot_outs(conn, sid, ids, facts)
        changed = {}
        for mid in stored:
            if projected and mid in projected:
                # The preview must see the same reseated rows as an actual repair.
                seats = dict(projected[mid])
                events[mid] = sorted((seats.get(e, e) for e in events[mid]), key=lambda e: e.seq)
            rows = [Row(e.kind, e.minute, None, e.scorer(facts[mid]), e.player,
                        None if mid in bare and e.period != "penalties" else e.period, own=bool(e.own)) for e in events[mid]]
            kicks = shoot_outs[mid]
            minutes = [row.minute for row in rows if row.period != "penalties" and (row.player, row.minute) not in kicks.kicks]
            event_extra = any(row.period == "extra_time" for row in rows)
            went = event_extra or went_to_extra_time(
                [*([] if kicks.held else [last.get(mid)]), *minutes], facts[mid])
            score = after_extra_time(rows, facts[mid], evidence[mid], kicks, went)
            regular, none, before = tuple(facts[mid].at_90), (None, None), stored[mid]
            # A card may have been seated by the clock alone. Its inferred
            # period cannot turn an ambiguous minute into proof of play.
            if score is None and goalless_extra_time(
                    rows, facts[mid], evidence[mid], kicks, max((m for m in (last.get(mid), *minutes) if m is not None), default=0),
                    mid in raw_extra or mid in witnessed):
                score = regular
            home, away = facts[mid].home, facts[mid].away
            if score and (evidence[mid].side_total(home, away) > score[0] or evidence[mid].side_total(away, home) > score[1]):
                score = None  # a goal the events do not have
            given = before[3] if mid in supplied else None
            if withdrawals_only and (score or kicks.held):
                continue
            backed = mid in reported or (mid in level and event_extra and before[3] == none and mid not in withdrawn)
            if not score and backed and played_extra_time(kicks.first) is not False:
                # The earlier proof may be in a separate repair file. Missing
                # actions or an untimed kick cannot retract that duration.
                score = regular
            if given and before[1] != none and not score:
                continue  # no new evidence about extra time, retain the supplied score line
            if (not given and kicks.held and before[3] == none
                    and not evidence[mid].shots_agree(home, away, score or regular)):
                # The fixture and its events can be corrected before the shots arrive.
                # An old shoot-out cannot decide a new result, even on a later repair.
                continue
            shoot_out = given or kicks.score or none
            # The file's score is the one after 90 minutes, and a match whose shoot-out is deduced says so (PN-195).
            new = (score, regular, score, shoot_out) if score else (regular, regular if kicks.score and not given else none, none, shoot_out)
            found["unproven"] += score is None and sum(row.kind == "goal" and row.period != "penalties" for row in rows) > sum(regular)
            if new != before:
                changed[mid] = new
        # A partial replay cannot supplant a reviewed result. Only look up the
        # clubs, date and competition for scores this import would change.
        for mid in protected(conn, {mid: stored[mid] for mid in changed}):
            del changed[mid]
        for mid, new in changed.items():
            score, regular = new[2], new[1]
            found["goals"] += sum(score) - sum(regular) if score != none else 0
            found["goalless"] += score != none and score == regular and stored[mid][2] != regular
            found["shoot_outs"] += new[3] not in (none, stored[mid][3])
        found["matches"] += len(changed)
        if dry_run and changed_out is not None:
            changed_out.update((sid, mid) for mid in changed)
        if not changed or dry_run:
            continue
        conn.execute(
            """UPDATE core.matches m
               SET home_score = n.h, away_score = n.a, home_score_90 = n.h90, away_score_90 = n.a90, home_score_et = n.het, away_score_et = n.aet,
                   home_penalty_score = n.hp, away_penalty_score = n.ap,
                   computed_extra_time = CASE
                       WHEN n.het IS NULL THEN NULL
                       WHEN (m.home_score_90, m.away_score_90, m.home_score_et, m.away_score_et)
                            IS DISTINCT FROM (n.h90, n.a90, n.het, n.aet) THEN ARRAY[n.h90, n.a90, n.het, n.aet]
                       ELSE m.computed_extra_time END,
                   computed_shootout = CASE WHEN n.computed THEN ARRAY[n.hp, n.ap] END
               FROM unnest(%s::integer[], %s::smallint[], %s::smallint[], %s::smallint[], %s::smallint[], %s::smallint[], %s::smallint[],
                           %s::smallint[], %s::smallint[], %s::boolean[]) AS n(id, h, a, h90, a90, het, aet, hp, ap, computed)
               WHERE m.id = n.id""",
            (list(changed), *map(list, zip(*(sum(new, ()) for new in changed.values()))),
             [mid not in supplied and None not in new[3] for mid, new in changed.items()]))
        lost = [mid for mid in changed if mid in withdrawn and changed[mid][2] == none]
        if lost:
            from .halves import revisit_withdrawn_periods

            revisit_withdrawn_periods(conn, sid, lost)
        if remaining := [mid for mid in changed if mid not in withdrawn or changed[mid][2] != none]:
            seat_events(conn, sid, remaining, appended=False)
        moved.update((sid, mid) for mid in changed)
    if changed_out is not None:
        changed_out |= moved
    elif moved:
        mids = {mid for _sid, mid in moved}
        _bump_matches_tx(conn, mids, calculate=mids)
    return found


def settle_scores(conn, pairs, *, recent_days: int | None = None, chunk_size: int = 500) -> int:
    """Judge again the scores and the own goals of matches whose figures have changed; returns the matches changed.
    `recent_days`: leave the older ones to the repairs, as the rest of the nightly import does."""
    from .ingest import _bump_matches_tx
    from .reconcile import _run_tx_with_retry

    if recent_days:
        recent = {mid for mid, in conn.execute(
            "SELECT id FROM core.matches WHERE id = ANY(%s) AND match_date >= current_date - %s::integer",
            ([mid for _sid, mid in pairs], int(recent_days))).fetchall()}
        pairs = {pair for pair in pairs if pair[1] in recent}
    ordered, changed = sorted(pairs), 0
    for start in range(0, len(ordered), chunk_size):
        chunk = ordered[start:start + chunk_size]

        def _settle(chunk=chunk) -> int:
            conn.execute("SELECT id FROM core.matches WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", ([mid for _sid, mid in chunk],))
            moved: set[tuple[int, int]] = set()
            scores = settle_extra_time(conn, chunk, changed_out=moved)["matches"]
            credited = credit_own_goals(conn, chunk)
            if mids := {mid for _sid, mid in moved} | credited:
                _bump_matches_tx(conn, mids, calculate=mids)
            return scores + len(credited)

        changed += _run_tx_with_retry(conn, _settle, label=f"settle_scores:{start}")
    return changed


def repair_opta_extra_time(conn, *, dry_run: bool = False, chunk_size: int = 500) -> dict:
    """Deduce the scores of every stored Opta match, from the database alone (PN-156). Safe to stop and to run again."""
    from .reconcile import _run_tx_with_retry

    lock = "hashtextextended('vega_v2_panna_sync', 0)"
    if not conn.execute(f"SELECT pg_try_advisory_lock({lock})").fetchone()[0]:
        return {"status": "skipped_locked", "dry_run": dry_run}
    total: Counter = Counter(matches_read=0, matches=0, goals=0, goalless=0, shoot_outs=0, unproven=0)
    try:
        for (sid,) in conn.execute("SELECT id FROM core.seasons ORDER BY id").fetchall():
            season = [mid for mid, in conn.execute(
                f"""SELECT m.id FROM core.matches m
                    LEFT JOIN ops.family_provenance p ON p.match_id = m.id AND p.family = 'events'
                    WHERE m.season_id = %(sid)s AND m.status = 'finished' AND {_EVENTS}
                    ORDER BY m.id""", {"sid": sid}).fetchall()]
            total["matches_read"] += len(season)
            for start in range(0, len(season), chunk_size):
                chunk = season[start:start + chunk_size]

                def _settle(sid=sid, chunk=chunk) -> Counter:
                    if not dry_run:
                        conn.execute("SELECT id FROM core.matches WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", (chunk,))
                    return settle_extra_time(conn, [(sid, mid) for mid in chunk], dry_run=dry_run)

                total.update(_run_tx_with_retry(conn, _settle, label=f"repair_opta_extra_time:{sid}:{start}"))
        return {"status": "ok", "dry_run": dry_run, **total}
    finally:
        if not conn.closed:
            conn.execute(f"SELECT pg_advisory_unlock({lock})")
