"""A league match held twice is one match (docs/audits/2026-12-26/FAILURE_MODES_LEAGUE_MATCH_DOUBLES.md).

The two sources each give a final a row before both clubs are known; one source gives a match a new key with its new date.
Every night, after Opta's import, the row that is the same match goes: what only it has goes to the one that stays, and its
address and its keys lead there. `reconcile._execute_match_merges` writes; this module says which rows are one match."""

from collections import Counter, defaultdict
from datetime import timedelta
import json
import os

import psycopg

from .identity_cli import _MATCH_REC_SELECT, _close_identity_reviews, _copy_loser_forecasts_prelock, _rollback_unmerged_copied_forecasts
from .reconcile import (
    _SAME_DAY_KNOCKOUT_ROUND_RE, _can_delete_agg, _different_forecasts, _drain_fixture_agg_pending,
    _execute_match_merges, _find_fk_table_conflict, _find_played_fact_mids, _league_coverage_conflict, _league_shot_annotations,
    _load_core_match_table_cols,
)

NEAR = 2  # days between the two sources' dates of one match
MOVED = 45  # days a match moves at most, while nothing but Opta says it is the same
AROUND = 14  # days before the two dates in which Opta must have the clubs' other matches; days a match is brought forward at most
FOLLOWED = timedelta(days=7)  # between the arrival of a row to leave and Opta's last calendar: Opta had time to move the match
AT_MOST = 120  # rows to leave in one run (LD-17): 88 the first time, and a league that moves nine rounds makes 81
UNPLAYED = {"not_started", "postponed"}
TWO_SOURCES, SAME_ROUND, KNOWN_ONCE = "one_match_two_sources", "moved_same_round", "moved_known_once"
_SCORES = ((6, 7), (11, 12), (14, 15), (16, 17), (18, 19))  # _MATCH_REC_SELECT: final, half-time, 90 minutes, extra time, shoot-out
_LOCK = "hashtextextended('vega_v2_panna_sync', 0)"


class _Row:
    """A match of the base, and whose it is."""

    def __init__(self, rec, providers, rounds):
        self.rec, self.id, self.edition, self.day, self.status, self.round = rec, rec[0], rec[2], rec[3], rec[8], rec[9]
        self.ours, self.opta = "pitchapi" in providers, "opta" in providers
        stage, name = rounds.get(self.round, ("regular", ""))
        self.knockout = stage != "regular" or bool(_SAME_DAY_KNOCKOUT_ROUND_RE.search(name))
        # A date and nothing else: what a match moved leaves behind.
        self.unplayed = self.status in UNPLAYED and rec[10] is None and all(rec[i] is None for pair in _SCORES for i in pair)
        self.empty = self.ours and not self.opta and self.unplayed

    def valid_result(self, other=None, *, allow_missing_leg=False):
        """Check the row alone for a moved date, or both feeds' combined result."""
        if other is None:
            other = self
        # Scores are cumulative through extra time. Never attach the score
        # of a replay to a suspended or cancelled fixture.
        if {self.status, other.status} - UNPLAYED - {"finished", "awarded"}:
            return False
        if self.status != other.status and not (UNPLAYED & {self.status, other.status}):
            return False
        # A stale pre-match date can agree with a result. A row marked
        # unplayed with evidence of play cannot safely supply a score phase.
        if any(row.status in UNPLAYED and not row.unplayed for row in (self, other)):
            return False
        if self.rec[13] != other.rec[13] and not (allow_missing_leg and None in (self.rec[13], other.rec[13])):
            return False
        if self.round is not None and other.round is not None and self.round != other.round:
            return False
        if self.day != other.day and (self.knockout or other.knockout):
            return False
        scores = []
        for start, end in _SCORES:
            a, b = self.rec[start:end + 1], other.rec[start:end + 1]
            if any(None in pair and pair != (None, None) for pair in (a, b)):
                return False
            if a[0] is not None and b[0] is not None and a != b:
                return False
            scores.append(a if a[0] is not None else b if b[0] is not None else None)
        final, half, normal, extra, penalties = scores
        if self.status in UNPLAYED and other.status in UNPLAYED:
            return not any(scores)
        if final is None or any(min(pair) < 0 for pair in scores if pair):
            return False
        phases = [pair for pair in (half, normal, extra, final) if pair]
        if any(a > b for early, late in zip(phases, phases[1:]) for a, b in zip(early, late)):
            return False
        if extra and extra != final or normal and not extra and normal != final:
            return False
        return not penalties or (final[0] == final[1] and penalties[0] != penalties[1])

    def away_from(self, other):
        return abs((self.day - other.day).days)


