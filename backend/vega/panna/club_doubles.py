"""A club stored under two records is one club (docs/audits/2026-12-27/FAILURE_MODES_CLUB_TWO_RECORDS.md).

PitchAPI gives some clubs one key in their league and another in Europe; an archive writes a club's name its own way. Each record
then has its own row of the same match, and the table counts both. The proof is the matches: a club plays once a day. Every night,
after Opta's import and before the matches held twice, `identity_cli.rotate_team_key` joins the two records and their matches in
one transaction; this module says which records are one club."""

from collections import defaultdict
import json

import psycopg

from . import fixture_doubles
from .identity_cli import rotate_team_key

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
    one, played, out = {gone: stays for gone, stays in ordered}, _played(conn, clubs), []
    for gone, stays in ordered:
        sides = [{day: {(one.get(opponent, opponent), at_home) for _, opponent, at_home, _ in games} for day, games in played[club].items()} for club in (gone, stays)]
        meet = any(opponent == stays for games in played[gone].values() for _, opponent, _, _ in games)
        if meet or any(sides[0][day] != sides[1][day] for day in sides[0].keys() & sides[1].keys()):
            continue  # CD-2: two clubs
        out.append((gone, stays, {frozenset((mine[0], other[0])) for day in sides[0].keys() & sides[1].keys() for mine in played[gone][day] for other in played[stays][day]}))
    return out


def settle_club_doubles(conn, calc_conn=None, *, dry_run=False, at_most=None):
    """Join the records that are one club, with their matches. `held`: the pairs refused, and why; each is left whole. More than
    `at_most` pairs: `too_many`, nothing is written. A second run writes nothing. `matches`: the rows that leave."""
    calc = calc_conn or conn
    found, joined, held, matches = find_club_doubles(conn), [], [], 0
    names = dict(conn.execute("SELECT id, name FROM core.teams WHERE id = ANY(%s)", (sorted({club for pair in found for club in pair[:2]}),)).fetchall())
    said = [{"gone": gone, "stays": stays, "was": names[gone], "is": names[stays], "matches": len(rows)} for gone, stays, rows in found]
    if dry_run:
        matches = len({row for *_, rows in found for row in rows})  # two clubs in the same case share their own matches
    too_many = len(found) > (AT_MOST if at_most is None else at_most)
    for pair in () if too_many else said:
        try:
            done = rotate_team_key(conn, canon_id=pair["stays"], dup_id=pair["gone"], promote_dup_key=False, two_sources=True, allow_loser_forecasts=True,
                                   calc_conn=calc_conn, dry_run=dry_run)
        except (ValueError, RuntimeError, psycopg.Error) as error:
            held.append(pair | {"why": f"{type(error).__name__}: {error}"[:300]})
            continue
        if done["status"] == "locked":
            return {"status": "locked", "dry_run": dry_run, "found": len(found), "joined": len(joined), "matches": matches, "held": held, "pairs": said}
        if done.get("overlapping_fixtures_blocked"):
            held.append(pair | {"why": next(r["blocked_reason"] for r in done["overlapping_sample"] if r["blocked_reason"])})
        elif not dry_run:
            joined.append(pair)
            matches += done["overlapping_fixtures_merged"]
            for gone, stays, season in done["merged_pairs"]:
                fixture_doubles.leave_unnamed_players(conn, calc, gone, stays, season)
    return {"status": "too_many" if too_many else "ok", "dry_run": dry_run, "found": len(found), "joined": len(joined), "matches": matches, "held": held, "pairs": said}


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
        result["club_doubles"] = {k: done[k] for k in ("status", "found", "joined", "matches")} | {"held": len(done["held"])}
        if done["status"] == "too_many":
            result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
    except Exception as error:
        print(json.dumps({"event": "club_doubles_error", "error_code": type(error).__name__.upper()[:60], "detail": str(error)[:300]}), flush=True)
        result["errors"], result["status"] = result.get("errors", 0) + 1, "partial"
