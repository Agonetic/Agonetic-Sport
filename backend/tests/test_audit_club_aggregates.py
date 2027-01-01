"""Calculation audit of 16 Nov 2026 (VI-23), batches B6 (SQL law) and B10, on a real local
PostgreSQL. Written before the corrections (docs/calculs/09-audit-2026-11/FAILURE_MODES.md
§7.4 and §11). B7's proposed tests are an owner handoff, kept out of the runnable suites
(FAILURE_MODES.md §8).

Each class migrates the dedicated local agg DB, writes its own league, runs the real calculator
(and the club cohort's percentiles for B10) and reads what the API and the cohorts read. The
schemas are dropped at the end, so test_calculator.py still finds the DB empty.
"""

import json
import math
import os
import re
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from audit_base import open_audit_database

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    import psycopg
except ImportError:
    psycopg = None
DSN = os.environ.get("VEGA_V2_AGG_TEST_DSN")
FIXTURES = Path(__file__).resolve().parent / "fixtures"

if DSN and psycopg:
    from vega import models, preview_insights
    from vega.calculator import refresh_competition_season
    from vega.store import Store


def _connect(add_cleanup):
    db = open_audit_database(DSN, "agg", add_cleanup)
    with db.transaction():
        Store(db).season("2025/2026")
    db.execute("INSERT INTO core.countries(code) VALUES ('FRA') ON CONFLICT DO NOTHING")
    db.execute("INSERT INTO core.competitions(id,name,kind,country_code) VALUES(1,'League','league','FRA')")
    db.execute("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(1,1,2025,'2025/2026')")
    return db