def _meetings(conn, edition=None):
    """{(edition, host, guest): its rows} of the meetings held more than once. Neither cups of public files nor archives."""
    scope = "AND m.competition_season_id = %s" if edition is not None else ""
    recs = conn.execute(
        f"""WITH held AS ({_MATCH_REC_SELECT}), several AS (
              SELECT m.competition_season_id, m.home_team_id, m.away_team_id FROM core.matches m
              JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
              WHERE m.season_id >= 2021 AND m.match_date IS NOT NULL AND m.source::text NOT IN ('open_matchday', 'archive') {scope}
              GROUP BY 1, 2, 3 HAVING count(*) > 1)
            SELECT held.* FROM held JOIN several USING (competition_season_id, home_team_id, away_team_id)
            WHERE held.match_date IS NOT NULL AND held.source NOT IN ('open_matchday', 'archive') ORDER BY held.id""",
        (edition,) if edition is not None else ()).fetchall()
    providers, ids = defaultdict(set), [r[0] for r in recs]
    for match, provider in conn.execute(
            "SELECT entity_id, provider::text FROM core.provider_ids WHERE entity_type = 'match' AND is_current AND entity_id = ANY(%s)", (ids,)).fetchall():
        providers[match].add(provider)
    rounds = {i: (stage, name or "") for i, stage, name in conn.execute(
        "SELECT id, stage::text, name FROM core.rounds WHERE id = ANY(%s)", ([r[9] for r in recs if r[9]],)).fetchall()}
    meetings = defaultdict(list)
    for rec in recs:
        meetings[rec[2], rec[4], rec[5]].append(_Row(rec, providers[rec[0]], rounds))
    return meetings


def _two_sources(rows):
    """LD-1: Opta's row alone and PitchAPI's row alone, two days apart at most, nobody else in question."""
    theirs, ours = [r for r in rows if r.opta and not r.ours], [r for r in rows if r.ours]
    for gone in theirs:
        near = [r for r in ours if r.away_from(gone) <= NEAR]
        if len(near) == 1 and not near[0].opta and gone.valid_result(near[0]) and sum(r.away_from(near[0]) <= NEAR for r in theirs) == 1:
            yield gone, near[0]


def _same_round(rows):
    """LD-4: a postponed row and the other match of its round, whichever date comes first."""
    for gone in rows:
        if gone.empty and gone.status == "postponed" and gone.round and not gone.knockout and not gone.rec[13]:
            same = [r for r in rows if r.ours and r.round == gone.round and r.status not in ("postponed", "canceled", "suspended")]
            if len(same) == 1 and not same[0].rec[13] and same[0].valid_result():
                yield gone, same[0]


