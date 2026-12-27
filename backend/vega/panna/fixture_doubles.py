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
from .reconcile import _SAME_DAY_KNOCKOUT_ROUND_RE, _can_delete_agg, _drain_fixture_agg_pending, _execute_match_merges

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
        self.empty = self.ours and not self.opta and self.status in UNPLAYED and rec[10] is None and all(rec[i] is None for pair in _SCORES for i in pair)

    def agrees(self, other):
        return all(self.rec[i] is None or other.rec[i] is None or self.rec[i] == other.rec[i] for pair in _SCORES for i in pair)

    def away_from(self, other):
        return abs((self.day - other.day).days)


def _meetings(conn):
    """{(edition, host, guest): its rows} of the meetings held more than once. Neither cups of public files nor archives."""
    recs = conn.execute(
        f"""WITH held AS ({_MATCH_REC_SELECT}), several AS (
              SELECT m.competition_season_id, m.home_team_id, m.away_team_id FROM core.matches m
              JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
              WHERE m.season_id >= 2021 AND m.match_date IS NOT NULL AND m.source::text NOT IN ('open_matchday', 'archive')
              GROUP BY 1, 2, 3 HAVING count(*) > 1)
            SELECT held.* FROM held JOIN several USING (competition_season_id, home_team_id, away_team_id)
            WHERE held.match_date IS NOT NULL AND held.source NOT IN ('open_matchday', 'archive') ORDER BY held.id""").fetchall()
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
        if len(near) == 1 and not near[0].opta and gone.agrees(near[0]) and sum(r.away_from(near[0]) <= NEAR for r in theirs) == 1:
            yield gone, near[0]


def _same_round(rows):
    """LD-4: a postponed row and the other match of its round, whichever date comes first."""
    for gone in rows:
        if gone.empty and gone.status == "postponed" and gone.round and not gone.knockout:
            same = [r for r in rows if r.ours and r.round == gone.round and r.status not in ("postponed", "canceled", "suspended")]
            if len(same) == 1:
                yield gone, same[0]


def _known_once(conn, meetings, plan):
    """LD-6: a date and nothing else, beside the one row of the meeting Opta has, when Opta also has the other matches of the
    two clubs around those dates: it would have this one twice if it were played twice. Dates alone say nothing: 370 pairs of
    results since 2021 have the same host and guest within five weeks."""
    told = {stays.id for _, _, stays in plan.values()}  # Opta's row joins it (LD-1)
    known = lambda r: r.opta or r.id in told  # noqa: E731
    pairs = []
    for rows in meetings.values():
        rows = [r for r in rows if r.id not in plan]
        stays, dates = [r for r in rows if known(r)], [r for r in rows if r.empty and r.id not in told]
        if len(stays) == 1 and dates and len(rows) == 1 + len(dates) and stays[0].ours:
            pairs += [(gone, stays[0]) for gone in dates if _may_have_moved(gone, stays[0])]
    if not pairs:
        return
    moving, calendar = {gone.id for gone, _ in pairs} | set(plan), defaultdict(list)
    for edition, match, home, away, day, has in conn.execute(
            """SELECT m.competition_season_id, m.id, m.home_team_id, m.away_team_id, m.match_date,
                      EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type = 'match' AND p.entity_id = m.id AND p.provider = 'opta' AND p.is_current)
               FROM core.matches m WHERE m.competition_season_id = ANY(%s) AND m.match_date IS NOT NULL AND m.status <> 'canceled'""",
            (sorted({gone.edition for gone, _ in pairs}),)).fetchall():
        if match not in moving:
            for club in (home, away):
                calendar[edition, club].append((day, has or match in told))
    # Every import writes Opta's day on the row both sources share. The number of a row says nothing: one calendar brings both.
    read = conn.execute("""SELECT max(asset_updated_at) FROM ops.panna_sync_state
                           WHERE release_tag = 'opta-latest' AND asset_name = 'opta_fixtures.parquet' AND status = 'ok'""").fetchone()[0]
    arrived = dict(conn.execute("SELECT entity_id, updated_at FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'pitchapi' AND is_current AND entity_id = ANY(%s)",
                                ([gone.id for gone, _ in pairs],)).fetchall())
    for gone, stays in pairs:
        first, last = min(gone.day, stays.day) - timedelta(days=AROUND), max(gone.day, stays.day)
        if not all(has for club in stays.rec[4:6] for day, has in calendar[stays.edition, club] if first <= day <= last):
            yield gone, stays, "OPTA_HAS_NOT_THEIR_OTHER_MATCHES"
        elif gone.status != "postponed" and not (read and read - arrived[gone.id] >= FOLLOWED):
            yield gone, stays, "OPTA_MAY_NOT_HAVE_FOLLOWED"
        else:
            yield gone, stays, None


