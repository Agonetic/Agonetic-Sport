"""A club stored under two records is one club (docs/audits/2026-12-27/FAILURE_MODES_CLUB_TWO_RECORDS.md).

PitchAPI gives some clubs one key in their league and another in Europe; an archive writes a club's name its own way. Each record
then has its own row of the same match, and the table counts both. The proof is the matches: a club plays once a day. Every night,
after Opta's import and before the matches held twice, `identity_cli.rotate_team_key` joins the two records and their matches in
one transaction; this module says which records are one club, and asks again for a past table that still counts the rows that left."""

from collections import defaultdict, deque
import json

import psycopg

from ..calculator import LEAGUE_ROUND, COUNTS, playoffs_in, queue_edition, undercounted_tables, weeks
from . import fixture_doubles
from .identity_cli import rotate_dependent_clubs, rotate_team_key

DAYS = 3  # on which both records have the same match, in one edition (CD-1): the records of two clubs share one at most
AT_MOST = 10  # clubs joined in one run (CD-11): six the first time

_SHARED = """
WITH told AS (
  SELECT m.competition_season_id AS edition, m.match_date AS day, m.home_team_id AS home, m.away_team_id AS away, m.home_score AS h, m.away_score AS a
  FROM core.matches m JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
  WHERE m.season_id = %s AND m.status IN ('finished', 'awarded') AND m.match_date IS NOT NULL AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
    AND m.home_team_id IS NOT NULL AND m.away_team_id IS NOT NULL
)
SELECT one, other FROM (
  SELECT x.edition, x.day, x.home AS one, y.home AS other FROM told x JOIN told y USING (edition, day, away, h, a) WHERE x.home < y.home
  UNION ALL
  SELECT x.edition, x.day, x.away, y.away FROM told x JOIN told y USING (edition, day, home, h, a) WHERE x.away < y.away
) s GROUP BY edition, one, other HAVING count(DISTINCT day) >= %s"""

# A club joined to another counts as the one that stays. The rows the table counts are the calculator's (calculator.COUNTS). `leaving`:
# the rows a stored table can hold and the present one does not, those gone for their double and those that are no league match.
_LATE = f"""
WITH mixed AS (
  SELECT DISTINCT r.competition_season_id AS edition FROM core.rounds r JOIN core.competition_seasons cs ON cs.id = r.competition_season_id
  WHERE cs.season_id >= 2021 AND cs.archive_key IS NULL AND cs.cup_key IS NULL AND NOT ({LEAGUE_ROUND})
  UNION SELECT competition_season_id FROM core.matches WHERE id = ANY(%(playoffs)s)
), {weeks("IN (SELECT edition FROM mixed)")}, leaving AS (
  SELECT m.competition_season_id AS edition, m.home_team_id, m.away_team_id FROM core.match_redirects d
  JOIN core.matches m ON m.id = d.match_id LEFT JOIN core.rounds r ON r.id=m.round_id
  WHERE m.season_id >= 2021 AND m.status IN ('finished','awarded') AND {COUNTS}
    AND d.retired_result = jsonb_build_array(m.competition_season_id, m.season_id, m.match_date, m.home_team_id, m.away_team_id,
                                              m.status, m.home_score, m.away_score, m.round_id, r.stage, r.name)
  UNION ALL
  SELECT m.competition_season_id, m.home_team_id, m.away_team_id FROM core.matches m LEFT JOIN core.rounds r ON r.id = m.round_id
  WHERE m.competition_season_id IN (SELECT edition FROM mixed) AND m.status IN ('finished', 'awarded') AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
    AND coalesce(r.stage, 'regular') IN ('regular', 'group') AND NOT ({COUNTS})
), gone AS (
  SELECT l.edition, x.club, count(*) AS n FROM leaving l CROSS JOIN LATERAL (VALUES (l.home_team_id), (l.away_team_id)) x(club) GROUP BY 1, 2
), editions AS (
  SELECT cs.id FROM core.competition_seasons cs WHERE cs.archive_key IS NULL AND cs.cup_key IS NULL AND cs.id IN (SELECT edition FROM gone)
), counted AS (
  SELECT m.competition_season_id AS edition, x.club, count(*) AS n
  FROM core.matches m LEFT JOIN core.rounds r ON r.id = m.round_id CROSS JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) x(club)
  WHERE m.competition_season_id IN (SELECT id FROM editions) AND m.status IN ('finished', 'awarded') AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
    AND {COUNTS} GROUP BY 1, 2
), stored AS (
  SELECT s.competition_season_id AS edition, coalesce(t.merged_into, t.id) AS club, sum(s.played) AS n
  FROM agg.standings s JOIN core.teams t ON t.id = s.team_id WHERE s.competition_season_id IN (SELECT id FROM editions) GROUP BY 1, 2
)
SELECT s.edition, c.name || ' ' || cs.native_label, sum(s.n - coalesce(k.n, 0))::integer
FROM stored s LEFT JOIN counted k USING (edition, club) LEFT JOIN gone g USING (edition, club)
JOIN core.competition_seasons cs ON cs.id = s.edition JOIN core.competitions c ON c.id = cs.competition_id
GROUP BY s.edition, c.name, cs.native_label
HAVING bool_or(s.n > coalesce(k.n, 0)) AND bool_and(s.n - coalesce(k.n, 0) <= coalesce(g.n, 0)) ORDER BY s.edition"""