def _known_once(conn, meetings):
    """LD-6: a date and nothing else, beside the one row of the meeting Opta has, when Opta also has the other matches of the
    two clubs around those dates: it would have this one twice if it were played twice. Dates alone say nothing: 370 pairs of
    results since 2021 have the same host and guest within five weeks."""
    # Pending repairs are not independent calendar evidence. A row selected
    # by the regular-round rule may have only a PitchAPI key.
    pairs = []
    for rows in meetings.values():
        if len(rows) != 2:
            continue
        for gone, stays in (rows, rows[::-1]):
            if gone.empty and stays.ours and stays.opta and _may_have_moved(gone, stays):
                pairs.append((gone, stays))
    if not pairs:
        return
    calendar, dates = defaultdict(list), defaultdict(list)
    for edition, match, home, away, day, has in conn.execute(
            """SELECT m.competition_season_id, m.id, m.home_team_id, m.away_team_id, m.match_date,
                      EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type = 'match' AND p.entity_id = m.id AND p.provider = 'opta' AND p.is_current)
               FROM core.matches m WHERE m.competition_season_id = ANY(%s) AND m.match_date IS NOT NULL AND m.status <> 'canceled'""",
            (sorted({gone.edition for gone, _ in pairs}),)).fetchall():
        dates[edition, home, away].append(day)
        for club in (home, away):
            calendar[edition, club].append((day, match, has))
    # Every import writes Opta's day on the row both sources share. The number of a row says nothing: one calendar brings both.
    read = conn.execute("""SELECT max(asset_updated_at) FROM ops.panna_sync_state
                           WHERE release_tag = 'opta-latest' AND asset_name = 'opta_fixtures.parquet' AND status = 'ok'""").fetchone()[0]
    arrived = dict(conn.execute("SELECT entity_id, updated_at FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'pitchapi' AND is_current AND entity_id = ANY(%s)",
                                ([gone.id for gone, _ in pairs],)).fetchall())
    # When a whole round moves, the other old dates are not missing matches.
    # Exclude only dates that have their own independently verified replacement.
    # If one fails, include it again before accepting any neighbouring match.
    moving = {}
    for gone, stays in pairs:
        start, end = sorted((gone.day, stays.day))
        home, away = stays.rec[4:6]
        if (gone.knockout or stays.knockout or gone.rec[13] or stays.rec[13]
                or (gone.round and stays.round and gone.round != stays.round)
                or any(start < day < end for day in dates[stays.edition, away, home])):
            yield gone, stays, "POSSIBLE_REPEAT_MEETING"
        elif gone.status != "postponed" and not (read and arrived.get(gone.id) and read - arrived[gone.id] >= FOLLOWED):
            yield gone, stays, "OPTA_MAY_NOT_HAVE_FOLLOWED"
        else:
            moving[gone.id] = (gone, stays)
    # A postponement with a recorded event stays on the calendar. It can still
    # be reported as held, but it cannot excuse another gap in Opta's coverage.
    played = _find_played_fact_mids(
        conn, [(gone.rec[1], gone.id) for gone, _ in moving.values()], ignore_pre_match=True,
    ) if len(moving) > 1 else set()
    while moving:
        before = len(moving)
        for gone, stays in list(moving.values()):
            first, last = min(gone.day, stays.day) - timedelta(days=AROUND), max(gone.day, stays.day)
            # A published asset with no other matches of one club proves
            # nothing. Near the opening round its next match can be the
            # first witness. Still require every match up to the later date.
            calendars = [calendar[stays.edition, club] for club in stays.rec[4:6]]
            if (not all(any(has and mid != stays.id and first <= day <= last + timedelta(days=AROUND)
                            for day, mid, has in games) for games in calendars)
                    or any(not has and mid != gone.id and (mid not in moving or mid in played) for games in calendars
                           for day, mid, has in games if first <= day <= last)):
                del moving[gone.id]
                yield gone, stays, "OPTA_HAS_NOT_THEIR_OTHER_MATCHES"
        if len(moving) == before:
            break
    for gone, stays in moving.values():
        yield gone, stays, None


def _may_have_moved(gone, stays):
    """A match keeps one date of the two: the later one, or the one it was brought forward to."""
    if stays.status == "postponed" or not stays.valid_result():
        return False
    after = (gone.day - stays.day).days
    if stays.status in UNPLAYED:
        return abs(after) <= MOVED and stays.status != "postponed"
    return gone.status == "postponed" and -MOVED <= after <= AROUND


def _candidates(conn, edition=None):
    """Use the same calendar rules during discovery and under the edition lock."""
    meetings = _meetings(conn, edition)
    for rows in meetings.values():
        for rule, found in ((TWO_SOURCES, _two_sources(rows)), (SAME_ROUND, _same_round(rows))):
            for gone, stays in found:
                yield (rule, gone, stays), None
    for gone, stays, doubt in _known_once(conn, meetings):
        yield (KNOWN_ONCE, gone, stays), doubt


def _plan(conn, calc):
    """Keepers can receive several rows, but cannot leave in the same pass."""
    plan, keepers, unsure = {}, set(), []
    columns = None
    for pair, doubt in _candidates(conn):
        rule, gone, stays = pair
        if gone.id in plan or stays.id in plan or gone.id in keepers:
            continue
        if rule == TWO_SOURCES:
            gone.details = {}
            conflict = _league_coverage_conflict(conn, gone.rec, stays.rec, plan=gone.details)
            if not conflict:
                # Match the locked payload check, including the period of each team's measurements.
                if columns is None:
                    columns = _load_core_match_table_cols(conn)
                conflict = _find_fk_table_conflict(conn, gone.rec[1], gone.id, stays.id, core_table_cols=columns)
            if not conflict:
                # A collector-only preview cannot clear measurements
                # or histories it cannot inspect.
                if not calc.execute("SELECT has_schema_privilege('agg', 'USAGE')").fetchone()[0]:
                    conflict = "unverified_aggregates"
                elif _league_shot_annotations(calc, gone.rec[1], gone.id):
                    conflict = "shot_annotations"
                elif _different_forecasts(calc, gone.rec[1], gone.id, stays.id):
                    conflict = "forecast"
            if conflict:
                doubt = f"DIFFERENT_{conflict.upper()}_COVERAGE"
        if doubt:
            unsure.append((pair, doubt))
        else:
            plan[gone.id] = pair
            keepers.add(stays.id)
    return list(plan.values()), unsure