def law(a, b, n=200):
    """Independent reference of the expected-points law (FAILURE_MODES §7.4): floor 0.01,
    log-space Poisson probabilities, 200 goals a side, every outcome summed."""
    a, b = max(a, 0.01), max(b, 0.01)
    pmf = lambda l: [math.exp(-l + k * math.log(l) - math.lgamma(k + 1)) for k in range(n)]
    pa, pb = pmf(a), pmf(b)
    win = math.fsum(pa[i] * pb[j] for i in range(n) for j in range(i))
    draw = math.fsum(pa[i] * pb[i] for i in range(n))
    loss = math.fsum(pa[i] * pb[j] for i in range(n) for j in range(i + 1, n))
    return win, draw, loss, 3 * win + draw


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class ExpectedPointsLawTest(unittest.TestCase):
    """FM-B6 xPts (audit 10): the SQL law behind api.match_xpts and the calculator's xPts."""

    # (home xG, away xG): one match each, between two clubs of their own.
    PAIRS = [(6.0, 6.0), (0.0, 0.0), (1.0, 1.0), (6.0, 1.0), (8.0, 1.0), (1.8, 0.9), (-0.5, 1.0), (float("nan"), 1.0)]

    @classmethod
    def setUpClass(cls):
        cls.db = _connect(cls.addClassCleanup)
        x = cls.db.execute
        for i, (home, away) in enumerate(cls.PAIRS, 1):
            x("INSERT INTO core.teams(id,name) VALUES(%s,%s),(%s,%s)", (100 + 2 * i, f"H{i}", 101 + 2 * i, f"A{i}"))
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
                 VALUES(%s,1,2025,'pitchapi','finished',%s,%s,1,1,%s)""", (i, 100 + 2 * i, 101 + 2 * i, date(2025, 9, 1) + timedelta(days=i)))
            for team, xg in ((100 + 2 * i, home), (101 + 2 * i, away)):
                x("INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg) VALUES(2025,%s,%s,'all',%s)", (i, team, xg))
        refresh_competition_season(cls.db, 1)

    def test_2_the_law_matches_the_reference_and_its_floor(self):
        rows = self.db.execute("""
            SELECT match_id, team_id, p_win, p_draw, p_loss, xpts
              FROM api.match_xpts WHERE season_id=2025
        """).fetchall()
        self.assertEqual(len(rows), 2 * len(self.PAIRS))
        odds = {(match, team): values for match, team, *values in rows}
        for i, (home, away) in enumerate(self.PAIRS, 1):
            got = odds[i, 100 + 2 * i]
            if not (home >= 0 and away >= 0):  # negative or NaN
                self.assertEqual(got, [None] * 4, (home, away))
                continue
            reference = (0.0, 1.0, 0.0, 1.0) if home == away == 0 else law(home, away)
            for name, value, want in zip(("win", "draw", "loss", "xpts"), got, reference):
                self.assertAlmostEqual(value, want, delta=2e-6, msg=f"{home} v {away} {name}")
        # A ten-goal truncation breaks symmetry and completeness at 6 v 6 (audit 10).
        win, draw, loss, xpts = odds[1, 102]
        self.assertAlmostEqual(win, loss, delta=1e-6)
        self.assertAlmostEqual(win + draw + loss, 1, delta=1e-6)
        self.assertAlmostEqual(odds[1, 103][3], xpts, delta=1e-6)
        self.assertGreater(odds[5, 110][3], odds[4, 108][3])

    def test_4_the_calculator_reads_the_same_law(self):
        rows = self.db.execute(
            "SELECT team_id, xpts, xpts_matches FROM agg.team_season_stats WHERE team_id IN (102,104) ORDER BY team_id"
        ).fetchall()
        self.assertEqual([(team, n) for team, _, n in rows], [(102, 1), (104, 1)])
        self.assertAlmostEqual(rows[0][1], 1.441786889393, delta=2e-6)
        self.assertAlmostEqual(rows[1][1], 1.0, delta=2e-6)

    def test_6_the_view_calls_the_law_once_per_row(self):
        # FAILURE_MODES §14.6 (stage 5): `(SELECT (agg.match_xpts_v3(...)).*)` must call the law once per
        # row, not once per output column. Counted in this transaction (track_functions), with the view's columns.
        with self.db.transaction():
            self.db.execute("SET LOCAL track_functions = 'pl'")
            rows = self.db.execute("SELECT * FROM api.match_xpts").fetchall()
            calls = self.db.execute(
                "SELECT pg_stat_get_xact_function_calls('agg.match_xpts_v3(smallint, integer, integer, integer, double precision, double precision)'::regprocedure)").fetchone()[0]
        self.assertEqual(len(rows), 2 * len(self.PAIRS))
        self.assertEqual(calls, len(rows), "calls of agg.match_xpts_v3 for the view's rows")
        columns = self.db.execute("""SELECT column_name, data_type FROM information_schema.columns
                                     WHERE table_schema='api' AND table_name='match_xpts' ORDER BY ordinal_position""").fetchall()
        self.assertEqual(columns, [("season_id", "smallint"), ("match_id", "integer"), ("team_id", "integer"), ("opponent_id", "integer"),
                                   ("xg", "real"), ("xg_against", "real"), ("p_win", "real"), ("p_draw", "real"), ("p_loss", "real"),
                                   ("xpts", "real")])

    def test_5_the_domain_ends_at_100_xg_a_side(self):
        # Astra/xhigh interim review (P2): 100 is computed; beyond it there is no law, without an
        # error (exp(-750) underflows, SQLSTATE 22003) and without a silent clamp.
        got = self.db.execute("SELECT (agg.xpts_v2(100, 1)).*").fetchone()
        for name, value, want in zip(("win", "draw", "loss", "xpts"), got, law(100.0, 1.0)):
            self.assertAlmostEqual(value, want, delta=2e-6, msg=f"100 v 1 {name}")
        wrong = []
        for a, b in ((100.5, 1.0), (750.0, 1.0), (1.0, 750.0), (1e300, 1.0), (1.0, 1.7976931348623157e308)):
            try:
                row = self.db.execute("SELECT (agg.xpts_v2(%s, %s)).*", (a, b)).fetchone()
            except psycopg.Error as error:
                wrong.append(f"{a} v {b}: {type(error).__name__}")
                continue
            if row != (None, None, None, None):
                wrong.append(f"{a} v {b}: {row}")
        self.assertEqual(wrong, [])

    def test_7_api_match_xpts_readable_under_vega_read_with_shots(self):
        # Migration 222: agg.match_xpts_v3 must be SECURITY DEFINER so api.match_xpts succeeds
        # under vega_read (which has no SELECT on core.shots) without SQLSTATE 42501.
        with self.db.transaction(force_rollback=True):
            self.db.execute(
                """INSERT INTO core.shots(season_id, match_id, shot_no, team_id, outcome, situation, xg, minute, minute_added)
                   VALUES (2025, 1, 1, 102, 'goal', 'regular_play', 0.40, 12, 0),
                          (2025, 1, 2, 103, 'saved', 'regular_play', 0.20, 44, 0)
                   ON CONFLICT DO NOTHING"""
            )
            self.db.execute("SET LOCAL ROLE vega_read")
            row = self.db.execute(
                "SELECT p_win, p_draw, p_loss, xpts FROM api.match_xpts WHERE season_id=2025 AND match_id=1 AND team_id=102"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertIsNotNone(row[3])
        # Shot-by-shot (0.40 vs 0.20): win=0.32, draw=0.56, loss=0.12 -> xPts=1.52
        self.assertAlmostEqual(row[0], 0.32, delta=1e-4)
        self.assertAlmostEqual(row[1], 0.56, delta=1e-4)
        self.assertAlmostEqual(row[2], 0.12, delta=1e-4)
        self.assertAlmostEqual(row[3], 1.52, delta=1e-4)


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class PreviewPositionsTest(unittest.TestCase):
    """Use one attempt for each side so the site and the calculator see the same exact chances."""

    GAMES = [(1, 2, .6, .4), (3, 4, .1, .2), (1, 3, .1, .5), (2, 4, .8, .15),
             (1, 4, .55, .1), (2, 3, .7, .2), (2, 1, .4, .6), (4, 3, .3, .2)]

    @classmethod
    def setUpClass(cls):
        cls.db = _connect(cls.addClassCleanup)
        x = cls.db.execute
        x("INSERT INTO core.teams(id, name) SELECT i, 'Team ' || i FROM generate_series(1,4) i")
        for match, (home, away, a, b) in enumerate(cls.GAMES, 1):
            x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status,
                     home_team_id, away_team_id, home_score, away_score, match_date)
                 VALUES (%s,1,2025,'pitchapi','finished',%s,%s,0,0,%s)""",
              (match, home, away, date(2025, 9, 1) + timedelta(days=match)))
            for n, (team, chance) in enumerate(((home, a), (away, b)), 1):
                x("""INSERT INTO core.team_match_stats(season_id, match_id, team_id, period, xg)
                     VALUES (2025,%s,%s,'all',%s)""", (match, team, chance))
                x("""INSERT INTO core.shots(season_id, match_id, shot_no, team_id, outcome, situation, xg, minute)
                     VALUES (2025,%s,%s,%s,'saved','regular_play',%s,%s)""", (match, n, team, chance, n))
        refresh_competition_season(cls.db, 1)

    def preview(self, match=1):
        with self.db.transaction():
            self.db.execute("SET LOCAL ROLE vega_read")
            bundle = self.db.execute("SELECT api.match_preview_bundle(%s)", (match,)).fetchone()[0]
            self.db.execute("RESET ROLE")
        return bundle["xpos"]

    def ranking(self, filename=None):
        source = ((ROOT / "sql" / filename).read_text() if filename else
                  self.db.execute("SELECT pg_get_functiondef('api.match_preview_bundle(integer)'::regprocedure)").fetchone()[0])
        query = source[source.index("WITH league_xpts AS"):source.index("INTO v_xpos;")]
        for key, value in {"v_cs_id": "1", "v_season_id": "2025::smallint", "v_home_id": "1", "v_away_id": "2"}.items():
            query = query.replace(key, value)
        return query

    def test_complete_table_matches_previous_read_without_fetching_match_facts(self):
        current = self.ranking()
        previous = self.ranking("295_preview_xpts_coverage.sql")
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("SET LOCAL work_mem='4MB'")
            marks = "SELECT team_id,xmin,updated_at FROM agg.team_season_stats WHERE season_id=2025 ORDER BY team_id"
            initial = x(marks).fetchall()
            self.assertEqual(len(initial), 4)
            self.assertEqual(x(current).fetchone()[0], self.preview())
            for old in (previous, self.ranking("278_preview_provider_sides.sql")):
                for a, b in ((old, current), (current, old)):
                    self.assertEqual(x(f"({a}) EXCEPT ALL ({b})").fetchall(), [])
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + current).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            self.assertLess(plan["Shared Hit Blocks"] + plan["Shared Read Blocks"], 500)
            for node in _walk_plan(plan):
                if node["Actual Loops"] and "Relation Name" in node:
                    self.assertIn(node["Relation Name"], {"team_season_stats", "standings", "standings_official",
                                                         "teams", "competition_zones"})
                    self.assertLess((node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"], 50)
            self.assertEqual(x(marks).fetchall(), initial)

    def test_incomplete_coverage_changes_the_league_denominator(self):
        with self.db.transaction(force_rollback=True):
            def places():
                ranking = self.preview()["by_team"]
                return [ranking[f"t_v{i:07}"] for i in range(1, 5)]

            self.assertEqual(places(), [2, 1, 3, 4])
            self.db.execute("UPDATE core.team_match_stats SET xg=NULL WHERE season_id=2025 AND match_id=3")
            refresh_competition_season(self.db, 1)
            sides = self.preview()["sides"]
            for side, expected, covered in [("home", 5.065, 3), ("away", 6.310, 4)]:
                self.assertAlmostEqual(sides[side]["xpts"], expected, places=5)
                self.assertEqual(sides[side]["xpts_matches"], covered)
            self.assertEqual(places(), [1, 2, 4, 3])
            refresh_competition_season(self.db, 1)
            self.assertEqual(places(), [1, 2, 4, 3])

    def test_published_win_draw_loss_totals_match_all_measured_games_and_survive_refresh(self):
        with self.db.transaction(force_rollback=True):
            x = self.db.execute
            # Include a known shotless draw, a game without measurements and
            # one where rounding the season instead of each game changes it.
            x("UPDATE core.team_match_stats SET xg=0 WHERE season_id=2025 AND match_id=3")
            x("UPDATE core.shots SET xg=0 WHERE season_id=2025 AND match_id=3")
            x("UPDATE core.team_match_stats SET xg=NULL WHERE season_id=2025 AND match_id=4")
            x("UPDATE core.shots SET xg=CASE WHEN team_id=1 THEN .172 ELSE .095 END WHERE season_id=2025 AND match_id=1")
            expected = """SELECT o.team_id, sum(round(o.p_win::numeric,4))::real,
                                 sum(round(o.p_draw::numeric,4))::real, sum(round(o.p_loss::numeric,4))::real
                          FROM api.match_xpts o JOIN core.matches m ON m.season_id=o.season_id AND m.id=o.match_id
                          WHERE o.season_id=2025 AND m.competition_season_id=1 AND m.status='finished' GROUP BY o.team_id"""
            saved = """SELECT team_id, xw_total, xd_total, xl_total FROM agg.team_season_stats
                       WHERE season_id=2025 AND competition_season_id=1"""
            marks = """SELECT team_id,xmin,updated_at FROM agg.team_season_stats
                       WHERE season_id=2025 AND competition_season_id=1 ORDER BY team_id"""
            refresh_competition_season(self.db, 1)
            self.assertEqual(len(x(expected).fetchall()), 4)
            for a, b in ((expected, saved), (saved, expected)):
                self.assertEqual(x(f"({a}) EXCEPT ALL ({b})").fetchall(), [])
            before = x(marks).fetchall()
            refresh_competition_season(self.db, 1)
            self.assertEqual(x(marks).fetchall(), before)

    def seed_shot_chances(self, *, identical=False):
        for table in ("team_match_stats", "shots"):
            self.db.execute(f"""UPDATE core.{table} SET xg=CASE
                    WHEN match_id=1 THEN CASE WHEN team_id=1 THEN .172 ELSE .095 END
                    WHEN match_id=2 THEN CASE WHEN team_id=3 THEN %s ELSE %s END
                    ELSE .4 END WHERE season_id=2025""", (.172, .095) if identical else (.187, .119))

    def test_close_league_ranks_use_the_probabilities_published_for_each_game(self):
        # Single shots worth .172/.095 and .187/.119 put the second host
        # just ahead on raw odds. The published odds put the first ahead.
        for gap in (False, True):
            with self.subTest(gap=gap), self.db.transaction(force_rollback=True):
                x = self.db.execute
                self.seed_shot_chances()
                if gap:
                    x("UPDATE core.team_match_stats SET xg=NULL WHERE season_id=2025 AND match_id IN (3,4)")
                refresh_competition_season(self.db, 1)
                raw = x("""SELECT team_id FROM agg.team_season_stats
                           WHERE season_id=2025 AND competition_season_id=1 ORDER BY xpts DESC""").fetchall()
                self.assertEqual(raw, [(3,), (1,), (4,), (2,)])
                published = x("""SELECT team_id, sum(3*round(p_win::numeric,4)+round(p_draw::numeric,4)) AS shown
                                 FROM api.match_xpts WHERE season_id=2025 AND p_win IS NOT NULL
                                 GROUP BY team_id ORDER BY shown DESC""").fetchall()
                self.assertEqual([r[0] for r in published], [1, 3, 4, 2])
                self.assertEqual(self.preview()["by_team"], {
                    f"t_v{team:07}": position for position, (team, _) in enumerate(published, 1)
                })

    def test_partial_refresh_does_not_rank_old_and_new_totals_against_one_another(self):
        x = self.db.execute
        for identical in (True, False):
            with self.subTest(identical=identical), self.db.transaction(force_rollback=True):
                self.seed_shot_chances(identical=identical)
                refresh_competition_season(self.db, 1)
                published = self.preview()
                self.assertEqual(published["by_team"], {
                    "t_v0000001": 1, "t_v0000003": 2,
                    "t_v0000002": 3 if identical else 4, "t_v0000004": 4 if identical else 3,
                })
                # Older calculations stored only raw xPts. The first two-club pass must also
                # work when raw points rank the second host *ahead* of the first one.
                x("""UPDATE agg.team_season_stats SET xw_total=NULL, xd_total=NULL, xl_total=NULL
                     WHERE competition_season_id=1""")
                refresh_competition_season(self.db, 1, teams=[3, 4])
                self.assertEqual(self.preview(), published)
                marks = "SELECT team_id,xmin,updated_at FROM agg.team_season_stats WHERE competition_season_id=1 ORDER BY 1"
                before = x(marks).fetchall()
                refresh_competition_season(self.db, 1, teams=[3, 4])
                refresh_competition_season(self.db, 1)
                self.assertEqual(x(marks).fetchall(), before)
                self.assertEqual(self.preview(), published)

    def test_pending_refresh_keeps_a_single_basis_for_all_measured_clubs(self):
        with self.db.transaction(force_rollback=True):
            x = self.db.execute
            self.seed_shot_chances(identical=True)
            refresh_competition_season(self.db, 1)
            published = self.preview()
            # A transition already in progress when the read is upgraded.
            x("""UPDATE agg.team_season_stats SET xw_total=NULL, xd_total=NULL, xl_total=NULL
                 WHERE competition_season_id=1 AND team_id IN (1,2)""")
            self.assertEqual(self.preview(), published)

    def test_a_league_with_two_groups_never_publishes_a_combined_position(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            self.assertTrue(self.preview()["by_team"])
            x("""INSERT INTO core.standings_official(competition_season_id,team_id,group_name,position,played,won,drawn,lost,
                                                     goals_for,goals_against,points,source,as_of)
                 SELECT competition_season_id,team_id,CASE WHEN team_id < 3 THEN 'A' ELSE 'B' END,
                        1 + (team_id - 1) % 2,played,won,drawn,lost,goals_for,goals_against,points,'sportscore',now()
                 FROM agg.standings WHERE competition_season_id=1""")
            self.assertEqual(self.preview(), {"sides": {}, "by_team": {}})

    def test_a_measured_nonshooter_keeps_his_expected_assists_in_both_preview_paths(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status,
                     home_team_id, away_team_id, home_score, away_score, match_date)
                 VALUES (9,1,2025,'pitchapi','finished',1,2,0,0,'2025-08-31')""")
            x("INSERT INTO core.players(id,name) VALUES (101,'Creator'),(102,'Shooter')")
            x("""INSERT INTO agg.player_season_stats(season_id,competition_season_id,team_id,player_id,appearances,starts,minutes)
                 VALUES (2025,1,1,101,2,2,180)""")
            x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,position_id,minutes_played,
                                                       total_shots,touches,xg,xa)
                 VALUES (2025,1,1,101,65,90,1,45,0.8,0.2),(2025,9,1,101,65,90,0,45,null,0.6),
                        (2025,1,1,102,95,90,2,38,0.2,0),(2025,9,1,102,95,90,2,38,0.2,0)""")

            def read():
                bundle = x("SELECT api.match_preview_bundle(7)").fetchone()[0]
                side = [r for r in bundle["defensive_weak_spots"] if r["side"] == "home"]
                player, = [r for r in bundle["players"] if r["side"] == "away"]
                return (round(sum(r["xa"] for r in side), 2), player["vs_xgi_minutes"],
                        round(player["vs_xg"] + player["vs_xa"], 2))

            for shots, xg, xa, wanted in (
                (0, 0, 0.6, (0.8, 180, 1.6)),
                (1, None, 0.6, (0.2, 90, 1.0)),
                (None, None, 0.6, (0.2, 90, 1.0)),
                (0, None, None, (0.2, 90, 1.0)),
                (0, None, 0.6, (0.8, 180, 1.6)),
            ):
                x("""UPDATE core.player_match_stats SET total_shots=%s,xg=%s,xa=%s
                     WHERE season_id=2025 AND match_id=9 AND player_id=101""", (shots, xg, xa))
                x("DELETE FROM agg.team_conceded_by_position WHERE competition_season_id=1")
                with self.subTest(shots=shots, xg=xg, xa=xa, source="fallback"):
                    self.assertEqual(read(), wanted)
                preview_insights.refresh_competition_season(self.db, 1, 2025)
                with self.subTest(shots=shots, xg=xg, xa=xa, source="calculator"):
                    self.assertEqual(read(), wanted)

    def test_upcoming_game_uses_the_served_table_for_deductions_and_conflicts(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("UPDATE core.competition_seasons SET is_current=true WHERE id=1")
            x("UPDATE core.matches SET status='not_started', home_score=NULL, away_score=NULL WHERE id IN (7,8)")
            x("UPDATE core.matches SET home_score=1 WHERE id=1")
            refresh_competition_season(self.db, 1)
            original = self.preview(7)
            x("""INSERT INTO core.standings_official(competition_season_id,team_id,position,played,won,drawn,lost,
                                                     goals_for,goals_against,points,source,as_of)
                 SELECT competition_season_id,team_id,CASE WHEN team_id=1 THEN 4 ELSE position-1 END,
                        played,won,drawn,lost,goals_for,goals_against,
                        points-CASE WHEN team_id=1 THEN 4 ELSE 0 END,'sportscore',now()
                 FROM agg.standings WHERE competition_season_id=1""")
            # Give the planner real edition statistics. A cross-edition scan or
            # evaluating the standings verdict per club must trip the bounds below.
            x("SET LOCAL work_mem='4MB'")
            x("INSERT INTO core.competitions(id,name,kind) SELECT i,'League '||i,'league' FROM generate_series(2,301) i")
            x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label)
                 SELECT i,i,2025,'2025/2026' FROM generate_series(2,301) i""")
            fields = "team_id,position,played,won,drawn,lost,goals_for,goals_against,points"
            for table, extra in (("agg.standings", ""), ("core.standings_official", ",source,as_of")):
                x(f"""INSERT INTO {table}(competition_season_id,{fields}{extra})
                      SELECT i,{fields}{extra} FROM {table} CROSS JOIN generate_series(2,301) i
                      WHERE competition_season_id=1""")
            x("ANALYZE core.matches, core.standings_official, agg.standings, agg.team_season_stats, core.teams, core.competition_zones")
            for conflict in (False, True):
                with self.subTest(conflict=conflict):
                    if conflict:
                        x("UPDATE core.standings_official SET position=1 WHERE competition_season_id=1 AND team_id=1")
                    rows = x("""SELECT id,source,position,points FROM api.standing_rows
                                WHERE competition_season_id=1 ORDER BY id""").fetchall()
                    self.assertEqual(rows[0][1:], ("vega", 1, 5) if conflict else ("sportscore", 4, 1))
                    preview = self.preview(7)  # team 2 hosts team 1
                    self.assertEqual(preview["by_team"], original["by_team"])
                    self.assertEqual([preview["sides"][s]["table_pos"] for s in ("away", "home")],
                                     [row[2] for row in rows[:2]])
                    plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + self.ranking()).fetchone()[0][0]["Plan"]
                    self.assertEqual(plan["Temp Written Blocks"], 0)
                    self.assertLess(plan["Shared Hit Blocks"] + plan["Shared Read Blocks"], 1500)
                    for node in _walk_plan(plan):
                        if node.get("Function Name") == "table_results":
                            self.assertLessEqual(node["Actual Loops"], 1)
                        if node["Actual Loops"] and "Relation Name" in node:
                            self.assertNotRegex(node["Relation Name"], r"_(?:19|20)\d\d$")
                            self.assertLess((node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"], 100)

    def test_identical_one_and_three_game_averages_compare_equal(self):
        with self.db.transaction(force_rollback=True):
            x = self.db.execute
            x("UPDATE core.team_match_stats SET xg=CASE WHEN match_id NOT IN (4,6,7) THEN .1 END WHERE season_id=2025")
            x("UPDATE core.shots SET xg=.1 WHERE season_id=2025")
            refresh_competition_season(self.db, 1)
            rows = x("""SELECT xpts_matches FROM agg.team_season_stats
                        WHERE competition_season_id=1 AND season_id=2025 ORDER BY team_id""").fetchall()
            self.assertEqual(rows, [(3,), (1,), (3,), (3,)])
            # All have exactly 1.09 per appearance, and zero goal difference.
            self.assertEqual(self.preview()["by_team"], {f"t_v{i:07}": i for i in range(1, 5)})

    def test_one_and_three_identical_goal_differences_still_tie(self):
        with self.db.transaction(force_rollback=True):
            x = self.db.execute
            for table in ("team_match_stats", "shots"):
                x(f"""UPDATE core.{table} SET xg=CASE WHEN team_id IN (1,3) THEN .2 ELSE 0 END
                      WHERE season_id=2025""")
            x("UPDATE core.team_match_stats SET xg=NULL WHERE season_id=2025 AND match_id NOT IN (1,2,6,8)")
            refresh_competition_season(self.db, 1)
            rows = x("""SELECT xpts_matches, has_xg_for::numeric, has_xg_against::numeric
                        FROM agg.team_season_stats WHERE competition_season_id=1 AND season_id=2025 ORDER BY team_id""").fetchall()
            self.assertEqual([(n, float(f), float(a)) for n, f, a in rows],
                             [(1, .2, 0), (2, 0, .4), (3, .6, 0), (2, 0, .4)])
            # A and C both earn 1.4 points with a +0.2 balance per match.
            # C's accumulated real-valued 0.6 divided by 3 must not edge out A.
            self.assertEqual(self.preview()["by_team"], {
                "t_v0000001": 1, "t_v0000003": 2, "t_v0000002": 3, "t_v0000004": 4
            })

    def test_one_covered_game_is_eligible_and_ties_use_paired_difference_then_public_id(self):
        with self.db.transaction(force_rollback=True):
            self.db.execute("""UPDATE agg.team_season_stats
                SET xpts=CASE WHEN team_id=1 THEN 1.5 ELSE 6 END, xpts_matches=CASE WHEN team_id=1 THEN 1 ELSE 4 END,
                    xw_total=NULL, xd_total=NULL, xl_total=NULL, -- an older season awaiting refresh
                    has_xg_for=CASE WHEN team_id=1 THEN 1 WHEN team_id=2 THEN 2 ELSE 0 END, has_xg_against=0
                WHERE competition_season_id=1 AND season_id=2025""")
            self.db.execute("""INSERT INTO core.provider_ids(entity_type,entity_id,provider,provider_key)
                              VALUES('team',3,'pitchapi','t_zzzzzz'),('team',4,'pitchapi','t_aaaaaa')""")
            self.assertEqual(self.preview()["by_team"], {"t_v0000001": 1, "t_v0000002": 2, "t_aaaaaa": 3, "t_zzzzzz": 4})

    def test_no_expected_position_without_measurements_or_enough_peers(self):
        with self.db.transaction(force_rollback=True):
            self.db.execute("""UPDATE agg.team_season_stats SET xpts=NULL, xpts_matches=0
                               WHERE competition_season_id=1 AND season_id=2025 AND team_id=1""")
            self.assertEqual(self.preview(), {"sides": {}, "by_team": {}})

    def test_full_coverage_with_games_in_hand_ranks_by_total(self):
        with self.db.transaction(force_rollback=True):
            self.db.execute("""UPDATE agg.team_season_stats SET matches=3, drawn=3, points=3, clean_sheets=3, xpts_matches=3
                               WHERE competition_season_id=1 AND season_id=2025 AND team_id=1""")
            self.assertEqual(self.preview()["sides"]["away"]["xpos"], 1)


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class ServerIndicatorSupportTest(unittest.TestCase):
    """FM-B10.1 to FM-B10.4: the server's club indicators (models._team_values_sql, the
    cohort percentiles VI-22's similarity reads, and api.team_season) on their own supports."""

    TEAMS = (1, 2, 3, 4, 5)

    @classmethod
    def setUpClass(cls):
        cls.db = _connect(cls.addClassCleanup)
        x = cls.db.execute
        x("INSERT INTO core.teams(id,name) SELECT t, 'Club ' || t FROM generate_series(1, 5) t")
        cls.rows = {}  # (match, team) -> the statistics written, for the expected values
        cls.games = []  # (match, home, away, gf, ga)
        matches = [(h, a) for h in cls.TEAMS for a in cls.TEAMS if h != a]
        team_index = {t: 0 for t in cls.TEAMS}
        for idx, (home, away) in enumerate(matches, 1):
            hs, as_ = (home + away + idx) % 3, (home * away + idx) % 2
            if (home, away) == (4, 5):
                hs, as_ = 2, 0  # team 4 scores twice, once by an opponent's own goal
            cls.games.append((idx, home, away, hs, as_))
            day = date(2025, 8, 1) + timedelta(days=idx)
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
                 VALUES(%s,1,2025,'pitchapi','finished',%s,%s,%s,%s,%s)""", (idx, home, away, hs, as_, day))
            events = "unavailable" if (home, away) == (4, 2) else "ok"  # one match of team 4 without events
            # Two of team 3's matches have their complete shot sets (one of them with a penalty);
            # the others have none, whatever their xG and non-penalty xG.
            shots = "ok" if (home, away) in ((3, 1), (3, 4)) else "pending"
            x("INSERT INTO core.match_coverage(season_id,match_id,events,shots) VALUES(2025,%s,%s,%s)", (idx, events, shots))
            possession = 50 + 2 * (home - away)
            for team, own_possession in ((home, possession), (away, 100 - possession)):
                n = team_index[team]
                team_index[team] += 1
                xg = round(0.5 + 0.1 * ((team + idx) % 7), 2)
                stat = {"xg": xg, "npxg": xg, "total_shots": 8 + (team + idx) % 6, "possession_pct": own_possession,
                        "opposition_half_passes": 150 + 10 * ((team * 3 + idx) % 5)}
                if team == 1 and n < 5:
                    stat["possession_pct"] = None  # team 1: possession on three matches of eight
                if team == 3 and (home, away) == (3, 1):
                    stat.update(xg=1.79, npxg=1.0, total_shots=11)  # one penalty among eleven shots
                if team == 3 and (home, away) == (3, 2):
                    stat.update(xg=1.5, npxg=0.8)  # a penalty, but no shot set to count it
                if team == 4 and (home, away) == (4, 5):
                    stat.update(xg=1.0)
                cls.rows[(idx, team)] = stat
            # Team 2's opponents' passes in the opposition half are unknown in two of its matches.
            if 2 in (home, away) and sum(1 for g in cls.games if 2 in g[1:3]) <= 2:
                cls.rows[(idx, away if home == 2 else home)]["opposition_half_passes"] = None
            for team in (home, away):
                stat = cls.rows[(idx, team)]
                x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,npxg,total_shots,possession_pct,opposition_half_passes)
                     VALUES(2025,%s,%s,'all',%s,%s,%s,%s,%s)""",
                  (idx, team, stat["xg"], stat["npxg"], stat["total_shots"], stat["possession_pct"], stat["opposition_half_passes"]))
            if events == "ok":
                cls.goal_events(idx, home, away, hs, as_)
            if shots == "ok":
                # The complete set, reconciled with the team statistics (its shot count) and the
                # score (its goals); team 3's penalty in 3–1 is a miss.
                for team, goals in ((home, hs), (away, as_)):
                    for no in range(cls.rows[(idx, team)]["total_shots"]):
                        penalty = team == 3 and (home, away) == (3, 1) and no == goals
                        x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,period,minute,outcome,situation,is_own_goal)
                             VALUES(2025,%s,%s,%s,'first_half',%s,%s,%s,false)""",
                          (idx, team, (0 if team == home else 100) + no, 5 + no, "goal" if no < goals else "miss",
                           "penalty" if penalty else "regular_play"))
        refresh_competition_season(cls.db, 1)
        with cls.db.transaction():
            cohorts = models.ensure_cohorts(cls.db, 1)
        cls.cohort = cls.db.execute("SELECT id FROM agg.cohorts WHERE key='team:2025:cs:1'").fetchone()[0]
        assert cls.cohort in cohorts
        models.refresh_cohort(cls.db, cls.cohort)
        cls.percentiles = {
            (team, key): (value, covered)
            for team, key, value, covered in cls.db.execute(
                "SELECT team_id, metric_key, value, covered_matches FROM agg.team_percentiles WHERE cohort_id=%s",
                (cls.cohort,),
            )
        }

    @classmethod
    def goal_events(cls, match, home, away, hs, as_):
        """Goal events reproducing the score; 4–5's second goal is team 5's own goal. The event's
        team is the side credited, own goals included, as production stores it (FAILURE_MODES §17.1)."""
        goals = [(10 * (i + 1), "home") for i in range(hs)] + [(10 * (i + 1) + 5, "away") for i in range(as_)]
        score = [0, 0]
        for seq, (minute, side) in enumerate(sorted(goals), 1):
            score[0 if side == "home" else 1] += 1
            own = (home, away) == (4, 5) and seq == 2
            cls.db.execute(
                """INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,period,minute,score_home,score_away,is_own_goal)
                   VALUES(2025,%s,%s,%s,'goal','first_half',%s,%s,%s,%s)""",
                (match, home if side == "home" else away, seq, minute, score[0], score[1], own))

    def matches_of(self, team):
        return [(m, h, a, gf, ga) for m, h, a, gf, ga in self.games if team in (h, a)]

    def test_2_a_ratio_of_two_sides_reads_the_matches_both_know(self):
        # FM-B10.2: field tilt of team 2 over the six matches where both sides' passes are known.
        own = opp = 0
        for m, h, a, _, _ in self.matches_of(2):
            mine, theirs = self.rows[(m, 2)]["opposition_half_passes"], self.rows[(m, a if h == 2 else h)]["opposition_half_passes"]
            if mine is not None and theirs is not None:
                own += mine
                opp += theirs
        value, covered = self.percentiles[2, "field_tilt_pct"]
        # agg.team_percentiles.value is a real (009): the paired ratio to a real's precision, as
        # in test_5 (the baseline's mixed sums give 56.61 for 49.76).
        want = 100 * own / (own + opp)
        self.assertTrue(math.isclose(value, want, rel_tol=1e-6), f"{value} != {want}")
        self.assertEqual(covered, 6)

    def test_3_shot_quality_leaves_penalties_out_of_both_terms(self):
        # FM-B10.3: penalty attempts are counted on complete shot sets only (Astra amendment §1):
        # team 3's 3–1 counts 1.0 npxG on 10 shots, its 3–4 all its shots; its six other matches,
        # without a shot set, are left out even where xG equals npxG.
        npxg = shots = 0
        for m, h, a, _, _ in self.matches_of(3):
            if (h, a) not in ((3, 1), (3, 4)):
                continue
            stat = self.rows[(m, 3)]
            npxg += stat["npxg"]
            shots += stat["total_shots"] - (1 if (h, a) == (3, 1) else 0)
        value, covered = self.percentiles[3, "xg_per_shot"]
        self.assertAlmostEqual(value, npxg / shots, places=6)
        self.assertEqual(covered, 2)

    def test_4_finishing_does_not_credit_an_opponents_own_goal(self):
        # FM-B10.4: team 4's 2–0 over team 5 counts one goal of its own for 1.0 xG; the match
        # whose events are unavailable cannot be classified and is left out.
        residuals = []
        for m, h, a, gf, ga in self.matches_of(4):
            if (h, a) == (4, 2):
                continue
            goals = (gf if h == 4 else ga) - (1 if (h, a) == (4, 5) else 0)
            residuals.append(goals - self.rows[(m, 4)]["xg"])
        value, covered = self.percentiles[4, "finishing_pm"]
        self.assertAlmostEqual(value, sum(residuals) / len(residuals), places=6)
        self.assertEqual(covered, 7)

    def test_5_the_published_season_row_agrees_with_the_cohort(self):
        # BC: api.team_season and the cohort's values are one definition (every indicator, every
        # club). The view divides real sums where the cohort sums in double precision: they agree
        # to the precision of a real.
        from vega.models import TEAM_INDICATORS

        keys = list(TEAM_INDICATORS)
        published = {r[0]: r[1:] for r in self.db.execute(
            f"SELECT team_id, {', '.join(keys)} FROM api.team_season WHERE competition_season_id=1").fetchall()}
        # The same club has different coverage for possession and expected goals.
        self.assertEqual(self.percentiles[1, "possession_pct"][1], 3)
        self.assertEqual(self.percentiles[1, "xg_pm"][1], 8)
        wrong = []
        for team in self.TEAMS:
            for key, value in zip(keys, published[team]):
                row = self.percentiles.get((team, key))
                cohort = row[0] if row else None
                if (value is None) != (cohort is None) or (value is not None and not math.isclose(value, cohort, rel_tol=1e-6, abs_tol=1e-9)):
                    wrong.append(f"{team} {key}: {value} != {cohort}")
        self.assertEqual(wrong, [])

    def test_6_the_published_season_row_keeps_its_columns(self):
        # BC: a replacement of api.team_season keeps the baseline's columns, order and types first.
        expected = [tuple(c) for c in json.loads((FIXTURES / "api_team_season_columns.json").read_text())["columns"]]
        columns = self.db.execute(
            """SELECT column_name, data_type FROM information_schema.columns
               WHERE table_schema='api' AND table_name='team_season' ORDER BY ordinal_position"""
        ).fetchall()
        self.assertEqual(columns[: len(expected)], expected)


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class OwnGoalFlagSupportTest(unittest.TestCase):
    """FAILURE_MODES §7.2 and §11 (Astra/xhigh interim own-goal review, 17 Nov 2026), as §17
    (stage 8) amends them: a goal event must carry its own-goal flag; a goal shot need not, the
    events classify the scoring (production never stores FALSE on a shot). A non-goal row may have
    no flag."""

    @classmethod
    def setUpClass(cls):
        cls.db = _connect(cls.addClassCleanup)
        x = cls.db.execute
        x("INSERT INTO core.teams(id,name) VALUES (11,'Club'),(12,'Adversaire')")
        # (match, score, events, shots): the club at home against the same opponent. 1 to 4: a shot list read but
        # empty, which counts no attempt and names no penalty.
        games = [(1, (1, 0), "ok", "ok"), (2, (1, 0), "ok", "ok"), (3, (1, 0), "ok", "ok"), (4, (0, 0), "ok", "ok"),
                 (5, (1, 0), "ok", "ok"), (6, (1, 0), "ok", "ok")]
        for mid, (hs, as_), events, shots in games:
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
                 VALUES(%s,1,2025,'pitchapi','finished',11,12,%s,%s,%s)""", (mid, hs, as_, date(2025, 8, 1) + timedelta(days=mid)))
            x("INSERT INTO core.match_coverage(season_id,match_id,events,shots) VALUES(2025,%s,%s,%s)", (mid, events, shots))
            club_shots, their_shots = (3, 2) if mid in (5, 6) else (5, 4)
            for team, xg, total, xgot in ((11, 1.2, club_shots, 1.0), (12, 0.6, their_shots, 0.5)):
                x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,npxg,total_shots,xgot)
                     VALUES(2025,%s,%s,'all',%s,%s,%s,%s)""", (mid, team, xg, xg, total, xgot))
        goal = """INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,period,minute,score_home,score_away,is_own_goal)
                  VALUES(2025,%s,%s,1,'goal','first_half',20,1,0,%s)"""
        x(goal, (1, 11, None))  # 1: the goal's flag unknown
        x(goal, (2, 11, False))  # 2: an ordinary goal
        x(goal, (3, 11, True))  # 3: the opponent's own goal, credited to the club (§17.1)
        x(goal, (5, 11, False))  # 5 and 6: ordinary goals, their shot sets below
        x(goal, (6, 11, False))
        # 4: no goal; a card whose flag is unknown changes nothing.
        x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,period,minute,is_own_goal)
             VALUES(2025,4,12,1,'yellow_card','first_half',30,NULL)""")
        # 5 and 6: complete shot sets, every attempt classified; the misses carry no own-goal flag
        # (as the real fixture's); the goal shot's flag is unknown in 5 (as production stores an
        # ordinary goal), false in 6.
        for mid, flag in ((5, None), (6, False)):
            rows = [(11, 0, "goal", flag), (11, 1, "miss", None), (11, 2, "miss", None), (12, 100, "miss", None), (12, 101, "miss", None)]
            for team, no, outcome, own in rows:
                x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,period,minute,outcome,situation,is_own_goal)
                     VALUES(2025,%s,%s,%s,'first_half',%s,%s,'regular_play',%s)""", (mid, team, no, 10 + no, outcome, own))
        refresh_competition_season(cls.db, 1)

    def test_1_a_goal_event_without_its_flag_is_not_classified(self):
        # Only the finishing, conversion and keeper figures lose the unclassified goal.
        counts = self.db.execute("""
            SELECT matches, for_xg_n, for_total_shots_n,
                   pair_finishing_n, pair_conversion_n, pair_keeper_n, pair_finishing_sum
              FROM agg.team_season_stats WHERE team_id=11
        """).fetchone()
        self.assertEqual(counts[:6], (6, 6, 6, 5, 5, 5))
        finishing = (1 - 1.2) + (1 - 1 - 1.2) + (0 - 1.2) + 2 * (1 - 1.2)
        self.assertAlmostEqual(counts[6], finishing, places=5)

    def test_3_a_goal_shot_without_its_flag_still_reconciles_its_shot_set(self):
        # 5 and 6: the events say both goals are ordinary, even without the flag on shot 5.
        matches, num, den = self.db.execute("""
            SELECT pair_xg_per_shot_n, pair_xg_per_shot_num, pair_xg_per_shot_den
              FROM agg.team_season_stats WHERE team_id=11
        """).fetchone()
        self.assertEqual(matches, 2)
        self.assertAlmostEqual(num / den, 2.4 / 6, places=6)


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class PlacementSupportTest(unittest.TestCase):
    """FAILURE_MODES §14.3 (stage 5, Astra F2): placement (own xGOT − own xG) stands on the club's
    own inputs, not on the opponent's xG: in the aggregate, api.team_season and the cohort."""

    # (match, own xG, own xGOT, opponent xG): placement 0.5 and 0.2; the last two lack an own input.
    CASES = [(1, 1.0, 1.5, None), (2, 0.8, 1.0, 0.6), (3, None, 0.9, 0.5), (4, 0.7, None, 0.4)]

    @classmethod
    def setUpClass(cls):
        cls.db = _connect(cls.addClassCleanup)
        x = cls.db.execute
        x("INSERT INTO core.teams(id,name) VALUES (1,'Club'),(2,'Rival')")
        for mid, xg, xgot, opponent in cls.CASES:
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
                 VALUES(%s,1,2025,'pitchapi','finished',1,2,1,0,%s)""", (mid, date(2025, 9, 1) + timedelta(days=mid)))
            x("INSERT INTO core.match_coverage(season_id,match_id,events,shots) VALUES(2025,%s,'ok','ok')", (mid,))
            x("INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,xgot) VALUES(2025,%s,1,'all',%s,%s)", (mid, xg, xgot))
            x("INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,xgot) VALUES(2025,%s,2,'all',%s,NULL)", (mid, opponent))
        refresh_competition_season(cls.db, 1)
        with cls.db.transaction():
            models.ensure_cohorts(cls.db, 1)
        cls.cohort = cls.db.execute("SELECT id FROM agg.cohorts WHERE key='team:2025:cs:1'").fetchone()[0]
        models.refresh_cohort(cls.db, cls.cohort)

    def test_2_the_published_row_and_the_cohort_follow(self):
        total, matches, published, value, covered = self.db.execute("""
            SELECT s.placement_sum, s.placement_matches, a.placement_pm, p.value, p.covered_matches
              FROM agg.team_season_stats s
              JOIN api.team_season a USING (team_id, competition_season_id)
              JOIN agg.team_percentiles p USING (team_id)
             WHERE s.team_id=1 AND p.cohort_id=%s AND p.metric_key='placement_pm'
        """, (self.cohort,)).fetchone()
        self.assertEqual((matches, covered), (2, 2))
        self.assertTrue(math.isclose(total, 0.7, rel_tol=1e-6), total)
        self.assertTrue(math.isclose(published, 0.35, rel_tol=1e-6), published)
        self.assertTrue(math.isclose(value, 0.35, rel_tol=1e-6), value)


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class MatchScoringTest(unittest.TestCase):
    """FAILURE_MODES §17 (stage 8, written before agg.match_scoring): one scoring per match, the
    own goals from the goal events' teams (the side credited), the penalty attempts from a shot
    set reconciled with them. Cases a–n of §17.3; home 21, away 22, a third team 23."""

    H, A, X = 21, 22, 23

    @classmethod
    def setUpClass(cls):
        cls.db = _connect(cls.addClassCleanup)
        cls.db.execute("INSERT INTO core.teams(id,name) VALUES (21,'Domicile'),(22,'Extérieur'),(23,'Tiers')")
        cls.case = {}
        cls.cases()

    @classmethod
    def match(cls, name, score, *, events="ok", shots="ok", status="finished", totals=None):
        """A match of the case `name`: its coverage and both sides' total shots (default: the shot
        list's own counts, filled in by `shot`)."""
        mid = len(cls.case) + 1
        cls.case[name] = mid
        hs, as_ = score
        cls.db.execute(
            """INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
               VALUES(%s,1,2025,'pitchapi',%s,%s,%s,%s,%s,%s)""",
            (mid, status, cls.H, cls.A, hs, as_, date(2025, 8, 1) + timedelta(days=mid)))
        cls.db.execute("INSERT INTO core.match_coverage(season_id,match_id,events,shots) VALUES(2025,%s,%s,%s)", (mid, events, shots))
        cls.totals = dict(totals or {})
        cls.shots, cls.seq = [], 0
        return mid

    @classmethod
    def goal(cls, mid, team, own=False, score=None, period="first_half"):
        """A goal event credited to `team` (own: the opponent's own goal); `score` its running
        score as the source stored it (either convention), unread by the rule."""
        cls.seq += 1
        sh, sa = score or (None, None)
        cls.db.execute(
            """INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,period,minute,score_home,score_away,is_own_goal)
               VALUES(2025,%s,%s,%s,'goal',%s,%s,%s,%s,%s)""",
            (mid, team, cls.seq, period, 10 * cls.seq, sh, sa, own))

    @classmethod
    def shot(cls, mid, team, outcome="miss", situation="regular_play", own=None, period="first_half", xgot=None):
        """A shot of `team` (an own goal carries the scorer's team, as the source gives it)."""
        no = len(cls.shots)
        cls.shots.append((team, own, period))
        cls.db.execute(
            """INSERT INTO core.shots(season_id,match_id,team_id,shot_no,period,minute,outcome,situation,is_own_goal,xgot,is_on_target)
               VALUES(2025,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (mid, team, no, period, 5 + no, outcome, situation, own, xgot, outcome in ("goal", "saved")))

    @classmethod
    def stats(cls, mid):
        """Both sides' total shots: the list's non-own-goal shots of the shoot-out-free periods
        unless the case says otherwise."""
        for team in (cls.H, cls.A):
            total = cls.totals.get(team, sum(1 for t, own, period in cls.shots if t == team and own is not True and period != "penalties"))
            cls.db.execute("INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,npxg,total_shots) VALUES(2025,%s,%s,'all',1,1,%s)",
                           (mid, team, total))

    @classmethod
    def cases(cls):
        H, A, X = cls.H, cls.A, cls.X
        # a: 1–0, the goal event says ordinary; its shot's flag NULL, as production stores it.
        m = cls.match("ordinary_goal", (1, 0)); cls.goal(m, H, score=(1, 0)); cls.shot(m, H, "goal"); cls.shot(m, H); cls.shot(m, A); cls.stats(m)
        # b: 1–0 by A's own goal: the event credited to H and TRUE; A's shot TRUE (scorer's team).
        m = cls.match("away_own_goal", (1, 0)); cls.goal(m, H, own=True, score=(1, 0)); cls.shot(m, A, "goal", own=True); cls.shot(m, H); cls.shot(m, A); cls.stats(m)
        # c: as b, the shot list holding an ordinary goal of H instead of A's own goal.
        m = cls.match("shots_disagree", (1, 0)); cls.goal(m, H, own=True, score=(1, 0)); cls.shot(m, H, "goal"); cls.shot(m, A); cls.stats(m)
        # d: 2–0, the shots hold one goal only.
        m = cls.match("missing_goal_shot", (2, 0)); cls.goal(m, H, score=(1, 0)); cls.goal(m, H, score=(2, 0)); cls.shot(m, H, "goal"); cls.shot(m, H); cls.stats(m)
        # e: an event whose flag is unknown, a perfect shot set.
        m = cls.match("unknown_own_goal", (1, 0)); cls.goal(m, H, own=None, score=(1, 0)); cls.shot(m, H, "goal"); cls.shot(m, A); cls.stats(m)
        # f: a 1–0 whose events count two goals for H (a disallowed goal kept).
        m = cls.match("uncredited_event", (1, 0)); cls.goal(m, H, score=(1, 0)); cls.goal(m, H, score=(2, 0)); cls.shot(m, H, "goal"); cls.stats(m)
        # g: 0–0 with its events read (and a complete shot set), and 0–0 without events.
        m = cls.match("goalless_read", (0, 0)); cls.shot(m, H); cls.shot(m, A); cls.stats(m)
        m = cls.match("goalless_unread", (0, 0), events="unavailable"); cls.shot(m, H); cls.stats(m)
        # h: 1–1 after extra time, won on penalties: the shoot-out's events and kicks are ignored;
        # H's goal was an in-match penalty.
        m = cls.match("shootout", (1, 1)); cls.goal(m, H, score=(1, 0)); cls.goal(m, A, score=(1, 1), period="second_half")
        cls.goal(m, H, score=(2, 1), period="penalties"); cls.goal(m, A, score=(2, 2), period="penalties")
        cls.shot(m, H, "goal", "penalty", xgot=0.75); cls.shot(m, A, "goal", period="second_half", xgot=0.5); cls.shot(m, A)
        cls.shot(m, H, "goal", "penalty", period="penalties", xgot=0.875); cls.shot(m, A, "goal", "penalty", period="penalties", xgot=0.875); cls.stats(m)
        # i: H's statistics count one shot more than the list.
        m = cls.match("wrong_shot_count", (1, 0), totals={H: 3}); cls.goal(m, H, score=(1, 0)); cls.shot(m, H, "goal"); cls.shot(m, A); cls.stats(m)
        # j: one of H's attempts without its situation; A's all classified (one penalty missed).
        m = cls.match("unknown_situation", (1, 0)); cls.goal(m, H, score=(1, 0)); cls.shot(m, H, "goal"); cls.shot(m, H, situation=None)
        cls.shot(m, A, situation="penalty"); cls.stats(m)
        # k: a shot of a third team in the list.
        m = cls.match("third_team", (1, 0)); cls.goal(m, H, score=(1, 0)); cls.shot(m, H, "goal"); cls.shot(m, X); cls.stats(m)
        # l: b and c mirrored, the own goal credited to A (H's own goal, H's shot TRUE).
        m = cls.match("home_own_goal", (0, 1)); cls.goal(m, A, own=True, score=(0, 1)); cls.shot(m, H, "goal", own=True); cls.shot(m, A); cls.stats(m)
        m = cls.match("mirrored_disagreement", (0, 1)); cls.goal(m, A, own=True, score=(0, 1)); cls.shot(m, A, "goal"); cls.stats(m)
        # m: the same 2–1 (A's own goal for H, then H, then A), its events in the « before »
        # convention (first goal 0–0) and in the « after » one.
        for name, scores in (("score_before", [(0, 0), (1, 0), (2, 0)]), ("score_after", [(1, 0), (2, 0), (2, 1)])):
            m = cls.match(name, (2, 1)); cls.goal(m, H, own=True, score=scores[0]); cls.goal(m, H, score=scores[1]); cls.goal(m, A, score=scores[2])
            cls.shot(m, A, "goal", own=True); cls.shot(m, H, "goal"); cls.shot(m, A, "goal"); cls.shot(m, H, situation="penalty"); cls.stats(m)
        # o: as i, a shot short of the statistics, with two penalties of H (one saved) and one of A without its xGOT.
        m = cls.match("penalties_worth", (1, 0), totals={H: 9}); cls.goal(m, H, score=(1, 0)); cls.shot(m, H, "goal", "penalty", xgot=0.75)
        cls.shot(m, H, "saved", "penalty", xgot=0.5); cls.shot(m, H, "saved", xgot=0.25); cls.shot(m, A, "saved", "penalty"); cls.stats(m)
        # n: a match still in play.
        m = cls.match("in_play", (1, 0), status="in_play"); cls.goal(m, H, score=(1, 0)); cls.shot(m, H, "goal"); cls.stats(m)

    def test_o_the_read_api_sees_the_same_rows(self):
        api = self.db.execute(
            "SELECT match_id, own_goals_for_home, own_goals_for_away, penalties_home, penalties_away, penalty_xgot_home, penalty_xgot_away FROM api.match_scoring WHERE season_id=2025 ORDER BY match_id").fetchall()
        agg = self.db.execute(
            "SELECT match_id, own_goals_for_home, own_goals_for_away, penalties_home, penalties_away, penalty_xgot_home, penalty_xgot_away FROM agg.match_scoring WHERE season_id=2025 ORDER BY match_id").fetchall()
        self.assertEqual(api, agg)
        # Both views must return precisely the finished fixtures, with the right
        # own goals and in-match penalties for each side, and what those were worth once hit (363: known of a list
        # short of the statistics, not of one a third team is in). In-play has no row.
        expected = {
            "ordinary_goal": (0, 0, 0, 0, 0, 0),
            "away_own_goal": (1, 0, 0, 0, 0, 0),
            "shots_disagree": (1, 0, None, None, 0, 0),
            "missing_goal_shot": (0, 0, None, None, 0, 0),
            "unknown_own_goal": (None, None, None, None, 0, 0),
            "uncredited_event": (None, None, None, None, 0, 0),
            "goalless_read": (0, 0, 0, 0, 0, 0),
            "goalless_unread": (None, None, None, None, 0, 0),
            "shootout": (0, 0, 1, 0, 0.75, 0),
            "wrong_shot_count": (0, 0, None, None, 0, 0),
            "unknown_situation": (0, 0, None, 1, None, 0),
            "third_team": (0, 0, None, None, None, None),
            "home_own_goal": (0, 1, 0, 0, 0, 0),
            "mirrored_disagreement": (0, 1, None, None, 0, 0),
            "penalties_worth": (0, 0, None, None, 1.25, None),
            "score_before": (1, 0, 1, 0, 0, 0),
            "score_after": (1, 0, 1, 0, 0, 0),
        }
        names = {mid: name for name, mid in self.case.items()}
        self.assertEqual(len(api), len(expected))
        self.assertEqual({names[row[0]]: row[1:] for row in api}, expected)



@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class PenaltyOnTargetTest(unittest.TestCase):
    """A side's own xGOT leaves its penalties out, its xG and the goals against count them (363): the keeper's figure and
    the quality of the shots add them, in the aggregate and in api.team_season."""

    def test_a_penalty_is_weighed_before_it_is_charged(self):
        db = _connect(self.addCleanup)
        x = db.execute
        x("INSERT INTO core.teams(id,name) VALUES (1,'Club'),(2,'Rival')")
        # 1: 1-2, a penalty scored by each (the club's worth 0.9 once hit, the rival's 0.8). 2: 0-0, its shots never read.
        for mid, score, shots in ((1, (1, 2), "ok"), (2, (0, 0), "pending")):
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
                 VALUES(%s,1,2025,'pitchapi','finished',1,2,%s,%s,%s)""", (mid, *score, date(2025, 9, mid)))
            x("INSERT INTO core.match_coverage(season_id,match_id,events,shots) VALUES(2025,%s,'ok',%s)", (mid, shots))
            for team, xg, xgot in ((1, 1.29, 0.6), (2, 1.9, 1.1)):
                x("INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,xgot) VALUES(2025,%s,%s,'all',%s,%s)", (mid, team, xg, xgot))
        for no, (team, situation, xgot) in enumerate(((1, "penalty", 0.9), (2, "penalty", 0.8), (2, "regular_play", 0.7))):
            x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,period,minute,is_own_goal)
                 VALUES(2025,1,%s,%s,'goal','first_half',%s,false)""", (team, no + 1, 10 + no))
            x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,period,minute,outcome,situation,xgot,is_on_target)
                 VALUES(2025,1,%s,%s,'first_half',%s,'goal',%s,%s,true)""", (team, no, 10 + no, situation, xgot))
        refresh_competition_season(db, 1)
        rows = {r[0]: r[1:] for r in x("""
            SELECT s.team_id, s.pair_keeper_n, s.pair_keeper_sum, a.keeper_pm, s.placement_matches, s.placement_sum, a.placement_pm
              FROM agg.team_season_stats s JOIN api.team_season a USING (team_id, competition_season_id)""").fetchall()}
        for team, keeper, placement in ((1, 1.1 + 0.8 - 2, 0.6 + 0.9 - 1.29), (2, 0.6 + 0.9 - 1, 1.1 + 0.8 - 1.9)):
            keeper_n, keeper_sum, keeper_pm, placement_n, placement_sum, placement_pm = rows[team]
            self.assertEqual((keeper_n, placement_n), (1, 1), team)
            for value, want in ((keeper_sum, keeper), (keeper_pm, keeper), (placement_sum, placement), (placement_pm, placement)):
                self.assertAlmostEqual(value, want, places=5)