def tables_late(calc):
    """CD-13, NR-8, PO-16: the tables that still count rows that left for their double or that are no league match, and nothing else: no club has
    more matches there than those rows explain. An older table can hold clubs whose matches the base no longer has: that one is left as it is."""
    complete = {}
    excluded = playoffs_in(calc, complete=complete)
    late = [{"edition": edition, "league": league, "too_many": too_many}
            for edition, league, too_many in calc.execute(_LATE, {"playoffs": excluded}).fetchall()]
    return late + undercounted_tables(calc, complete)


def _played(conn, clubs):
    """{club: {day: [(match, opponent, at home, score)]}} of the results the site shows."""
    out = defaultdict(lambda: defaultdict(list))
    for match, day, home, away, h, a in conn.execute(
            """SELECT m.id, m.match_date, m.home_team_id, m.away_team_id, m.home_score, m.away_score
               FROM core.matches m JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
               WHERE (m.home_team_id = ANY(%s) OR m.away_team_id = ANY(%s)) AND m.status IN ('finished', 'awarded') AND m.match_date IS NOT NULL
                 AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL ORDER BY m.id""", (clubs, clubs)).fetchall():
        for club, opponent, at_home in ((home, away, True), (away, home, False)):
            out[club][day].append((match, opponent, at_home, (h, a)))
    return out


def find_club_doubles(conn):
    """[(record to leave, record that stays, the two rows of each match both have)]. The record that stays is PitchAPI's; of two, the
    one with more matches (CD-3)."""
    pairs = {pair for (season,) in conn.execute("SELECT DISTINCT season_id FROM core.competition_seasons WHERE season_id >= 2021 ORDER BY 1").fetchall()
             for pair in conn.execute(_SHARED, (season, DAYS)).fetchall()}
    if not pairs:
        return []
    clubs = sorted({club for pair in pairs for club in pair})
    keyed = {club for (club,) in conn.execute(
        "SELECT entity_id FROM core.provider_ids WHERE entity_type = 'team' AND provider = 'pitchapi' AND is_current AND entity_id = ANY(%s)", (clubs,)).fetchall()}
    many = dict(conn.execute("""SELECT t.club, count(*) FROM core.matches m CROSS JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) t(club)
                                WHERE (m.home_team_id = ANY(%s) OR m.away_team_id = ANY(%s)) AND t.club = ANY(%s) GROUP BY 1""", (clubs, clubs, clubs)).fetchall())
    ordered = [tuple(sorted(pair, key=lambda club: (club in keyed, many.get(club, 0), -club))) for pair in sorted(pairs)]
    # An opponent may have two records too (CD-6): the two rows of their own match name four.
    played = _played(conn, clubs)
    while True:
        one, out = dict(ordered), []
        for gone, stays in ordered:
            sides = [{day: {(one.get(opponent, opponent), at_home) for _, opponent, at_home, _ in games}
                      for day, games in played[club].items()} for club in (gone, stays)]
            meet = any(opponent == stays for games in played[gone].values() for _, opponent, _, _ in games)
            shared = sides[0].keys() & sides[1].keys()
            if meet or any(sides[0][day] != sides[1][day] for day in shared):
                continue  # CD-2: two clubs
            out.append((gone, stays, {frozenset((mine[0], other[0])) for day in shared
                                      for mine in played[gone][day] for other in played[stays][day]}))
        if len(out) == len(ordered):
            return out
        # A refused opponent no longer explains two different games on one day.
        ordered = [(gone, stays) for gone, stays, _ in out]


def _club_groups(found, said):
    """Pairs sharing a duplicate fixture depend on each other, including chains of opponents."""
    groups = []
    for i, (_, _, matches) in enumerate(found):
        shared, members = set(matches), [i]
        separate = []
        for games, indices in groups:
            if shared.isdisjoint(games):
                separate.append((games, indices))
            else:
                shared.update(games)
                members.extend(indices)
        groups = [*separate, (shared, members)]
    return [[said[i] for i in sorted(indices)] for _, indices in sorted(groups, key=lambda group: min(group[1]))]