def _merge(conn, calc, pairs):
    """Write the pairs of one league, in one transaction."""
    planned = [(gone.id, stays.id, gone.rec[1], rule, gone.rec, stays.rec) for rule, gone, stays in pairs]
    played = [p for p in planned if p[3] == TWO_SOURCES]
    # The forecast published before a match that was played goes with it. One made for a date that never came does not.
    halves = {i for (i,) in conn.execute("SELECT match_id FROM core.match_score_selections WHERE score_phase = 'half_time' AND match_id = ANY(%s)",
                                         ([i for p in planned for i in p[:2]],)).fetchall()}
    original = {gone.id: getattr(gone, "details", None) for _, gone, _ in pairs}

    def recheck():
        return {(rule, gone.id, stays.id): original.get(gone.id)
                for (rule, gone, stays), doubt in _candidates(conn, pairs[0][1].edition) if not doubt}

    touched, summary = set(), {"agg_rows_deleted": 0}
    _, logs, elevens = _copy_loser_forecasts_prelock(calc, [p[:3] for p in played], core_conn=conn)
    try:
        _execute_match_merges(conn, calc, planned, halves, touched, set(), set(), summary,
                              allow_loser_forecasts=True, recheck_league=recheck)
    finally:
        _rollback_unmerged_copied_forecasts(calc, logs, elevens, core_conn=conn)
    left = {i for (i,) in conn.execute("SELECT id FROM core.matches WHERE id = ANY(%s)", ([p[0] for p in planned],)).fetchall()}
    for gone, stays, season, *_ in played:
        if gone in left:
            continue
        leave_unnamed_players(conn, calc, gone, stays, season)
    return left, summary.get("status") == "incomplete"


def leave_unnamed_players(conn, calc, gone, stays, season):
    """After two rows of a match played became one. A player only one source names has no figures here: his grade was the other row's."""
    calc.execute("""DELETE FROM agg.player_match_grades g WHERE g.season_id = %s AND g.match_id = %s
                      AND EXISTS (SELECT 1 FROM core.player_match_stats s WHERE s.season_id = g.season_id AND s.match_id = g.match_id)
                      AND NOT EXISTS (SELECT 1 FROM core.player_match_stats s WHERE s.season_id = g.season_id AND s.match_id = g.match_id AND s.player_id = g.player_id)""",
                 (season, stays))
    with conn.transaction():
        _close_identity_reviews(conn, entity_type="match", reason="CROSS_PROVIDER_DUPLICATE_MATCH", resolved_entity_id=stays, exact_candidate_pair=[gone, stays])