def _walk_plan(node):
    yield node
    for child in node.get("Plans", ()):
        yield from _walk_plan(child)


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class TeamSqlScopedPerformanceAndParityTest(unittest.TestCase):
    """Verify TEAM_SQL 209 parity, bounded core.match_actions EXPLAIN scans, keeper_shot_totals
    season pruning, and preview_insights no-op + incremental stale cleanup."""

    @classmethod
    def setUpClass(cls):
        cls.db = _connect(cls.addClassCleanup)
        x = cls.db.execute
        with cls.db.transaction():
            Store(cls.db).season("2024/2025")
        # Second competition in same season (2025) + another season (2024) packed with unrelated match_actions.
        x("INSERT INTO core.competitions(id,name,kind,country_code) VALUES(2,'OtherLeague','league','FRA')")
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(2,2,2025,'2025/2026'),(3,1,2024,'2024/2025')")
        for tid in (10, 11, 12, 13, 20, 21, 30, 31):
            x("INSERT INTO core.teams(id,name) VALUES(%s,%s)", (tid, f"Team {tid}"))
        for pid in (501, 502):
            x("INSERT INTO core.players(id,name) VALUES(%s,%s)", (pid, f"Player {pid}"))

        # Target edition cs=1 (season 2025):
        # m1: Opta match with actions (passes + def actions + boundary x=60/x=40 + 3rd team + NULL team) and NULL native enriched cols
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
             VALUES (1,1,2025,'opta','finished',10,11,2,1,'2025-10-01'),
                    (2,1,2025,'pitchapi','finished',10,12,1,0,'2025-10-08'),
                    (3,1,2025,'pitchapi','finished',11,12,0,0,'2025-10-15'),
                    (4,1,2025,'pitchapi','finished',12,13,3,2,'2025-10-22'),
                    (5,1,2025,'opta','finished',13,13,1,1,'2025-10-29'),
                    (6,2,2025,'opta','finished',20,21,2,0,'2025-10-05'),
                    (7,3,2024,'opta','finished',30,31,1,0,'2024-10-05')""")
        # m1 stats: NULL possession_pct/big_chances/xg_open_play/xg_set_play -> must enrich from actions + shots
        x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,own_half_passes,tackles,interceptions,fouls,total_shots)
             VALUES (2025,1,10,'all',1.4,100,10,5,5,10),
                    (2025,1,11,'all',0.8,120,8,4,6,8)""")
        # m2 stats: PitchAPI native values + NO actions
        x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,possession_pct,big_chances,xg_open_play,xg_set_play,own_half_passes,tackles,interceptions,fouls)
             VALUES (2025,2,10,'all',1.1,58.0,2,0.9,0.2,90,12,6,4),
                    (2025,2,12,'all',0.4,42.0,0,0.3,0.1,110,9,5,7)""")
        # m3 stats: existing 'all' row with NULL big_chances and ZERO shots -> big_chances must fall back to 0, xg_* to NULL
        x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg)
             VALUES (2025,3,11,'all',0.0), (2025,3,12,'all',0.0)""")
        # m4: NO core.team_match_stats rows at all (scored match only) -> enriched cols NULL, goals/points counted
        # m5: degenerate home=away team (13 vs 13) with actions (no shot: its xG is 0, as the 209 view counts it)
        x("INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg) VALUES (2025,5,13,'all',0.0)")
        # Shots on m1 (open play, set piece, big chance, penalty shootout excluded, own goal excluded from big_chances)
        x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,keeper_id,outcome,situation,xg,xgot,is_on_target,is_own_goal,period,minute)
             VALUES (2025,1,1,10,501,'goal','regular_play',0.42,0.55,true,false,'first_half',10),
                    (2025,1,2,10,501,'saved','from_corner',0.18,0.20,true,false,'first_half',25),
                    (2025,1,3,10,501,'goal','regular_play',0.50,0.50,true,true,'second_half',60),
                    (2025,1,4,10,501,'goal','penalty',0.79,0.80,true,false,'penalties',120),
                    (2025,1,5,11,502,'saved',NULL,0.35,0.40,true,false,'second_half',70),
                    (2024,7,1,30,501,'saved','regular_play',0.25,0.30,true,false,'first_half',15)""")
        # Actions on m1 (team 10, team 11, 3rd team 99, NULL team_id) and m5 (team 13)
        x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,team_id,type_code,outcome_code,x,y)
             VALUES (2025,1,1,10,1,1,55,75),
                    (2025,1,2,10,1,1,70,50),
                    (2025,1,3,10,4,1,40,20),
                    (2025,1,4,10,7,1,80,80),
                    (2025,1,5,11,1,1,60,30),
                    (2025,1,6,11,1,1,30,40),
                    (2025,1,7,11,8,1,39,50),
                    (2025,1,8,99,1,1,50,50),
                    (2025,1,9,NULL,1,1,50,50),
                    (2025,5,1,13,1,1,50,50),
                    (2025,5,2,13,7,1,55,50)""")
        # Unrelated noise actions in same-season cs=2 (m6: 400 rows) and other season 2024 (m7: 200 rows)
        x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,team_id,type_code,outcome_code,x,y)
             SELECT 2025, 6, g, CASE WHEN g % 2 = 0 THEN 20 ELSE 21 END, 1, 1, 50, 50 FROM generate_series(1, 400) g""")
        x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,team_id,type_code,outcome_code,x,y)
             SELECT 2024, 7, g, CASE WHEN g % 2 = 0 THEN 30 ELSE 31 END, 1, 1, 50, 50 FROM generate_series(1, 200) g""")
        # Opta keeper xMetrics for keeper 502 (no shots faced in m2, Opta fallback in m1? 502 faces shot 5 -> give 503 pure Opta)
        x("INSERT INTO core.players(id,name) VALUES(503,'Opta GK')")
        x("INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,saves,goals_conceded) VALUES(2025,2,12,503,90,4,1)")
        x("INSERT INTO core.opta_player_xmetrics(season_id,match_id,team_id,player_id,xgot_faced,gsaa) VALUES(2025,2,12,503,1.8,0.8)")
        x("ANALYZE core.matches, core.team_match_stats, core.shots, core.match_actions, core.opta_player_xmetrics, core.player_match_stats")

    def _legacy_team_select(self):
        from vega import calculator

        # Replace new scoped CTE + joins in TEAM_SQL with the exact pre-fix 209 view-join SQL for parity verification.
        new_sql = calculator.TEAM_SQL
        insert_idx = new_sql.index("INSERT INTO agg.team_season_stats")
        select_idx = new_sql.index("SELECT side.team_id,")
        conflict_idx = new_sql.index("ON CONFLICT (team_id, competition_season_id)")
        new_select = new_sql[:insert_idx] + new_sql[select_idx:conflict_idx]
        old_select = (
            """WITH side AS (
  SELECT m.id AS match_id, m.season_id, x.team_id, x.opp_id, x.gf, x.ga, x.home
  FROM core.matches m
  CROSS JOIN LATERAL (VALUES (m.home_team_id, m.away_team_id, m.home_score, m.away_score, true),
                             (m.away_team_id, m.home_team_id, m.away_score, m.home_score, false)) AS x(team_id, opp_id, gf, ga, home)
  WHERE m.competition_season_id = %(cs)s AND m.season_id = %(sid)s AND m.status = 'finished'
    AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL AND x.team_id IS NOT NULL
    AND (%(all)s OR x.team_id = ANY(%(teams)s::integer[]))
)
"""
            + new_sql[select_idx:conflict_idx]
            .replace("LEFT JOIN team_match_stats_enriched oe", "LEFT JOIN agg.team_match_stats_enriched oe")
            .replace("LEFT JOIN team_match_stats_enriched pe", "LEFT JOIN agg.team_match_stats_enriched pe")
            .replace("LEFT JOIN match_zonal_ppda zp", "LEFT JOIN agg.match_zonal_ppda zp")
            .replace(
                "LEFT JOIN match_scoring_scoped sc ON sc.season_id = side.season_id AND sc.match_id = side.match_id",
                "LEFT JOIN LATERAL (SELECT ms.* FROM agg.match_scoring ms WHERE ms.season_id = side.season_id AND ms.match_id = side.match_id) sc ON true",
            )
        )
        return new_select, old_select

    def test_1_team_sql_exact_bidirectional_parity_with_209_views(self):
        new_select, old_select = self._legacy_team_select()
        for label, args in (
            ("full", {"cs": 1, "sid": 2025, "all": True, "teams": []}),
            ("one_team_opta", {"cs": 1, "sid": 2025, "all": False, "teams": [10]}),
            ("one_team_null_stats", {"cs": 1, "sid": 2025, "all": False, "teams": [12]}),
            ("degenerate_same_team", {"cs": 1, "sid": 2025, "all": False, "teams": [13]}),
            ("empty_selection", {"cs": 1, "sid": 2025, "all": False, "teams": [9999]}),
        ):
            with self.subTest(scope=label):
                diff_new_minus_old = self.db.execute(f"({new_select}) EXCEPT ALL ({old_select})", args).fetchall()
                diff_old_minus_new = self.db.execute(f"({old_select}) EXCEPT ALL ({new_select})", args).fetchall()
                self.assertEqual(diff_new_minus_old, [], f"new minus old mismatch for {label}")
                self.assertEqual(diff_old_minus_new, [], f"old minus new mismatch for {label}")

    def test_1b_a_match_without_recorded_shots_has_no_count_of_big_chances(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(4,2,2024,'2024/2025')")
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
                 VALUES (11,4,2024,'opta','finished',20,21,2,0,'2024-10-05'),
                        (12,4,2024,'opta','finished',20,21,1,1,'2024-10-12'),
                        (13,4,2024,'opta','finished',20,21,0,0,'2024-10-19')""")
            # m11: one shot of 0.40 for 20, none for 21. m12: no shot, xG unknown. m13: no shot, xG of 20 known, not of 21.
            x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,total_shots)
                 VALUES (2024,11,20,'all',0.4,1), (2024,11,21,'all',NULL,0), (2024,12,20,'all',NULL,9), (2024,12,21,'all',NULL,7),
                        (2024,13,20,'all',1.4,8), (2024,13,21,'all',NULL,6)""")
            x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,outcome,situation,xg,is_own_goal,period,minute)
                 VALUES (2024,11,1,20,'goal','regular_play',0.40,false,'first_half',10)""")
            refresh_competition_season(self.db, 4)
            rows = x("""SELECT team_id, for_big_chances_sum, for_big_chances_n, against_big_chances_sum, against_big_chances_n
                        FROM agg.team_season_stats WHERE competition_season_id=4 ORDER BY team_id""").fetchall()
        self.assertEqual(rows, [(20, 1, 1, 0, 1), (21, 0, 1, 1, 1)])

    def test_2_team_sql_explain_bounds_match_actions_to_target_edition_and_season(self):
        new_select, _ = self._legacy_team_select()
        for label, args, max_action_rows in (
            ("one_team_pitchapi_only_m2_m3_m4", {"cs": 1, "sid": 2025, "all": False, "teams": [12]}, 0),
            ("one_team_opta_m1", {"cs": 1, "sid": 2025, "all": False, "teams": [10]}, 15),
            ("full_edition_cs1", {"cs": 1, "sid": 2025, "all": True, "teams": []}, 20),
        ):
            with self.subTest(scope=label):
                plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + new_select, args).fetchone()[0][0]["Plan"]
                nodes = list(_walk_plan(plan))
                self.assertEqual(plan["Temp Written Blocks"], 0)
                self.assertLess(plan["Shared Hit Blocks"] + plan["Shared Read Blocks"], 10000)
                self.assertFalse(any("2024" in str(n.get("Relation Name", "")) and n["Actual Loops"] for n in nodes))
                action_nodes = [n for n in nodes if "match_actions" in str(n.get("Relation Name") or n.get("Index Name") or "")]
                # Must never scan season 2024 partition!
                for n in action_nodes:
                    self.assertNotIn("2024", str(n.get("Relation Name") or ""), f"scanned wrong season partition: {n}")
                # Must never scan cs=2's 400 unrelated actions in season 2025!
                total_action_rows = sum(n.get("Actual Rows", 0) * n.get("Actual Loops", 1) for n in action_nodes)
                self.assertLessEqual(
                    total_action_rows,
                    max_action_rows,
                    f"TEAM_SQL read {total_action_rows} match_actions rows for {label} (expected <= {max_action_rows})",
                )

    def test_3_team_sql_noop_preserves_xmin_and_updated_at(self):
        refresh_competition_season(self.db, 1)
        before = self.db.execute(
            "SELECT team_id, xmin::text, updated_at FROM agg.team_season_stats WHERE competition_season_id=1 ORDER BY team_id"
        ).fetchall()
        self.assertGreaterEqual(len(before), 4)
        refresh_competition_season(self.db, 1)
        after = self.db.execute(
            "SELECT team_id, xmin::text, updated_at FROM agg.team_season_stats WHERE competition_season_id=1 ORDER BY team_id"
        ).fetchall()
        self.assertEqual(before, after, "no-op TEAM_SQL refresh must preserve xmin and updated_at")

    def test_4_keeper_shot_totals_prunes_season_and_keeps_opta_fallback(self):
        rows = self.db.execute(
            "SELECT keeper_key, shots, goals, round(xgot::numeric, 2)::float8 FROM api.keeper_shot_totals WHERE season_id=2025 ORDER BY keeper_key"
        ).fetchall()
        # 501: 2 valid shots on m1 (shootout + own goal excluded); 502: 1 shot on m1; 503: Opta saves(4)+gc(1)=5
        self.assertEqual(rows, [(501, 2, 1, 0.75), (502, 1, 0, 0.40), (503, 5, 1, 1.80)])
        plan = self.db.execute(
            "EXPLAIN (FORMAT JSON) SELECT shots, goals, xgot FROM api.keeper_shot_totals WHERE season_id=2025"
        ).fetchone()[0][0]["Plan"]
        nodes = list(_walk_plan(plan))
        self.assertFalse(any(n.get("Node Type") == "CTE Scan" for n in nodes), "keeper_shot_totals must not materialize a shared CTE")
        self.assertFalse(any("2024" in str(n.get("Relation Name") or "") for n in nodes), "keeper_shot_totals must prune 2024 partition")

    def test_5_preview_insights_noop_preserves_updated_at_and_prunes_stale_incrementally(self):
        # Seed team_attacking_zones from m1 actions (team 10 has x>=66.7 actions)
        with self.db.transaction():
            preview_insights.refresh_competition_season(self.db, 1, 2025)
        before = self.db.execute(
            "SELECT team_id, xmin::text, updated_at FROM agg.team_attacking_zones WHERE competition_season_id=1 ORDER BY team_id"
        ).fetchall()
        self.assertTrue(any(r[0] == 10 for r in before))
        with self.db.transaction():
            preview_insights.refresh_competition_season(self.db, 1, 2025, teams={10})
        after = self.db.execute(
            "SELECT team_id, xmin::text, updated_at FROM agg.team_attacking_zones WHERE competition_season_id=1 ORDER BY team_id"
        ).fetchall()
        self.assertEqual(before, after, "no-op preview_insights refresh must preserve xmin and updated_at")
        # Remove team 10's final-third actions while keeping finished match m1 -> incremental refresh must prune stale row!
        with self.db.transaction(force_rollback=True):
            self.db.execute("DELETE FROM core.match_actions WHERE season_id=2025 AND match_id=1 AND team_id=10")
            preview_insights.refresh_competition_season(self.db, 1, 2025, teams={10})
            remaining = self.db.execute(
                "SELECT team_id FROM agg.team_attacking_zones WHERE competition_season_id=1 AND team_id=10"
            ).fetchall()
            self.assertEqual(remaining, [], "incremental preview_insights refresh must delete stale team row when evidence disappears")


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class Lot3PerfAndParityTest(unittest.TestCase):
    """DB-backed PG 18 parity and performance contracts for Lot 3 (A2, A4, A5):
    - A2: preview_insights single-pass ATTACKING_ZONES_SQL & CONCEDED_BY_POSITION_SQL parity + Opta gating
    - A4: Store.save_matches dirty_scopes gating preserving resource_versions & ops.dirty_editions
    - A5: probable._sheets_signature sensitivity & zero temporary block
    """

    @classmethod
    def setUpClass(cls):
        cls.db = _connect(cls.addClassCleanup)

    def test_2_preview_insights_bidirectional_parity_noop_and_opta_gating(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("INSERT INTO core.competitions(id, name, kind, country_code) VALUES (20, 'PitchOnly', 'league', 'FRA')")
            x("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label) VALUES (20, 20, 2025, '2025/2026')")
            for tid in (701, 702, 703, 704, 710, 711):
                x("INSERT INTO core.teams(id, name) VALUES (%s, %s)", (tid, f"PI Team {tid}"))
            for pid in range(7001, 7012):
                x("INSERT INTO core.players(id, name) VALUES (%s, %s)", (pid, f"PI Player {pid}"))

            # cs=1 mixed edition:
            # 1001: Opta finished (701 vs 702) -> actions fallback + opta_lineup_details + missing lp player + xT
            # 1002: PitchAPI finished (701 vs 703) -> heatmap for 701 (makes 701 'mixed'), zero-final-third heatmap for 703
            #       PLUS actions for 703 (heatmap must suppress actions!), and BOTH lp.position_id=0 and lp.position_id IS NULL
            #       with identical (formation, top_pos, ps.position_id) to prove slot_map never duplicates!
            # 1003: Opta finished degenerate home=away (704 vs 704)
            # 1004: PitchAPI finished with NULL away_team_id (702 vs NULL)
            # 1005: PitchAPI finished scoreless 0-0 (702 vs 703)
            # cs=20 PitchAPI-only edition:
            # 1006: PitchAPI finished (710 vs 711) -> EXPLAIN must read 0 rows from core.opta_lineup_details
            x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, home_score, away_score, match_date)
                 VALUES (1001, 1, 2025, 'opta', 'finished', 701, 702, 2, 1, '2025-11-01'),
                        (1002, 1, 2025, 'pitchapi', 'finished', 701, 703, 1, 1, '2025-11-08'),
                        (1003, 1, 2025, 'opta', 'finished', 704, 704, 1, 1, '2025-11-15'),
                        (1004, 1, 2025, 'pitchapi', 'finished', 702, NULL, 2, 0, '2025-11-22'),
                        (1005, 1, 2025, 'pitchapi', 'finished', 702, 703, 0, 0, '2025-11-29'),
                        (1006, 20, 2025, 'pitchapi', 'finished', 710, 711, 2, 0, '2025-11-10')""")

            # Heatmaps: 192 cells (12 rows x 16 cols). Row 0..3=right, 4..7=centre, 8..11=left; col 10 split 1/3, col>=11 full.
            cells_attack = [0] * 192
            cells_attack[9 * 16 + 12] = 6   # left full
            cells_attack[5 * 16 + 10] = 3   # centre split /3 -> 1.0
            cells_attack[1 * 16 + 14] = 4   # right full
            cells_own_half_only = [0] * 192
            cells_own_half_only[2 * 16 + 2] = 15  # actions > 0, zero final-third cells!
            x(
                "INSERT INTO core.team_heatmaps(season_id, match_id, team_id, actions, cells) VALUES (2025, 1002, 701, 13, %s), (2025, 1002, 703, 15, %s)",
                (cells_attack, cells_own_half_only),
            )

            # Match actions: m1001 (701 & 702, incl. type_code 17 & 43 excluded, NULL included, x<200/3 excluded),
            # m1002 (703 actions MUST be ignored because 703 has a heatmap row with actions>0!), m1003 (704 degenerate).
            x("""INSERT INTO core.match_actions(season_id, match_id, ordinal, team_id, type_code, x, y)
                 VALUES (2025, 1001, 1, 701, 1, 75.0, 80.0),
                        (2025, 1001, 2, 701, NULL, 80.0, 50.0),
                        (2025, 1001, 3, 701, 17, 85.0, 10.0),
                        (2025, 1001, 4, 701, 43, 85.0, 10.0),
                        (2025, 1001, 5, 701, 1, 50.0, 50.0),
                        (2025, 1001, 6, 702, 1, 70.0, 20.0),
                        (2025, 1002, 1, 703, 1, 80.0, 80.0),
                        (2025, 1003, 1, 704, 1, 75.0, 50.0)""")

            # Lineups + lineup_players + opta_lineup_details + player_match_stats + player_match_advanced
            x("""INSERT INTO core.lineups(season_id, match_id, team_id, side, formation, confirmed)
                 VALUES (2025, 1001, 701, 'home', '4-3-3', true),
                        (2025, 1001, 702, 'away', '4-2-3-1', true),
                        (2025, 1002, 701, 'home', '4-3-3', true),
                        (2025, 1002, 703, 'away', '4-4-2', true),
                        (2025, 1003, 704, 'home', '4-3-3', true),
                        (2025, 1006, 710, 'home', '4-3-3', true),
                        (2025, 1006, 711, 'away', '4-4-2', true)""")
            # m1001 away=702: p7001 has opta_lineup_details (Striker/Centre), p7002 has NO lineup_players row (sub) + ps.position_id=83,
            # p7003 has lp.position_id=105 (sets top_pos=105 for team 702!).
            # m1002 away=703: p7004 has lp.position_id=0 AND p7005 has lp.position_id IS NULL, BOTH with ps.position_id=35 (CB, slot_map dedup test!),
            # p7006 has lp.position_id=105 (sets top_pos=105 for team 703!).
            x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, position_id)
                 VALUES (2025, 1001, 701, 7007, true, 105),
                        (2025, 1001, 702, 7001, true, 105),
                        (2025, 1001, 702, 7003, true, 75),
                        (2025, 1002, 703, 7004, true, 0),
                        (2025, 1002, 703, 7006, true, 105),
                        (2025, 1003, 704, 7008, true, 105),
                        (2025, 1006, 711, 7009, true, 105),
                        (2025, 1006, 710, 7010, true, 105)""")
            # Seed opta_lineup_details on m1001 (opta) AND stray rows on m1006 (pitchapi) to verify Opta gating!
            x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, position, position_side, sub_position)
                 VALUES (2025, 1001, 702, 7001, 'Striker', 'Centre', NULL),
                        (2025, 1001, 702, 7003, 'Midfielder', 'Left', 'Attacking Midfielder'),
                        (2025, 1006, 711, 7009, 'Defender', 'Left', NULL)""")
            x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, position_id, minutes_played, goals, assists, xg, xa)
                 VALUES (2025, 1001, 701, 7007, 105, 90, 2, 0, 1.25, 0.10),
                        (2025, 1001, 702, 7001, 105, 90, 1, 0, 0.70, 0.05),
                        (2025, 1001, 702, 7002, 83, 30, 0, 1, 0.15, 0.35),
                        (2025, 1001, 702, 7003, 75, 90, 0, 0, 0.10, 0.20),
                        (2025, 1002, 703, 7004, 35, 90, 0, 0, 0.05, 0.02),
                        (2025, 1002, 703, 7005, 35, 45, 1, 0, 0.40, 0.08),
                        (2025, 1002, 703, 7006, 105, 90, 0, 1, 0.20, 0.25),
                        (2025, 1003, 704, 7008, 105, 90, 1, 0, 0.50, 0.00),
                        (2025, 1006, 711, 7009, 105, 90, 0, 0, 0.30, 0.10),
                        (2025, 1006, 710, 7010, 105, 90, 2, 0, 1.10, 0.20)""")
            x("""INSERT INTO core.player_match_advanced(season_id, match_id, team_id, player_id, xt_total)
                 VALUES (2025, 1001, 702, 7001, 0.42),
                        (2025, 1001, 702, 7002, 0.18),
                        (2025, 1002, 703, 7005, 0.25)""")
            x("ANALYZE core.matches, core.team_heatmaps, core.match_actions, core.lineups, core.lineup_players, core.opta_lineup_details, core.player_match_stats, core.player_match_advanced")

            legacy_az = """
                WITH scoped_teams AS MATERIALIZED (
                  SELECT DISTINCT team_id FROM (
                    SELECT m.home_team_id AS team_id FROM core.matches m
                    WHERE m.season_id = %(sid)s AND m.competition_season_id = %(cs)s AND m.status = 'finished' AND m.home_team_id IS NOT NULL
                    UNION
                    SELECT m.away_team_id AS team_id FROM core.matches m
                    WHERE m.season_id = %(sid)s AND m.competition_season_id = %(cs)s AND m.status = 'finished' AND m.away_team_id IS NOT NULL
                  ) t WHERE %(all)s OR t.team_id = ANY(%(teams)s)
                ),
                team_matches AS MATERIALIZED (
                  SELECT st.team_id, m.id AS match_id FROM scoped_teams st
                  JOIN core.matches m ON m.season_id = %(sid)s AND m.competition_season_id = %(cs)s AND m.status = 'finished'
                   AND (m.home_team_id = st.team_id OR m.away_team_id = st.team_id)
                ),
                hm AS MATERIALIZED (
                  SELECT tm.team_id, tm.match_id,
                    coalesce(sum(CASE WHEN (u.i - 1) / 16 >= 8 AND (u.i - 1) %% 16 >= 11 THEN u.v::double precision
                                      WHEN (u.i - 1) / 16 >= 8 AND (u.i - 1) %% 16 = 10 THEN u.v::double precision / 3.0 ELSE 0 END), 0) AS left_a,
                    coalesce(sum(CASE WHEN (u.i - 1) / 16 BETWEEN 4 AND 7 AND (u.i - 1) %% 16 >= 11 THEN u.v::double precision
                                      WHEN (u.i - 1) / 16 BETWEEN 4 AND 7 AND (u.i - 1) %% 16 = 10 THEN u.v::double precision / 3.0 ELSE 0 END), 0) AS centre_a,
                    coalesce(sum(CASE WHEN (u.i - 1) / 16 <= 3 AND (u.i - 1) %% 16 >= 11 THEN u.v::double precision
                                      WHEN (u.i - 1) / 16 <= 3 AND (u.i - 1) %% 16 = 10 THEN u.v::double precision / 3.0 ELSE 0 END), 0) AS right_a,
                    'heatmaps'::text AS src
                  FROM team_matches tm
                  JOIN core.team_heatmaps h ON h.season_id = %(sid)s AND h.match_id = tm.match_id AND h.team_id = tm.team_id AND h.actions > 0 AND h.cells IS NOT NULL
                  CROSS JOIN LATERAL unnest(h.cells) WITH ORDINALITY u(v, i)
                  GROUP BY tm.team_id, tm.match_id
                ),
                act AS (
                  SELECT tm.team_id, tm.match_id,
                    count(*) FILTER (WHERE a.y >= 200.0 / 3.0)::double precision AS left_a,
                    count(*) FILTER (WHERE a.y >= 100.0 / 3.0 AND a.y < 200.0 / 3.0)::double precision AS centre_a,
                    count(*) FILTER (WHERE a.y < 100.0 / 3.0)::double precision AS right_a,
                    'actions'::text AS src
                  FROM team_matches tm
                  JOIN core.match_actions a ON a.season_id = %(sid)s AND a.match_id = tm.match_id AND a.team_id = tm.team_id
                   AND a.x >= 200.0 / 3.0 AND a.y IS NOT NULL AND (a.type_code IS NULL OR a.type_code NOT IN (17, 43))
                  WHERE NOT EXISTS (SELECT 1 FROM hm WHERE hm.match_id = tm.match_id AND hm.team_id = tm.team_id)
                  GROUP BY tm.team_id, tm.match_id
                ),
                combined AS (SELECT * FROM hm UNION ALL SELECT * FROM act)
                SELECT %(cs)s::integer AS competition_season_id, %(sid)s::smallint AS season_id, team_id,
                  count(DISTINCT match_id)::integer AS matches, sum(left_a) AS left_actions,
                  sum(centre_a) AS centre_actions, sum(right_a) AS right_actions,
                  sum(left_a + centre_a + right_a) AS total_actions,
                  CASE WHEN count(DISTINCT src) > 1 THEN 'mixed' ELSE min(src) END AS source
                FROM combined GROUP BY team_id HAVING sum(left_a + centre_a + right_a) > 0
            """
            legacy_cbp = """
                WITH scoped_teams AS MATERIALIZED (
                  SELECT DISTINCT team_id FROM (
                    SELECT m.home_team_id AS team_id FROM core.matches m
                    WHERE m.season_id = %(sid)s AND m.competition_season_id = %(cs)s AND m.status = 'finished' AND m.home_team_id IS NOT NULL
                    UNION
                    SELECT m.away_team_id AS team_id FROM core.matches m
                    WHERE m.season_id = %(sid)s AND m.competition_season_id = %(cs)s AND m.status = 'finished' AND m.away_team_id IS NOT NULL
                  ) t WHERE %(all)s OR t.team_id = ANY(%(teams)s)
                ),
                team_matches AS MATERIALIZED (
                  SELECT st.team_id, m.id AS match_id, m.source::text AS match_source,
                    CASE WHEN m.home_team_id = st.team_id THEN m.away_team_id ELSE m.home_team_id END AS opp_team_id
                  FROM scoped_teams st
                  JOIN core.matches m ON m.season_id = %(sid)s AND m.competition_season_id = %(cs)s AND m.status = 'finished'
                   AND (m.home_team_id = st.team_id OR m.away_team_id = st.team_id)
                ),
                opp_top AS MATERIALIZED (
                  SELECT lp.match_id, lp.team_id AS opp_team_id, max(lp.position_id)::smallint AS top_pos
                  FROM core.lineup_players lp
                  WHERE lp.season_id = %(sid)s AND lp.position_id > 11
                    AND EXISTS (SELECT 1 FROM team_matches tm WHERE tm.match_id = lp.match_id AND tm.opp_team_id = lp.team_id)
                  GROUP BY lp.match_id, lp.team_id
                ),
                opp_players AS MATERIALIZED (
                  SELECT tm.team_id, tm.match_id,
                    core.tactical_slot(
                      coalesce(
                        CASE WHEN tm.match_source = 'opta' THEN core.opta_position_id(od.position, od.position_side, od.sub_position, l.formation) END,
                        nullif(lp.position_id, 0::smallint),
                        nullif(ps.position_id, 0::smallint)
                      ),
                      l.formation, ot.top_pos
                    ) AS slot,
                    coalesce(ps.goals, 0)::integer AS goals,
                    coalesce(ps.assists, 0)::integer AS assists,
                    (ps.xg IS NOT NULL) AS has_xg,
                    coalesce(ps.xg, 0)::double precision AS xg,
                    coalesce(ps.xa, 0)::double precision AS xa,
                    (pa.xt_total IS NOT NULL) AS has_xt,
                    pa.xt_total::double precision AS xt_total
                  FROM team_matches tm
                  JOIN core.player_match_stats ps ON ps.season_id = %(sid)s AND ps.match_id = tm.match_id AND ps.team_id = tm.opp_team_id AND ps.minutes_played > 0
                  LEFT JOIN core.lineups l ON l.season_id = %(sid)s AND l.match_id = tm.match_id AND l.team_id = tm.opp_team_id
                  LEFT JOIN core.lineup_players lp ON lp.season_id = %(sid)s AND lp.match_id = tm.match_id AND lp.player_id = ps.player_id
                  LEFT JOIN core.opta_lineup_details od ON od.season_id = %(sid)s AND od.match_id = tm.match_id AND od.player_id = ps.player_id
                  LEFT JOIN opp_top ot ON ot.match_id = tm.match_id AND ot.opp_team_id = tm.opp_team_id
                  LEFT JOIN core.player_match_advanced pa ON pa.season_id = %(sid)s AND pa.match_id = tm.match_id AND pa.player_id = ps.player_id
                ),
                team_counts AS MATERIALIZED (
                  SELECT p.team_id, count(DISTINCT p.match_id)::integer AS matches,
                    count(DISTINCT p.match_id) FILTER (WHERE p.has_xg)::integer AS xg_matches,
                    count(DISTINCT p.match_id) FILTER (WHERE p.has_xt)::integer AS xt_matches
                  FROM opp_players p WHERE p.slot IS NOT NULL GROUP BY p.team_id
                )
                SELECT %(cs)s::integer AS competition_season_id, %(sid)s::smallint AS season_id, tc.team_id, s.slot,
                  tc.matches, coalesce(sum(p.goals), 0)::integer AS goals, coalesce(sum(p.assists), 0)::integer AS assists,
                  coalesce(sum(p.goals + p.assists), 0)::integer AS gi,
                  round(coalesce(sum(p.xg) FILTER (WHERE p.has_xg), 0)::numeric, 6) AS xg,
                  round(coalesce(sum(p.xa) FILTER (WHERE p.has_xg), 0)::numeric, 6) AS xa,
                  tc.xg_matches,
                  CASE WHEN tc.xt_matches > 0 THEN round(coalesce(sum(p.xt_total) FILTER (WHERE p.has_xt), 0)::numeric, 6) END AS xt,
                  tc.xt_matches
                FROM team_counts tc
                CROSS JOIN (VALUES ('LW'), ('CF'), ('RW'), ('CAM'), ('CDM'), ('CM'), ('LB'), ('CB'), ('RB')) AS s(slot)
                LEFT JOIN opp_players p ON p.team_id = tc.team_id AND p.slot = s.slot
                WHERE tc.matches > 0
                GROUP BY tc.team_id, s.slot, tc.matches, tc.xg_matches, tc.xt_matches
            """

            new_az_select = preview_insights.ATTACKING_ZONES_SQL.split(",\nupserted AS (")[0] + "\nSELECT * FROM agg_rows"
            new_cbp_select = (
                preview_insights.CONCEDED_BY_POSITION_SQL.split(",\nupserted AS (")[0]
                + """\nSELECT competition_season_id, season_id, team_id, slot, matches, goals, assists, gi,
                  round(xg::numeric, 6) AS xg, round(xa::numeric, 6) AS xa, xg_matches,
                  CASE WHEN xt IS NOT NULL THEN round(xt::numeric, 6) END AS xt, xt_matches
                FROM agg_rows"""
            )

            for label, args in (
                ("full_cs1", {"cs": 1, "sid": 2025, "all": True, "teams": []}),
                ("mixed_team_701", {"cs": 1, "sid": 2025, "all": False, "teams": [701]}),
                ("heatmap_suppresses_actions_703", {"cs": 1, "sid": 2025, "all": False, "teams": [703]}),
                ("degenerate_704", {"cs": 1, "sid": 2025, "all": False, "teams": [704]}),
                ("empty_scope", {"cs": 1, "sid": 2025, "all": False, "teams": [9999]}),
                ("pitchapi_only_cs20", {"cs": 20, "sid": 2025, "all": True, "teams": []}),
            ):
                with self.subTest(scope=label):
                    self.assertEqual(x(f"({new_az_select}) EXCEPT ALL ({legacy_az})", args).fetchall(), [])
                    self.assertEqual(x(f"({legacy_az}) EXCEPT ALL ({new_az_select})", args).fetchall(), [])
                    self.assertEqual(x(f"({new_cbp_select}) EXCEPT ALL ({legacy_cbp})", args).fetchall(), [])
                    self.assertEqual(x(f"({legacy_cbp}) EXCEPT ALL ({new_cbp_select})", args).fetchall(), [])

            # Verify team 701 is 'mixed', team 703 has NO row (zero-final-third heatmap suppressed actions!), and CB goals on 701 == 1 (no slot_map double-count!).
            preview_insights.refresh_competition_season(self.db, 1, 2025)
            az_rows = dict(x("SELECT team_id, source FROM agg.team_attacking_zones WHERE competition_season_id=1").fetchall())
            self.assertEqual(az_rows.get(701), "mixed")
            self.assertNotIn(703, az_rows)
            cb_701 = x("SELECT goals, matches FROM agg.team_conceded_by_position WHERE competition_season_id=1 AND team_id=701 AND slot='CB'").fetchone()
            self.assertEqual(cb_701, (1, 2))

            # No-op second refresh preserves xmin and updated_at on BOTH tables.
            az_before = x("SELECT team_id, xmin::text, updated_at FROM agg.team_attacking_zones WHERE competition_season_id=1 ORDER BY team_id").fetchall()
            cbp_before = x("SELECT team_id, slot, xmin::text, updated_at FROM agg.team_conceded_by_position WHERE competition_season_id=1 ORDER BY team_id, slot").fetchall()
            preview_insights.refresh_competition_season(self.db, 1, 2025)
            self.assertEqual(
                x("SELECT team_id, xmin::text, updated_at FROM agg.team_attacking_zones WHERE competition_season_id=1 ORDER BY team_id").fetchall(),
                az_before,
            )
            self.assertEqual(
                x("SELECT team_id, slot, xmin::text, updated_at FROM agg.team_conceded_by_position WHERE competition_season_id=1 ORDER BY team_id, slot").fetchall(),
                cbp_before,
            )

            # PitchAPI-only edition cs=20 must scan ZERO rows from core.opta_lineup_details.
            plan = x(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + new_cbp_select,
                {"cs": 20, "sid": 2025, "all": True, "teams": []},
            ).fetchone()[0][0]["Plan"]
            nodes = list(_walk_plan(plan))
            opta_nodes = [n for n in nodes if "opta_lineup_details" in str(n.get("Relation Name") or n.get("Index Name") or "")]
            opta_rows = sum(n.get("Actual Rows", 0) * n.get("Actual Loops", 1) for n in opta_nodes)
            self.assertEqual(opta_rows, 0, f"PitchAPI-only CONCEDED_BY_POSITION_SQL read {opta_rows} opta_lineup_details rows")

            # Negative player figures must not subtract from valid teammates in the same slot.
            x("""UPDATE core.player_match_stats
                 SET assists = -1, goals = -1, xg = -0.25, xa = -0.10
                 WHERE season_id = 2025 AND match_id = 1002 AND player_id = 7004""")
            # Heatmaps reject negative cells at write time. Confirm both the rejection and
            # the contribution of the corrected map alongside match 1001's actions.
            update = """UPDATE core.team_heatmaps SET cells = %s
                        WHERE season_id = 2025 AND match_id = 1002 AND team_id = 701"""
            cells = [0] * 192
            cells[11 * 16 + 15] = 4
            cells[15] = -5
            with self.assertRaises(psycopg.errors.CheckViolation), self.db.transaction():
                x(update, (cells,))
            cells[15] = 0
            self.assertEqual(x(update, (cells,)).rowcount, 1)
            preview_insights.refresh_competition_season(self.db, 1, 2025)
            cb_701_clamped = x(
                """SELECT goals, assists, xg, xa
                   FROM agg.team_conceded_by_position
                   WHERE competition_season_id = 1 AND team_id = 701 AND slot = 'CB'"""
            ).fetchone()
            self.assertEqual(cb_701_clamped[0], 1, "negative sibling goals must not subtract from valid CB goal")
            self.assertEqual(cb_701_clamped[1], 0, "negative assists must clamp to 0 without CheckViolation")
            self.assertGreaterEqual(cb_701_clamped[2], 0.0)
            self.assertGreaterEqual(cb_701_clamped[3], 0.0)
            az_701_clamped = x(
                """SELECT left_actions, centre_actions, right_actions
                   FROM agg.team_attacking_zones
                   WHERE competition_season_id = 1 AND team_id = 701"""
            ).fetchone()
            self.assertEqual(az_701_clamped, (5, 1, 0))

    def test_3_save_matches_gates_dirty_scopes_without_dropping_versions_or_dirty_editions(self):
        from datetime import datetime, timezone
        from vega.normalize import NormalizedFamily
        x = self.db.execute
        # Sync identity sequences past explicit seed IDs from _connect() before Store inserts.
        for tbl in ("core.competitions", "core.competition_seasons", "core.teams", "core.players", "core.matches"):
            x(f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), GREATEST(coalesce((SELECT max(id) FROM {tbl}), 0) + 1, 100), false)")
        store = Store(self.db)
        with self.db.transaction():
            comp = store.entity("competition", "l_lot3_gate", {"name": "Lot3 Gate League", "country_code": "FRA"})
            cs, _ = store.edition(comp, "2025/2026")
            th = store.entity("team", "t_l3_home", {"name": "L3 Home"})
            ta = store.entity("team", "t_l3_away", {"name": "L3 Away"})
        x("DELETE FROM ops.dirty_scopes WHERE competition_season_id=%s", (cs,))
        x("DELETE FROM ops.dirty_editions WHERE competition_season_id=%s", (cs,))

        def versions(mid=None):
            rows = dict(
                x(
                    """SELECT resource_kind::text || ':' || resource_id::text, version
                       FROM ops.resource_versions
                       WHERE (resource_kind='home' AND resource_id=1)
                          OR (resource_kind='competition_season' AND resource_id=%s)
                          OR (resource_kind='team' AND resource_id=ANY(%s))
                          OR (%s::integer IS NOT NULL AND resource_kind='match' AND resource_id=%s::integer)""",
                    (cs, [th, ta], mid, mid),
                ).fetchall()
            )
            return rows

        def save(mid_key, **fields):
            row = {"id": mid_key, "home_team_id": "t_l3_home", "away_team_id": "t_l3_away", "match_date": date(2025, 12, 10), **fields}
            return store.save_matches(NormalizedFamily(rows={"core.matches": [row]}), cs, family="summary")[0]

        def dirty_kinds():
            return sorted(
                r[0] for r in x("SELECT scope_kind::text FROM ops.dirty_scopes WHERE competition_season_id=%s", (cs,)).fetchall()
            )

        k1 = datetime(2025, 12, 10, 18, 0, tzinfo=timezone.utc)
        k2 = datetime(2025, 12, 10, 20, 0, tzinfo=timezone.utc)
        k3 = datetime(2026, 4, 12, 18, 0, tzinfo=timezone.utc)

        # 1. Insert not_started match -> 0 dirty_scopes, versions bumped, dirty_editions populated
        v0 = versions()
        mid = save("m_l3_1", status="not_started", kickoff_at=k1)
        self.assertEqual(dirty_kinds(), [])
        v1 = versions(mid)
        self.assertGreater(v1[f"competition_season:{cs}"], v0.get(f"competition_season:{cs}", 0))
        self.assertGreater(v1["home:1"], v0.get("home:1", 0))
        self.assertIn(f"match:{mid}", v1)
        self.assertIsNotNone(x("SELECT 1 FROM ops.dirty_editions WHERE competition_season_id=%s", (cs,)).fetchone())

        # 2. Reschedule kickoff_at -> 0 dirty_scopes, versions bumped
        x("DELETE FROM ops.dirty_editions WHERE competition_season_id=%s", (cs,))
        save("m_l3_1", status="not_started", kickoff_at=k2)
        self.assertEqual(dirty_kinds(), [])
        v2 = versions(mid)
        self.assertGreater(v2[f"match:{mid}"], v1[f"match:{mid}"])
        self.assertIsNotNone(x("SELECT 1 FROM ops.dirty_editions WHERE competition_season_id=%s", (cs,)).fetchone())

        # 3. Postpone -> 0 dirty_scopes, versions bumped
        save("m_l3_1", status="postponed", kickoff_at=k2)
        self.assertEqual(dirty_kinds(), [])
        v3 = versions(mid)
        self.assertGreater(v3[f"match:{mid}"], v2[f"match:{mid}"])

        # 4. Live in_play transitions & live score tick -> 0 dirty_scopes, versions bumped + dirty_editions populated
        x("DELETE FROM ops.dirty_editions WHERE competition_season_id=%s", (cs,))
        save("m_l3_1", status="in_play", home_score=1, away_score=0, kickoff_at=k2)
        save("m_l3_1", status="in_play", home_score=2, away_score=0, kickoff_at=k2)
        self.assertEqual(dirty_kinds(), [])
        v4 = versions(mid)
        self.assertGreater(v4[f"match:{mid}"], v3[f"match:{mid}"])
        self.assertIsNotNone(x("SELECT 1 FROM ops.dirty_editions WHERE competition_season_id=%s", (cs,)).fetchone())

        # 5. Finish match -> MUST enqueue both team_season dirty_scopes, whose pass writes the table (test_final_whistle.py)!
        save("m_l3_1", status="finished", home_score=2, away_score=1, kickoff_at=k2)
        self.assertEqual(dirty_kinds(), ["team_season", "team_season"])

        # 6. Post-match score correction on finished match -> MUST enqueue dirty_scopes!
        x("DELETE FROM ops.dirty_scopes WHERE competition_season_id=%s", (cs,))
        save("m_l3_1", status="finished", home_score=3, away_score=1, kickoff_at=k2)
        self.assertEqual(dirty_kinds(), ["competition_season", "team_season", "team_season"])

        # 6b. The attendance filled in after the match: no aggregate reads it -> 0 dirty_scopes, versions still bumped
        x("DELETE FROM ops.dirty_scopes WHERE competition_season_id=%s", (cs,))
        before = versions(mid)
        save("m_l3_1", status="finished", home_score=3, away_score=1, kickoff_at=k2, attendance=41234)
        self.assertEqual(dirty_kinds(), [])
        self.assertEqual({k for k, v in versions(mid).items() if v > before[k]}, set(before))

        # 7. Transition finished -> canceled -> MUST enqueue dirty_scopes (live_status was finished)!
        x("DELETE FROM ops.dirty_scopes WHERE competition_season_id=%s", (cs,))
        save("m_l3_1", status="canceled", home_score=None, away_score=None, kickoff_at=k2)
        self.assertEqual(dirty_kinds(), ["competition_season", "team_season", "team_season"])

        # 8. Direct not_started -> awarded on a distinct return fixture -> MUST enqueue dirty_scopes!
        x("DELETE FROM ops.dirty_scopes WHERE competition_season_id=%s", (cs,))
        mid2 = save("m_l3_2", home_team_id="t_l3_away", away_team_id="t_l3_home", status="not_started", match_date=date(2026, 4, 12), kickoff_at=k3)
        self.assertNotEqual(mid2, mid)
        self.assertEqual(dirty_kinds(), [])
        save("m_l3_2", home_team_id="t_l3_away", away_team_id="t_l3_home", status="awarded", home_score=3, away_score=0, match_date=date(2026, 4, 12), kickoff_at=k3)
        self.assertEqual(dirty_kinds(), ["competition_season", "team_season", "team_season"])

    def test_4_probable_sheets_signature_sensitivity_and_zero_spill(self):
        from vega import probable

        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            for tid in (801, 802):
                x("INSERT INTO core.teams(id, name) VALUES (%s, %s)", (tid, f"Prob Team {tid}"))
            for pid in range(8001, 8014):
                x("INSERT INTO core.players(id, name) VALUES (%s, %s)", (pid, f"Prob Player {pid}"))
            x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, home_score, away_score, match_date)
                 VALUES (2001, 1, 2025, 'pitchapi', 'finished', 801, 802, 1, 0, '2025-11-20')""")
            x("""INSERT INTO core.lineups(season_id, match_id, team_id, side, formation, confirmed)
                 VALUES (2025, 2001, 801, 'home', '4-3-3', true),
                        (2025, 2001, 802, 'away', '4-4-2', false)""")
            for i in range(10):
                x(
                    "INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (2025, 2001, 801, %s, true)",
                    (8001 + i,),
                )
            x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (2025, 2001, 801, 8011, false), (2025, 2001, 801, 8012, false), (2025, 2001, 802, 8013, true)")

            def signature():
                return probable._sheets_signature(self.db, {2025: {(2001, 801), (2001, 802)}})

            sig0 = signature()
            self.assertEqual(signature(), sig0)

            # 1. Starter toggle 10 -> 11
            x("UPDATE core.lineup_players SET is_starter=true WHERE season_id=2025 AND match_id=2001 AND player_id=8011")
            sig1 = signature()
            self.assertNotEqual(sig1, sig0, "is_starter 10->11 toggle must change the signature")

            # 2. Player swap keeping exact same starter count (11)
            x("UPDATE core.lineup_players SET is_starter=false WHERE season_id=2025 AND match_id=2001 AND player_id=8011")
            x("UPDATE core.lineup_players SET is_starter=true WHERE season_id=2025 AND match_id=2001 AND player_id=8012")
            sig2 = signature()
            self.assertNotEqual(sig2, sig1, "starter swap at constant count must change the signature")

            # 3. A match revised, its sheet the same
            x("UPDATE core.matches SET revision=revision+1 WHERE id=2001")
            self.assertNotEqual(signature(), sig2, "a revised match must change the signature")

            # 4. One change at a time in each table read: what SHEETS_BY_SEASON gives changes, so does the signature.
            x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played) VALUES (2025, 2001, 801, 8001, 90), (2025, 2001, 801, 8011, 0)")
            x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, position, position_side, sub_position)
                 VALUES (2025, 2001, 801, 8001, 'Goalkeeper', NULL, NULL), (2025, 2001, 801, 8002, 'Defender', 'Left', NULL)""")
            at = "WHERE season_id=2025 AND match_id=2001 AND player_id="

            def sheets():
                return sorted(map(repr, x(probable.SHEETS_BY_SEASON, ([2001, 2001], [801, 802], 2025, 2025)).fetchall()))

            changes = [f"UPDATE core.lineup_players SET {column} {at}8002" for column in (
                "position_id=33", "position_id=NULL", "position_id=0", "pitch_x=0.25", "pitch_x=NULL", "pitch_y=0.25", "pitch_y=NULL",
                "shirt_number=0", "shirt_number=12", "shirt_number=NULL", "is_starter=false")]
            changes += [
                # Two starters exchange their shirts, their places: each row changes, no value comes or goes.
                f"UPDATE core.lineup_players SET shirt_number=player_id-8000, pitch_x=0.1, pitch_y=(player_id-8000)::real/16 {at[:-10]}team_id=801",
                f"UPDATE core.lineup_players SET shirt_number=11-(player_id-8000) {at[:-10]}player_id IN (8005, 8006)",
                f"UPDATE core.lineup_players SET pitch_y=(16-(player_id-8000))::real/16 {at[:-10]}player_id IN (8007, 8009)",
                f"UPDATE core.lineup_players SET team_id=802 {at}8010",
                f"DELETE FROM core.lineup_players {at}8012",
                f"UPDATE core.player_match_stats SET minutes_played=1 {at}8011",
                f"UPDATE core.player_match_stats SET minutes_played=NULL {at}8011",
                f"DELETE FROM core.player_match_stats {at}8001",
                "INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played) VALUES (2025, 2001, 801, 8001, 45)",
                f"UPDATE core.opta_lineup_details SET position='Wing Back' {at}8002",
                f"UPDATE core.opta_lineup_details SET position_side='Right' {at}8002",
                f"UPDATE core.opta_lineup_details SET position_side=NULL, sub_position='Right' {at}8002",
                f"UPDATE core.opta_lineup_details SET team_id=802 {at}8002",
                f"UPDATE core.opta_lineup_details SET position='', position_side='Defender' {at}8001",
                f"DELETE FROM core.opta_lineup_details {at}8001",
                "DELETE FROM core.lineup_players WHERE season_id=2025 AND match_id=2001 AND team_id=801",
                "DELETE FROM core.lineup_players WHERE season_id=2025 AND match_id=2001",
            ]
            for change in changes:
                with self.subTest(change=change):
                    was, signed = sheets(), signature()
                    self.assertGreater(x(change).rowcount, 0)
                    self.assertNotEqual(sheets(), was, "a change that SHEETS_BY_SEASON does not see proves nothing")
                    self.assertNotEqual(signature(), signed)
            # What it does not read moves nothing: a goal, an order on the sheet, a rewrite of the same values.
            still = signature()
            x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals) VALUES (2025, 2001, 801, 8003, 0, 0)")
            x(f"UPDATE core.player_match_stats SET goals=2, updated_at=now() {at}8003")
            x("UPDATE core.opta_lineup_details SET formation_place=4, updated_at=now() WHERE season_id=2025 AND match_id=2001")
            self.assertEqual(signature(), still)

            # 5. Hashed in the base without a temporary block, each table read once for the match and not once a player.
            x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) SELECT 2025, 2001, 801, p, true FROM generate_series(8001, 8011) p")
            asked = []

            class Recorder:
                def execute(recorder, query, params=None):
                    asked.append((query, params))
                    return x(query, params)

            probable._sheets_signature(Recorder(), {2025: {(2001, 801), (2001, 802)}})
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + asked[0][0], asked[0][1]).fetchone()[0][0]["Plan"]
            nodes = list(_walk_plan(plan))
            self.assertEqual(
                sum(n.get("Temp Written Blocks", 0) for n in nodes),
                0,
                "the signature must not spill temp blocks to disk",
            )
            for setting in ("enable_seqscan", "enable_hashjoin", "enable_mergejoin", "enable_material", "enable_memoize"):
                x(f"SET LOCAL {setting} = off")  # as on whole seasons, where an index is the way in
            nodes = list(_walk_plan(x("EXPLAIN (ANALYZE, FORMAT JSON) " + asked[0][0], asked[0][1]).fetchone()[0][0]["Plan"]))
            reads = [(n["Relation Name"], n["Actual Loops"]) for n in nodes if n.get("Relation Name", "").startswith(("lineup_players", "player_match_stats", "opta_lineup"))]
            self.assertEqual(len(reads), 3, reads)
            self.assertEqual({loops for _, loops in reads}, {1}, reads)


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class ConcededSidesTest(unittest.TestCase):
    """Orenburg – CSKA as the provider gave it (fixtures/match_m_08LEIz): CSKA's left wing-back, Krugovoy (59, on the left of the
    pitch: 0.11), made 0.27 xG + xA; its right one, Azzi (51, 0.89), 0.10. Read before the team has a row, then as calculated."""

    CONCEDED = {"LB": 0.27, "RB": 0.10}

    def setUp(self):
        from vega.normalize import normalize_family
        self.db = open_audit_database(DSN, "agg", self.addCleanup)
        load = lambda name: json.loads((FIXTURES / "match_m_08LEIz" / f"{name}.json").read_text())
        store = Store(self.db)
        match = load("date")["matches"][0]
        with self.db.transaction():
            store.season("2026/2027")
            league = dict(match["league"], country_code="RUS", seasons=[match["season"]], season=match["season"])
            store.save_references(normalize_family("league", league), family="league")
            self.edition, _ = store.edition(store.resolve("competition", match["league"]["id"]), match["season"])
            store.save_matches(normalize_family("summary", load("match")["data"], match_id="m_08LEIz"), self.edition, family="summary")
        self.match, self.home = store.resolve("match", "m_08LEIz"), store.resolve("team", load("lineups")["data"]["home_team"]["id"])
        for family, name in (("lineups", "lineups"), ("player_stats", "players")):
            batch = normalize_family(name, load(name)["data"], match_id="m_08LEIz")
            store.save_family(self.match, family, batch)

    def conceded(self):
        return {slot: round(v, 2) for slot, v in self.db.execute(
            "SELECT slot, xg + xa FROM agg.team_conceded_by_position WHERE team_id=%s AND slot IN ('LB', 'RB')", (self.home,)).fetchall()}

    def check(self):
        self.db.execute("DELETE FROM agg.team_conceded_by_position")
        bundle = self.db.execute("SELECT api.match_preview_bundle(%s)", (self.match,)).fetchone()[0]
        self.assertEqual({r["slot"]: round(r["xg"] + r["xa"], 2) for r in bundle["defensive_weak_spots"]
                          if r["side"] == "home" and r["slot"] in ("LB", "RB")}, self.CONCEDED)
        preview_insights.refresh_competition_season(self.db, self.edition, 2026)
        self.assertEqual(self.conceded(), self.CONCEDED)

    def test_1_the_providers_codes_run_from_the_right_to_the_left(self):
        self.check()
        # A line-up without places (0, 0): the provider's codes still.
        self.db.execute("UPDATE core.lineup_players SET pitch_x = 0, pitch_y = 0")
        self.check()

    def test_2_optas_codes_run_from_the_left_to_the_right(self):
        x = self.db.execute
        # Its codes beside the provider's places: Wellington – Macarthur, 22 Nov 2026 (38 at 0.88, 32 at 0.13).
        x("UPDATE core.lineup_players SET position_id = 110 - position_id WHERE position_id IN (51, 59)")
        self.check()
        # Its sheet, on a match it owns: the sides it names, whatever the line-up's codes.
        x("UPDATE core.lineup_players SET position_id = 110 - position_id WHERE position_id IN (51, 59)")
        x("UPDATE core.matches SET source = 'opta'")
        x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, position, position_side)
             SELECT season_id, match_id, team_id, player_id, 'Wing Back', CASE position_id WHEN 51 THEN 'Right' ELSE 'Left' END
             FROM core.lineup_players WHERE position_id IN (51, 59)""")
        self.check()

    def test_3_the_rows_in_place_are_corrected_by_the_migration(self):
        x = self.db.execute
        args = {"cs": self.edition, "sid": 2026, "all": True, "teams": []}
        former, changed = re.subn(r"CASE WHEN \(ps\.lp_position_id.*?END AS lp_pos", "ps.lp_position_id AS lp_pos",
                                  preview_insights.CONCEDED_BY_POSITION_SQL, flags=re.S)
        self.assertEqual(changed, 1)
        migration = (ROOT / "sql" / "278_preview_provider_sides.sql").read_text()
        correction = migration[migration.index("\nUPDATE agg.team_conceded_by_position"):]
        rows = "SELECT team_id, slot, matches, goals, assists, gi, round(xg::numeric, 6), round(xa::numeric, 6), xt FROM agg.team_conceded_by_position ORDER BY 1, 2"
        preview_insights.refresh_competition_season(self.db, self.edition, 2026)
        calculated = x(rows).fetchall()
        x(former, args)
        self.assertEqual(self.conceded(), {"LB": 0.10, "RB": 0.27})
        x(correction)  # no match to come: nobody reads them
        self.assertEqual(self.conceded(), {"LB": 0.10, "RB": 0.27})
        x("""INSERT INTO core.matches(competition_season_id, season_id, source, status, home_team_id, away_team_id, match_date)
             SELECT competition_season_id, season_id, source, 'not_started', away_team_id, home_team_id, '2027-04-10' FROM core.matches""")
        x(correction)
        self.assertEqual(x(rows).fetchall(), calculated)
        # Opta owns a match of the team: its sides were already right, only the calculation can tell the two apart.
        x("UPDATE core.matches SET source = 'opta' WHERE id = %s", (self.match,))
        x(correction)
        self.assertEqual(x(rows).fetchall(), calculated)


if __name__ == "__main__":
    unittest.main()