def settle_club_doubles(conn, calc_conn=None, *, dry_run=False, at_most=None):
    """Join the records that are one club, with their matches. `held`: the pairs refused, and why; each is left whole. More than
    `at_most` pairs: `too_many`, nothing is written. A second run writes nothing. `matches`: the rows that leave. `tables`: those asked
    for again (CD-9, CD-13), whatever became of the request made when their rows left."""
    calc = calc_conn or conn
    found, joined, held, matches = find_club_doubles(conn), [], [], 0
    names = dict(conn.execute("SELECT id, name FROM core.teams WHERE id = ANY(%s)", (sorted({club for pair in found for club in pair[:2]}),)).fetchall())
    said = [{"gone": gone, "stays": stays, "was": names[gone], "is": names[stays], "matches": len(rows)} for gone, stays, rows in found]
    too_many = len(found) > (AT_MOST if at_most is None else at_most)
    status = "too_many" if too_many else "ok"
    projected = {}
    pending = [] if dry_run or too_many else conn.execute(
        "SELECT retired, survivor FROM ops.club_merge_cleanup ORDER BY retired"
    ).fetchall()
    work = deque(([{"gone": retired, "stays": survivor}], True) for retired, survivor in pending)
    if not too_many:
        work.extend((group, False) for group in _club_groups(found, said))
    while work:
        group, resume = work.popleft()
        if len(group) > 1:
            try:
                outcome, plans = rotate_dependent_clubs(
                    conn, calc, [(p["gone"], p["stays"]) for p in group], dry_run=dry_run,
                )
            except (ValueError, RuntimeError, psycopg.Error) as error:
                if isinstance(error, psycopg.Error):
                    status = "incomplete"
                held.extend(p | {"why": f"{type(error).__name__}: {error}"[:300]} for p in group)
                continue
            if outcome != "ok":
                status = outcome
                if status == "incomplete":
                    held.extend(p | {"why": "CLEANUP_PENDING"} for p in group)
                break
            for member, fixtures in zip(group, plans, strict=True):
                member["matches"] = len(fixtures)
                matches += len(fixtures)
            if not dry_run:
                joined.extend(group)
                # Resume each committed receipt through the ordinary retry path.
                work.extendleft(([p], True) for p in reversed(group))
            continue
        pair, = group
        try:
            done = rotate_team_key(conn, canon_id=pair["stays"], dup_id=pair["gone"], promote_dup_key=False, two_sources=True,
                                   allow_loser_forecasts=True, calc_conn=calc_conn, dry_run=dry_run, projected_teams=projected)
            if done["status"] == "locked":
                status = "locked"
                break
            if done.get("overlapping_fixtures_blocked"):
                held.append(pair | {"why": done["first_blocking_reason"]})
                continue
            if dry_run:
                pair["matches"] = done["overlapping_fixtures_found"]
                matches += pair["matches"]
                projected[pair["gone"]] = pair["stays"]
                continue
            if done.get("merged_pairs") is not None:
                pair["matches"] = done["overlapping_fixtures_merged"]
                joined.append(pair)
                matches += pair["matches"]
            if done["status"] == "incomplete":
                status = "incomplete"
                held.append(pair | {"why": "CLEANUP_PENDING", "remaining": done.get("residual_agg_tables", [])})
                if not resume and "merged_pairs" not in done:
                    break
                continue
            # A concurrent rotation may have committed after the initial scan.
            # Consume its actual fixtures atomically with the match reviews.
            with conn.transaction():
                receipt = conn.execute("DELETE FROM ops.club_merge_cleanup WHERE retired=%s AND survivor=%s RETURNING fixtures",
                                       (pair["gone"], pair["stays"])).fetchone()
                if receipt:
                    for gone, stays, season in receipt[0]:
                        fixture_doubles.leave_unnamed_players(conn, calc, gone, stays, season)
        except (ValueError, RuntimeError, psycopg.Error) as error:
            # An exception after commit must still report the joined club.
            committed = conn.execute("SELECT fixtures FROM ops.club_merge_cleanup WHERE retired=%s AND survivor=%s",
                                     (pair["gone"], pair["stays"])).fetchone()
            if committed or isinstance(error, psycopg.Error):
                status = "incomplete"
            if committed and not resume and pair not in joined:
                joined.append(pair)
                matches += len(committed[0])
            held.append(pair | {"why": f"{type(error).__name__}: {error}"[:300]})
    tables = [] if too_many or status == "locked" else tables_late(calc)
    if not dry_run:
        for table in tables:
            queue_edition(conn, table["edition"])
    return {"status": status, "dry_run": dry_run, "found": len(found), "joined": len(joined), "matches": matches, "held": held, "pairs": said, "tables": tables}


def after_import(conn, calc_conn, result):
    """CD-10: the import is over. What fails here is counted; what it wrote stays."""
    if fixture_doubles.switched_off():
        result["club_doubles"] = {"status": "off"}
        return
    try:
        if not fixture_doubles._can_delete_agg(calc_conn or conn, require_grade_write=True):
            result["club_doubles"] = {"status": "no_calculator_access"}
            return
        done = settle_club_doubles(conn, calc_conn)
        print(json.dumps({"event": "club_doubles", **done}, default=str), flush=True)
        result["club_doubles"] = {k: done[k] for k in ("status", "found", "joined", "matches")} | {"held": len(done["held"]), "tables": len(done["tables"])}
        if done["status"] in ("too_many", "incomplete"):
            result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
    except Exception as error:
        print(json.dumps({"event": "club_doubles_error", "error_code": type(error).__name__.upper()[:60], "detail": str(error)[:300]}), flush=True)
        result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