def settle_fixture_doubles(conn, calc_conn=None, *, dry_run=False, at_most=None):
    """Make one match of the rows that are one. `held`: the pairs refused, and why; `unsure`: those that look alike without
    proof, left as they are. More than `at_most` rows to leave: `too_many`, nothing is written. A second run writes nothing."""
    calc = calc_conn or conn
    if not dry_run:
        if not _can_delete_agg(calc, require_grade_write=True):
            raise RuntimeError("CALC_CONN_REQUIRED_FOR_AGG_CLEANUP: pass --calc-database-url / V2_CALC_DATABASE_URL")
        if not conn.execute(f"SELECT pg_try_advisory_lock({_LOCK})").fetchone()[0]:
            return {"status": "locked", "dry_run": False, "found": 0, "merged": 0, "held": [], "pairs": [], "unsure": [], "leagues": {}}
    try:
        incomplete = False
        plan, unsure = _plan(conn, calc)
        too_many = len(plan) > (AT_MOST if at_most is None else at_most)
        if not dry_run and not too_many:
            summary = {"agg_rows_deleted": 0}
            _drain_fixture_agg_pending(conn, calc, summary)
            if summary.get("status") == "incomplete":
                return {"status": "incomplete", "dry_run": False, "found": 0, "merged": 0,
                        "held": [], "pairs": [], "unsure": [], "leagues": {}}
        by_league = defaultdict(list)
        for pair in plan:
            by_league[pair[1].edition].append(pair)
        editions = sorted({*by_league, *(gone.edition for (_, gone, _), _ in unsure)})
        names = dict(conn.execute(
            """SELECT cs.id, c.name || ' ' || coalesce(nullif(btrim(cs.native_label), ''), '(#' || cs.id || ')')
               FROM core.competition_seasons cs JOIN core.competitions c ON c.id = cs.competition_id
               WHERE cs.id = ANY(%s)""", (editions,)))
        held = []
        for edition in () if dry_run or too_many else sorted(by_league):
            pairs, why = by_league[edition], None
            try:
                left, pending = _merge(conn, calc, pairs)
                incomplete |= pending
            except psycopg.Error as error:
                # Cleanup can fail after the core transaction committed.
                incomplete, why = True, type(error).__name__
                redirects = dict(conn.execute(
                    "SELECT old_match_id, match_id FROM core.match_redirects WHERE old_match_id = ANY(%s)",
                    ([gone.id for _, gone, _ in pairs],),
                ).fetchall())
                left = {gone.id for _, gone, stays in pairs if redirects.get(gone.id) != stays.id}
            held += [_said(names, pair) | {"why": why or _why(conn, pair[1].id, pair[2].id)} for pair in pairs if pair[1].id in left]
        return {
            "status": "too_many" if too_many else "incomplete" if incomplete else "ok", "dry_run": dry_run, "found": len(plan), "merged": 0 if dry_run or too_many else len(plan) - len(held), "held": held,
            "leagues": dict(sorted(Counter(names.get(gone.edition, f"#{gone.edition}") for _, gone, _ in plan).items())),
            "pairs": [_said(names, pair) for pair in plan], "unsure": [_said(names, pair) | {"why": doubt} for pair, doubt in unsure],
        }
    finally:
        if not dry_run:
            conn.execute(f"SELECT pg_advisory_unlock({_LOCK})")


def _said(names, pair):
    rule, gone, stays = pair
    return {"gone": gone.id, "stays": stays.id, "rule": rule, "league": names.get(gone.edition), "was": f"{gone.day} {gone.status}", "is": f"{stays.day} {stays.status}"}


def _why(conn, gone, stays):
    found = conn.execute("""SELECT reason FROM ops.identity_review WHERE entity_type = 'match' AND candidate_entity_ids @> %s::integer[] AND reason <> 'CROSS_PROVIDER_DUPLICATE_MATCH'
                            ORDER BY updated_at DESC LIMIT 1""", ([gone, stays],)).fetchone()
    return found[0] if found else "HOLDS_A_FACT_OR_A_REVIEW"


def switched_off():
    """V2_FIXTURE_DOUBLES=off in the task's environment: neither step after the import."""
    return os.environ.get("V2_FIXTURE_DOUBLES", "").strip().lower() == "off"


def after_import(conn, calc_conn, result):
    """LD-15: the import is over and its session may move keys again. What fails here is counted; what it wrote stays. An
    import may run without the calculator's access: nothing is merged then, and the result says so. V2_FIXTURE_DOUBLES=off
    in the task's environment leaves this step out and keeps the import."""
    if switched_off():
        result["fixture_doubles"] = {"status": "off"}
        return
    try:
        if not _can_delete_agg(calc_conn or conn, require_grade_write=True):
            result["fixture_doubles"] = {"status": "no_calculator_access"}
            return
        done = settle_fixture_doubles(conn, calc_conn)
        print(json.dumps({"event": "fixture_doubles", **{k: done[k] for k in ("status", "found", "merged", "leagues", "held", "unsure")}}, default=str), flush=True)
        result["fixture_doubles"] = {k: done[k] for k in ("status", "found", "merged")} | {k: len(done[k]) for k in ("held", "unsure")}
        if done["status"] in ("too_many", "incomplete"):
            result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
    except Exception as error:
        print(json.dumps({"event": "fixture_doubles_error", "error_code": type(error).__name__.upper()[:60], "detail": str(error)[:300]}), flush=True)
        result["errors"] = result.get("errors", 0) + 1
        result["status"] = "partial"