def _may_have_moved(gone, stays):
    """A match keeps one date of the two: the later one, or the one it was brought forward to."""
    after = (gone.day - stays.day).days
    if stays.status in UNPLAYED:
        return abs(after) <= MOVED and stays.status != "postponed"
    return gone.status == "postponed" and -MOVED <= after <= AROUND


def _plan(conn):
    """([(rule, row to leave, row that stays)], [(the same, why not)] of the pairs that look alike without proof). Each row
    leaves once."""
    meetings, plan = _meetings(conn), {}
    for rows in meetings.values():
        for rule, found in ((TWO_SOURCES, _two_sources(rows)), (SAME_ROUND, _same_round(rows))):
            for gone, stays in found:
                if gone.id not in plan and stays.id not in plan:
                    plan[gone.id] = rule, gone, stays
    unsure = []
    for gone, stays, doubt in list(_known_once(conn, meetings, plan)):
        if doubt:
            unsure.append(((KNOWN_ONCE, gone, stays), doubt))
        else:
            plan[gone.id] = KNOWN_ONCE, gone, stays
    return list(plan.values()), unsure


def _merge(conn, calc, pairs):
    """Write the pairs of one league, in one transaction."""
    planned = [(gone.id, stays.id, gone.rec[1], rule, gone.rec, stays.rec) for rule, gone, stays in pairs]
    played = [p for p in planned if p[3] == TWO_SOURCES]
    # The forecast published before a match that was played goes with it. One made for a date that never came does not.
    _, logs, elevens = _copy_loser_forecasts_prelock(calc, [p[:3] for p in played], core_conn=conn)
    halves = {i for (i,) in conn.execute("SELECT match_id FROM core.match_score_selections WHERE score_phase = 'half_time' AND match_id = ANY(%s)",
                                         ([i for p in planned for i in p[:2]],)).fetchall()}
    touched = set()
    try:
        _execute_match_merges(conn, calc, planned, halves, touched, set(), set(), {"agg_rows_deleted": 0}, allow_loser_forecasts=True)
    finally:
        _rollback_unmerged_copied_forecasts(calc, logs, elevens, touched, core_conn=conn)
    left = {i for (i,) in conn.execute("SELECT id FROM core.matches WHERE id = ANY(%s)", ([p[0] for p in planned],)).fetchall()}
    for gone, stays, season, *_ in played:
        if gone in left:
            continue
        leave_unnamed_players(conn, calc, gone, stays, season)
    return left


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
        if not dry_run:
            _drain_fixture_agg_pending(conn, calc, {"agg_rows_deleted": 0})
        plan, unsure = _plan(conn)
        by_league = defaultdict(list)
        for pair in plan:
            by_league[pair[1].edition].append(pair)
        names = dict(conn.execute("""SELECT cs.id, c.name || ' ' || cs.native_label FROM core.competition_seasons cs JOIN core.competitions c ON c.id = cs.competition_id
                                     WHERE cs.id = ANY(%s)""", (sorted({*by_league, *(gone.edition for (_, gone, _), _ in unsure)}),)).fetchall())
        held, too_many = [], len(plan) > (AT_MOST if at_most is None else at_most)
        for edition in () if dry_run or too_many else sorted(by_league):
            pairs, why = by_league[edition], None
            try:
                left = _merge(conn, calc, pairs)
            except psycopg.Error as error:
                left, why = {gone.id for _, gone, _ in pairs}, type(error).__name__
            held += [_said(names, pair) | {"why": why or _why(conn, pair[1].id, pair[2].id)} for pair in pairs if pair[1].id in left]
        return {
            "status": "too_many" if too_many else "ok", "dry_run": dry_run, "found": len(plan), "merged": 0 if dry_run or too_many else len(plan) - len(held), "held": held,
            "leagues": dict(sorted(Counter(names.get(gone.edition) for _, gone, _ in plan).items())),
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
        if done["status"] == "too_many":
            result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
    except Exception as error:
        print(json.dumps({"event": "fixture_doubles_error", "error_code": type(error).__name__.upper()[:60], "detail": str(error)[:300]}), flush=True)
        result["errors"] = result.get("errors", 0) + 1
        result["status"] = "partial"
