"""Season aggregates on a hand-built league whose every expected value is known."""

import math, os, re, sys, unittest
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    import psycopg
except ImportError:
    psycopg = None
DSN = os.environ.get("VEGA_V2_AGG_TEST_DSN")

from vega.metric_catalog import NOT_METRICS, PLAYER_METRICS, TEAM_METRICS
from template_base import fresh


def xpts(a, b):
    """Independent Poisson model, same as club-scout.js outcomeChances."""
    pa = [math.exp(-max(a, 0.01)) * max(a, 0.01) ** i / math.factorial(i) for i in range(11)]
    pb = [math.exp(-max(b, 0.01)) * max(b, 0.01) ** j / math.factorial(j) for j in range(11)]
    win = sum(pa[i] * pb[j] for i in range(11) for j in range(11) if i > j)
    draw = sum(pa[i] * pb[i] for i in range(11))
    return 3 * win + draw


@unittest.skipUnless(DSN and psycopg, "requires disposable local agg DB and psycopg")
class LeagueFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_agg_test":
            raise RuntimeError("dedicated local agg DB required")
        from vega.store import connect_local, Store

        cls.db = connect_local(DSN)
        if cls.db.execute(
            "SELECT to_regnamespace('core') IS NULL AND to_regnamespace('agg') IS NULL AND to_regnamespace('ops') IS NULL"
        ).fetchone()[0] is not True:
            raise RuntimeError("test DB must be empty")
        cls.db = fresh(DSN, cls.db)
        with cls.db.transaction():
            Store(cls.db).season("2025/2026")
        cls.build()

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("DROP SCHEMA IF EXISTS api,ops,agg,core CASCADE")
        cls.db.close()

    @classmethod
    def build(cls):
        x = cls.db.execute
        x("INSERT INTO core.competitions(id,name) VALUES(1,'League')")
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(1,1,2025,'2025/2026')")
        x("INSERT INTO core.teams(id,name) VALUES(1,'Alpha'),(2,'Bravo'),(3,'Charlie')")
        x("INSERT INTO core.players(id,name) VALUES(10,'Ten'),(11,'Eleven')")
        x("INSERT INTO core.rounds(id,competition_season_id,name,stage) VALUES(1,1,'Matchday 1','regular'),(2,1,'Final','final')")
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,round_id,status,home_team_id,away_team_id,home_score,away_score) VALUES
            (1,1,2025,'pitchapi',1,'finished',1,2,2,1),
            (2,1,2025,'pitchapi',1,'finished',2,3,0,0),
            (3,1,2025,'pitchapi',1,'finished',3,1,1,3),
            (4,1,2025,'pitchapi',1,'not_started',1,3,NULL,NULL),
            (5,1,2025,'pitchapi',2,'finished',1,3,0,4)""")
        x("""INSERT INTO core.match_coverage(season_id,match_id,events) VALUES
            (2025,1,'ok'),(2025,2,'ok'),(2025,3,'unavailable'),(2025,4,'pending'),(2025,5,'unavailable')""")
        x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,passes,accurate_passes,possession_pct) VALUES
            (2025,1,1,'all',1.8,400,340,55),(2025,1,2,'all',0.9,300,240,45),
            (2025,2,2,'all',NULL,350,280,50),(2025,2,3,'all',0.5,350,290,50),
            (2025,3,3,'all',1.0,250,200,40),(2025,3,1,'all',2.2,450,400,60)""")
        x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,goals,xg,accurate_passes,accurate_passes_total,top_speed_kmh) VALUES
            (2025,1,1,10,90,1,0.8,40,50,31.5),
            (2025,3,1,10,45,2,NULL,20,NULL,33.0),
            (2025,1,2,11,90,1,0.4,30,40,NULL)""")
        x("""INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter) VALUES
            (2025,1,1,10,true),(2025,3,1,10,false),(2025,1,2,11,true)""")
        x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,period,score_home,score_away) VALUES
            (2025,1,1,1,'goal',10,'first_half',1,0),(2025,1,2,2,'goal',35,'first_half',1,1),(2025,1,1,3,'goal',80,'second_half',2,1)""")

    def player(self, pid, *cols):
        return self.db.execute(
            f"SELECT {','.join(cols)} FROM agg.player_season_stats WHERE player_id=%s AND competition_season_id=1", (pid,)
        ).fetchone()

    def team(self, tid, *cols):
        return self.db.execute(
            f"SELECT {','.join(cols)} FROM agg.team_season_stats WHERE team_id=%s AND competition_season_id=1", (tid,)
        ).fetchone()


class CalculatorTest(LeagueFixture):
    def test_1_catalog_covers_every_numeric_source_column(self):
        known = {}
        for m in (*PLAYER_METRICS, *TEAM_METRICS):
            known.setdefault(m.table, set()).add(m.column)
        for table in ("player_match_stats", "player_match_advanced", "team_match_stats", "team_match_advanced"):
            numeric = {
                c for (c,) in self.db.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema='core' AND table_name=%s AND data_type IN ('smallint','integer','real','double precision','numeric')",
                    (table,),
                )
            } - {"season_id", "match_id", "team_id", "player_id"}
            full = "core." + table
            missing = numeric - known.get(full, set()) - NOT_METRICS[full]
            self.assertEqual(missing, set(), table)

    def test_1b_every_metric_has_a_definition(self):
        from vega.metric_catalog import PLAYER_RATIOS, TEAM_RATIOS

        expected = len(PLAYER_METRICS) + len(TEAM_METRICS) + len(PLAYER_RATIOS) + len(TEAM_RATIOS)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM agg.metric_definitions WHERE source_family <> 'derived'").fetchone()[0], expected
        )
        # The club indicators of api.team_season, minus the two keys that are also raw metrics.
        from vega.models import TEAM_INDICATORS

        self.assertEqual(
            self.db.execute("SELECT count(*) FROM agg.metric_definitions WHERE source_family = 'derived'").fetchone()[0],
            len(TEAM_INDICATORS) - 2,
        )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM agg.metric_definitions WHERE label_fr IS NOT NULL").fetchone()[0],
            len(TEAM_INDICATORS) + 27,
        )
        self.assertEqual(
            self.db.execute("SELECT aggregation,numerator_key,denominator_key FROM agg.metric_definitions WHERE entity_type='team' AND key='ppda'").fetchone(),
            ("ratio", "opponent_passes", "defensive_actions"),
        )

    def test_2_full_refresh(self):
        from vega.calculator import refresh_competition_season

        refresh_competition_season(self.db, 1)
        # Player 10: xG exists on 90 of 135 minutes, so xG/90 = 0.8, never 0.8/135*90.
        apps, starts, minutes, goals, goals_n, goals_min, xg, xg_n, xg_min = self.player(
            10, "appearances", "starts", "minutes", "goals_sum", "goals_n", "goals_min", "xg_sum", "xg_n", "xg_min"
        )
        self.assertEqual((apps, starts, minutes, goals, goals_n, goals_min), (2, 1, 135, 3, 2, 135))
        self.assertAlmostEqual(xg, 0.8, places=5)
        self.assertEqual((xg_n, xg_min), (1, 90))
        num, den, n = self.player(10, "pass_completion_num", "pass_completion_den", "pass_completion_n")
        self.assertEqual((num, den, n), (40, 50, 1))
        self.assertAlmostEqual(self.player(10, "top_speed_kmh_max")[0], 33.0, places=4)
        # Team Alpha: the final is excluded from the standings, not from the season totals.
        matches, won, gf, ga, pts, cs, xp, xpm = self.team(
            1, "matches", "won", "goals_for", "goals_against", "points", "clean_sheets", "xpts", "xpts_matches"
        )
        self.assertEqual((matches, won, gf, ga, pts, cs), (3, 2, 5, 6, 6, 0))
        self.assertAlmostEqual(xp, xpts(1.8, 0.9) + xpts(2.2, 1.0), places=3)
        self.assertEqual(xpm, 2)
        self.assertAlmostEqual(self.team(1, "for_xg_sum")[0], 4.0, places=4)
        self.assertEqual(self.team(1, "for_xg_n")[0], 2)
        self.assertAlmostEqual(self.team(1, "against_xg_sum")[0], 1.9, places=4)
        # Bravo has no xG in match 2: one xPts match only.
        self.assertEqual(self.team(2, "xpts_matches")[0], 1)
        num, den = self.team(1, "for_pass_completion_num", "for_pass_completion_den")
        self.assertEqual((num, den), (740, 850))
        self.assertEqual(self.team(1, "for_possession_pct_n")[0], 2)
        standings = self.db.execute(
            "SELECT team_id,position,played,points FROM agg.standings WHERE competition_season_id=1 ORDER BY position"
        ).fetchall()
        self.assertEqual(standings, [(1, 1, 2, 6), (2, 2, 2, 1), (3, 3, 2, 1)])

    def test_2b_unplayed_statistics_leave_the_whole_player_season_unchanged(self):
        from vega.calculator import PLAYER_SQL

        x = self.db.execute
        args = dict(cs=1, sid=2025, players=[], teams=[], all=True)
        with self.db.transaction(force_rollback=True):
            x("INSERT INTO core.players(id,name) VALUES(12,'Advanced only')")
            x("""INSERT INTO core.player_match_advanced
                 (season_id,match_id,team_id,player_id,minutes_played,passes,pass_accuracy,take_ons_won,take_ons)
                 VALUES(2025,1,1,10,90,50,80,2,3),(2025,1,1,12,45,20,75,1,2)""")
            x(PLAYER_SQL, args)
            self.assertEqual(self.player(10, "adv_passes_sum", "adv_pass_accuracy_w", "adv_take_on_success_n"), (50, 50, 1))
            self.assertEqual(self.player(12, "appearances", "minutes"), (1, 45))
            x("CREATE TEMP TABLE played AS SELECT * FROM agg.player_season_stats")
            x("""INSERT INTO core.player_match_stats
                 (season_id,match_id,team_id,player_id,minutes_played,goals,xg,accurate_passes,accurate_passes_total,top_speed_kmh)
                 VALUES(2025,5,1,10,NULL,1,1.2,75,76,45),(2025,2,2,11,0,0,0,0,0,50),
                       (2025,5,1,12,0,0,0,0,0,0)""")
            x("""INSERT INTO core.player_match_advanced
                 (season_id,match_id,team_id,player_id,minutes_played,passes,pass_accuracy,take_ons_won,take_ons)
                 VALUES(2025,5,1,10,NULL,80,75,3,5),(2025,2,2,11,0,10,50,1,2)""")
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + PLAYER_SQL, args).fetchone()[0][0]["Plan"]
            self.assertEqual(x("""SELECT count(*) FROM (
                                    (TABLE played EXCEPT ALL TABLE agg.player_season_stats)
                                    UNION ALL (TABLE agg.player_season_stats EXCEPT ALL TABLE played)
                                  ) differences""").fetchone()[0], 0)
            self.assertEqual(plan["Temp Written Blocks"], 0)
            partitions = set()
            todo = [plan]
            while todo:
                node = todo.pop()
                todo.extend(node.get("Plans", []))
                relation = node.get("Relation Name", "")
                if relation.startswith(("player_match_stats", "player_match_advanced", "lineup_players")):
                    partitions.add(relation)
                    rows = node["Actual Rows"] + node.get("Rows Removed by Filter", 0)
                    self.assertLessEqual(rows * node["Actual Loops"], 25, relation)
            self.assertEqual(partitions, {"player_match_stats_s2025", "player_match_advanced_s2025", "lineup_players_s2025"})
            versions = "SELECT player_id, xmin, ctid, updated_at FROM agg.player_season_stats ORDER BY player_id"
            before = x(versions).fetchall()
            self.assertEqual(x(PLAYER_SQL, args).rowcount, 0)
            self.assertEqual(x(versions).fetchall(), before)

    def test_3_dirty_scopes_are_processed_and_published(self):
        from vega.calculator import process_dirty

        self.db.execute("UPDATE core.matches SET home_score=2,away_score=2 WHERE id=1")
        self.db.execute("DELETE FROM core.player_match_stats WHERE player_id=11")
        self.db.execute(
            "INSERT INTO ops.dirty_scopes(scope_kind,player_id,team_id,competition_season_id) VALUES('player_season',11,2,1),('team_season',NULL,1,1),('competition_season',NULL,NULL,1)"
        )
        self.assertEqual(process_dirty(self.db), 3)
        # Only the edition's cohorts (1 club + 4 position groups) remain, queued for the models.
        self.assertEqual(
            self.db.execute("SELECT scope_kind::text, count(*) FROM ops.dirty_scopes GROUP BY 1").fetchall(), [("cohort", 5)]
        )
        self.assertIsNone(self.player(11, "minutes"))
        self.assertEqual(self.team(1, "drawn", "points"), (1, 4))
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM ops.resource_versions WHERE published_at IS NOT NULL").fetchone()[0], 3
        )

    def test_3b_scopes_are_cleared_in_the_order_the_collector_marks_them(self):
        from vega.calculator import process_dirty
        from vega.store import dirty_scope_order

        # Queued oldest first in the reverse of the collector's order of marking.
        queued = [("team_season", None, 2), ("team_season", None, 1), ("player_season", 11, 2), ("player_season", 10, 1), ("competition_season", None, None)]
        for age, (kind, player, team) in enumerate(queued):
            self.db.execute(
                "INSERT INTO ops.dirty_scopes(scope_kind,player_id,team_id,competition_season_id,queued_at) VALUES(%s,%s,%s,1,now() - make_interval(secs => %s))",
                (kind, player, team, 100 - age),
            )
        scopes = {
            row[0]: row[1:]
            for row in self.db.execute("SELECT id,scope_kind::text,player_id,team_id FROM ops.dirty_scopes WHERE scope_kind<>'cohort'")
        }
        cleared = []

        class Recorder:
            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def execute(self, query, params=None, **kwargs):
                if isinstance(query, str) and query.startswith("DELETE FROM ops.dirty_scopes"):
                    cleared.append(scopes[params[0]])
                return self._conn.execute(query, params, **kwargs)

        self.assertEqual(process_dirty(Recorder(self.db)), 5)
        self.assertEqual(len(cleared), 5)
        self.assertEqual(cleared, sorted(cleared, key=lambda scope: dirty_scope_order(*scope)))
        self.assertEqual(cleared[0], ("competition_season", None, None))
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM ops.dirty_scopes WHERE scope_kind<>'cohort'").fetchone()[0], 0
        )

    def test_4_formulas_without_a_denominator_have_no_value(self):
        self.assertEqual(
            self.db.execute("SELECT core.pct(3,0), core.per90(1,0), core.age_on('2000-06-15','2026-06-14')").fetchone(),
            (None, None, 25),
        )


class ScopedRebuildTest(LeagueFixture):
    def test_upgrading_a_peers_odds_must_preserve_its_history(self):
        from vega.calculator import refresh_competition_season

        x = self.db.execute
        for gap in (None, "fixture", "xg"):
            with self.subTest(gap=gap), self.db.transaction(force_rollback=True):
                refresh_competition_season(self.db, 1)
                cols = ("matches", "points", "xpts_matches", "xpts", "xw_total", "xd_total", "xl_total")
                complete = self.team(1, *cols)
                self.assertEqual(complete[:3], (3, 6, 2))
                self.assertNotIn(None, complete)
                x("""UPDATE agg.team_season_stats SET xw_total=NULL, xd_total=NULL, xl_total=NULL
                     WHERE competition_season_id=1 AND team_id=1""")
                if gap == "fixture":
                    x("DELETE FROM core.matches WHERE season_id=2025 AND id=5")
                elif gap == "xg":
                    x("UPDATE core.team_match_stats SET xg=NULL WHERE season_id=2025 AND match_id=3")
                old = self.team(1, *cols, "xmin", "ctid")
                x("SET LOCAL ROLE vega_calc")
                refresh_competition_season(self.db, 1, teams=[2])
                current = self.team(1, *cols, "xmin", "ctid")
                if gap:
                    self.assertEqual(current, old)
                else:
                    self.assertEqual(current[:-2], complete)
                refresh_competition_season(self.db, 1, teams=[2])
                self.assertEqual(self.team(1, *cols, "xmin", "ctid"), current)
                # A correction explicitly targeting the club is still authoritative.
                if gap:
                    refresh_competition_season(self.db, 1, teams=[1])
                    self.assertEqual(self.team(1, "matches", "xpts_matches"), (2, 2) if gap == "fixture" else (3, 1))

    def test_automatic_support_changes_must_not_erase_an_unrelated_appearance(self):
        from vega import calculator

        for daily, gone in ((True, False), (False, False), (False, True)):
            with self.subTest(daily=daily, gone=gone), self.db.transaction(force_rollback=True):
                x = self.db.execute
                x("UPDATE core.player_match_stats SET touches=20 WHERE season_id=2025")
                calculator.refresh_competition_season(self.db, 1)
                cols = ("appearances", "minutes", "xmin", "ctid")
                before = self.player(10, *cols)
                self.assertEqual(before[:2], (2, 135))
                x("DELETE FROM core.player_match_stats WHERE season_id=2025 AND player_id=10 AND (%s OR match_id=3)", (gone,))
                x("""UPDATE core.player_match_stats SET big_chances_created=1, minutes_played=%s
                     WHERE season_id=2025 AND match_id=1 AND player_id=11""", (90 if daily else 70,))
                x("SET LOCAL ROLE vega_calc")
                if daily:
                    calculator.refresh_daily_player_list(self.db, 1, 2025)
                else:
                    calculator.refresh_competition_season(self.db, 1, players=[(11, 2)], teams=[])
                self.assertEqual(self.player(11, "big_chances_created_n", "minutes"), (1, 90 if daily else 70))
                self.assertEqual(self.player(10, *cols), before)
                # A direct player correction or a full rebuild may remove the prior appearance.
                if gone:
                    calculator.refresh_competition_season(self.db, 1)
                    self.assertIsNone(self.player(10, *cols))
                else:
                    calculator.refresh_competition_season(self.db, 1, players=[(10, 1)], teams=[])
                    self.assertEqual(self.player(10, *cols)[:2], (1, 90))

    def test_coverage_guards_preserve_complete_results_and_skip_noops(self):
        from vega import calculator

        common = {"cs": 1, "sid": 2025}
        for table, sql, args, reset in (
            ("team_season_stats", calculator._TEAM_WITH_PEERS_SQL,
             {"all": False, "teams": [1, 2, 3], "requested": [2]}, "xw_total=NULL"),
            ("player_season_stats", calculator._PLAYER_WITH_PEERS_SQL,
             {"all": True, "players": [], "teams": []}, "minutes=0"),
        ):
            with self.subTest(table=table), self.db.transaction(force_rollback=True):
                x = self.db.execute
                calculator.refresh_competition_season(self.db, 1)
                saved = f"SELECT to_jsonb(s)-'updated_at' FROM agg.{table} s WHERE competition_season_id=1"
                x("CREATE TEMP TABLE expected ON COMMIT DROP AS " + saved)
                x(f"UPDATE agg.{table} SET {reset} WHERE competition_season_id=1")
                plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, common | args).fetchone()[0][0]["Plan"]
                self.assertEqual(plan["Temp Written Blocks"], 0)
                nodes = [plan]
                while nodes:
                    node = nodes.pop()
                    nodes.extend(node.get("Plans", []))
                    name = node.get("Relation Name", "")
                    if node["Actual Loops"] and re.search(r"_s[0-9]{4}$", name):
                        self.assertTrue(name.endswith("_s2025"), name)
                        scanned = node["Actual Rows"] + node.get("Rows Removed by Filter", 0)
                        self.assertLessEqual(scanned * node["Actual Loops"], 50, name)
                for a, b in ((saved, "TABLE expected"), ("TABLE expected", saved)):
                    self.assertEqual(x(f"({a}) EXCEPT ALL ({b})").fetchall(), [])
                marks = f"SELECT xmin, ctid, updated_at FROM agg.{table} WHERE competition_season_id=1 ORDER BY ctid"
                before = x(marks).fetchall()
                self.assertEqual(x(sql, common | args).rowcount, 0)
                self.assertEqual(x(marks).fetchall(), before)

    def test_a_worker_that_finished_before_the_lock_already_published_the_edition(self):
        from vega import calculator
        from vega.store import connect_local

        db = self.db
        db.execute("INSERT INTO ops.dirty_scopes(scope_kind, competition_season_id) VALUES('competition_season', 1)")
        published = "SELECT version FROM ops.resource_versions WHERE resource_kind='competition_season' AND resource_id=1"
        versions = []
        with connect_local(DSN) as other:
            class Interleave:
                def __getattr__(self, attr):
                    return getattr(db, attr)

                def execute(self, query, params=None, **kwargs):
                    if not versions and "pg_try_advisory_xact_lock(92002" in query:
                        count = calculator.process_dirty(other)
                        versions.append((count, other.execute(published).fetchone()[0]))
                    return db.execute(query, params, **kwargs)

            resumed = calculator.process_dirty(Interleave())
        self.assertEqual(versions, [(1, db.execute(published).fetchone()[0])])
        self.assertEqual(resumed, 0)
        self.assertEqual(calculator.process_dirty(db), 0)


class ApiViewTest(LeagueFixture):
    """The api views read the same hand-built league after a full refresh."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from vega.calculator import refresh_competition_season

        refresh_competition_season(cls.db, 1)

    def one(self, query, params=()):
        return self.db.execute(query, params).fetchone()

    @staticmethod
    def views_the_migrations_define(schema):
        """The views of `schema` after every migration, read in their files' text: created, less those dropped by name since."""
        found = set()
        for path in sorted((ROOT / "sql").glob("*.sql")):
            text = re.sub(r"/\*.*?\*/|--[^\n]*", " ", path.read_text(encoding="utf-8"), flags=re.S)
            for verb, names in re.findall(r"\b(CREATE|DROP)\s+(?:OR\s+REPLACE\s+)?VIEW\s+(?:IF\s+EXISTS\s+)?([^;(]*)", text, flags=re.I):
                if verb.upper() == "CREATE":
                    found.update(re.findall(rf"^{schema}\.\w+", names))
                else:
                    found.difference_update(re.findall(rf"\b{schema}\.\w+", names))
        return found

    def test_every_view_answers(self):
        views = [r[0] for r in self.db.execute(
            "SELECT table_schema||'.'||table_name FROM information_schema.views WHERE table_schema IN ('api','ops') ORDER BY 1"
        )]
        # By name, from the migrations themselves: a view one of them lost (a DROP … CASCADE) or that no file defines is named here.
        self.assertEqual({v for v in views if v.startswith("api.")}, self.views_the_migrations_define("api"))
        # The ops views one by one (FAILURE_MODES_OPTIMISATIONS.md GH171-o): freshness, backlog and coverage gaps (012),
        # live reliability (042), the statements' statistics (179), the private identity guards (247), the approved key corrections (251),
        # and the reviewed result-only league sheets shared with the collector (349).
        self.assertEqual(
            sorted(v for v in views if v.startswith("ops.")),
            ["ops.identity_blocked_entities", "ops.identity_corrected_keys", "ops.identity_guard_blocks", "ops.identity_live_decisions",
             "ops.identity_live_keys", "ops.league_sheet_scores", "ops.live_reliability", "ops.match_publication_gaps", "ops.statement_stats", "ops.v_backlog", "ops.v_coverage_gaps", "ops.v_freshness"],
        )
        preloaded = "pg_stat_statements" in self.one("SHOW shared_preload_libraries")[0]
        for view in views:
            if view == "ops.statement_stats" and not preloaded:
                # A server that does not preload the module (a local one; CI's does, as the base) refuses the read (GH171-c).
                with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                    self.db.execute(f"SELECT * FROM {view} LIMIT 5").fetchall()
                continue
            self.db.execute(f"SELECT * FROM {view} LIMIT 5").fetchall()

    def test_two_leg_round_needs_both_results(self):
        query = "SELECT legs,legs_played,winner_team_id,decided_by FROM api.cup_ties WHERE round_id=2"
        with self.db.transaction(force_rollback=True):
            self.assertEqual(self.one(query), (1, 1, 3, "score"))
            self.db.execute("UPDATE core.rounds SET is_two_legged=true WHERE id=2")
            self.db.execute("UPDATE core.matches SET leg=1 WHERE id=5")
            self.assertEqual(self.one(query), (1, 1, None, "pending"))
            self.db.execute("UPDATE core.matches SET round_id=2,leg=2 WHERE id=4")
            self.assertEqual(self.one(query), (2, 1, None, "pending"))
            self.db.execute("UPDATE core.matches SET status='finished',home_score=1,away_score=0 WHERE id=4")
            self.assertEqual(self.one(query), (2, 2, 3, "score"))
            self.db.execute("UPDATE core.matches SET leg=1 WHERE id=4")
            self.assertEqual(self.one(query), (2, 2, None, "pending"))
            self.db.execute("UPDATE core.matches SET leg=NULL WHERE id=4")
            self.assertEqual(self.one(query), (2, 2, 3, "score"))

    def test_shootout_uses_the_return_leg_without_kickoff_times(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse), self.db.transaction(force_rollback=True):
                self.db.execute("UPDATE core.rounds SET is_two_legged=true WHERE id=2")
                self.db.execute("DELETE FROM core.matches WHERE id=5")
                legs = [(6, 1, 3, "2026-03-01", None, None), (7, 3, 1, "2026-03-08", 4, 3)]
                for leg in reversed(legs) if reverse else legs:
                    self.db.execute("""INSERT INTO core.matches(id,home_team_id,away_team_id,match_date,
                        home_penalty_score,away_penalty_score,competition_season_id,season_id,source,
                        round_id,status,home_score,away_score)
                        VALUES (%s,%s,%s,%s,%s,%s,1,2025,'pitchapi',2,'finished',1,0)""", leg)
                query = "SELECT pens_a,pens_b,winner_team_id,decided_by FROM api.cup_ties WHERE round_id=2"
                self.assertEqual(self.one(query), (3, 4, 3, "penalties"))
                self.db.execute("UPDATE core.matches SET leg=id-5,match_date=NULL WHERE id IN (6,7)")
                self.assertEqual(self.one(query), (3, 4, 3, "penalties"))

    def test_shot_sides_must_belong_to_the_match(self):
        with self.db.transaction(force_rollback=True):
            self.db.execute("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,outcome,xg,is_own_goal) VALUES
                (2025,1,1,1,'goal',0.5,false),(2025,1,2,2,'miss',0.25,NULL),
                (2025,1,3,NULL,'miss',0.15,false),(2025,1,4,3,'goal',0.5,false),
                (2025,1,5,1,'goal',0.1,true)""")
            self.db.execute("SET LOCAL ROLE vega_read")
            rows = self.db.execute("""SELECT team_id,side,shots,xg,goals FROM api.team_shot_situations
                WHERE competition_season_id=1 AND season_id=2025 ORDER BY team_id,side""").fetchall()
            self.assertEqual(rows, [(1, "against", 1, 0.25, 0), (1, "for", 1, 0.5, 1),
                                    (2, "against", 1, 0.5, 1), (2, "for", 1, 0.25, 0)])

    def test_archive_counts_either_side_and_booking_points(self):
        with self.db.transaction(force_rollback=True):
            self.db.execute("""INSERT INTO core.footballdata_matches(file_key,row_number,division,season_id,
                match_date,home_name,away_name,home_goals,away_goals,home_shots,away_shots,
                home_booking_points,away_booking_points)
                SELECT 'E0/1920',n,'E0',2019,'2019-10-01','Home'||n,'Away',1,0,
                       CASE WHEN n=2 THEN 1 END,CASE WHEN n=3 THEN 0 END,
                       CASE WHEN n=4 THEN 10 END,CASE WHEN n=5 THEN 10 END
                FROM generate_series(2,6) n""")
            self.db.execute("SET LOCAL ROLE vega_read")
            self.assertEqual(self.one("""SELECT matches,with_stats,with_odds FROM api.archive_detail_coverage
                WHERE division='E0' AND season_id=2019"""), (5, 4, 0))

    def test_existing_results_and_scoped_reads(self):
        from test_classements_plans import explain, nodes

        with self.db.transaction(force_rollback=True):
            self.db.execute("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,outcome,xg,situation)
                VALUES (2025,1,1,1,'goal',0.5,'regular_play'),(2025,1,2,2,'miss',0.25,'from_corner')""")
            self.db.execute("""INSERT INTO core.footballdata_matches(file_key,row_number,division,season_id,
                match_date,home_name,away_name,home_goals,away_goals,home_shots,away_shots)
                VALUES ('E0/1920',2,'E0',2019,'2019-10-01','Home','Away',1,0,9,10)""")
            for source, view, scope in (
                ("012_api_views.sql", "cup_ties", "round_id=2"),
                ("012_api_views.sql", "team_shot_situations", "season_id=2025 AND competition_season_id=1"),
                ("140_football_data.sql", "archive_detail_coverage", "division='E0' AND season_id=2019"),
            ):
                old = (ROOT / "sql" / source).read_text().split(f"CREATE VIEW api.{view} AS", 1)[1].split(";", 1)[0]
                read = f"SELECT * FROM api.{view} WHERE {scope}"
                counts = self.one(f"""WITH former AS (SELECT * FROM ({old}) v WHERE {scope}), current AS ({read})
                    SELECT (SELECT count(*) FROM former),
                        (SELECT count(*) FROM (TABLE former EXCEPT ALL TABLE current) x),
                        (SELECT count(*) FROM (TABLE current EXCEPT ALL TABLE former) y)""")
                self.assertGreater(counts[0], 0, view)
                self.assertEqual(counts[1:], (0, 0), view)
                plan = explain(self.db, read, (), analyze=True)
                self.assertEqual(plan["Temp Written Blocks"], 0)
                scans = [n for n in nodes(plan) if "Relation Name" in n and n["Actual Loops"]]
                self.assertLessEqual(sum(n["Actual Rows"] * n["Actual Loops"] for n in scans), 20, view)
                if view == "team_shot_situations":
                    self.assertEqual({n["Relation Name"] for n in scans if n["Relation Name"].startswith("shots")},
                                     {"shots_s2025"})

    def test_season_values_are_computed_on_covered_minutes(self):
        xg_p90, pass_pct = self.one("SELECT xg_p90, pass_completion_pct FROM api.player_season WHERE player_id=10")
        self.assertAlmostEqual(xg_p90, 0.8, places=4)
        self.assertAlmostEqual(pass_pct, 80.0, places=4)
        ppm, xg_pm, tilt = self.one("SELECT ppm, xg_pm, pass_accuracy_pct FROM api.team_season WHERE team_id=1")
        self.assertAlmostEqual(ppm, 2.0, places=4)
        self.assertAlmostEqual(xg_pm, 2.0, places=4)
        self.assertAlmostEqual(tilt, 100 * 740 / 850, places=3)

    def test_public_ids_and_match_reads(self):
        self.assertEqual(self.one("SELECT api.public_id('match', 1)")[0], "m_v0000001")
        self.assertEqual(self.one("SELECT count(*) FROM api.match_goals WHERE match_id=1")[0], 3)
        self.assertAlmostEqual(
            self.one("SELECT xpts FROM api.match_xpts WHERE match_id=1 AND team_id=1")[0], xpts(1.8, 0.9), places=3
        )
        self.assertEqual(
            self.one("SELECT stage, home_name, away_name FROM api.match_list WHERE match_id=5"),
            ("final", "Alpha", "Charlie"),
        )

    def test_cup_tie_and_standings(self):
        self.assertEqual(
            self.one("SELECT winner_team_id, decided_by, legs FROM api.cup_ties WHERE round_id=2"), (3, "score", 1)
        )
        rows = self.db.execute(
            "SELECT team_id, position, source FROM api.standings WHERE competition_season_id=1 ORDER BY position"
        ).fetchall()
        self.assertEqual([r[0] for r in rows], [1, 2, 3])
        self.assertEqual({r[2] for r in rows}, {"vega"})
        # An official table replaces the computed one only when it holds every club of it (VI-29,
        # FAILURE_MODES_SPORTSCORE.md §2.3 and §4: one official row used to hide the whole table).
        self.db.execute(
            "INSERT INTO core.standings_official(competition_season_id,team_id,position,points,source,as_of) VALUES(1,3,1,9,'sportscore',now())"
        )
        self.assertEqual(
            {r[1] for r in self.db.execute("SELECT team_id, source FROM api.standings WHERE competition_season_id=1").fetchall()},
            {"vega"},
        )
        self.db.execute(
            "INSERT INTO core.standings_official(competition_season_id,team_id,position,points,source,as_of) VALUES(1,1,2,6,'sportscore',now()),(1,2,3,1,'sportscore',now())"
        )
        self.assertEqual(
            self.db.execute("SELECT team_id, source FROM api.standings WHERE competition_season_id=1 ORDER BY position").fetchall(),
            [(3, "sportscore"), (1, "sportscore"), (2, "sportscore")],
        )
        self.db.execute("DELETE FROM core.standings_official")

    def test_the_points_a_league_took_from_a_club(self):
        """forecast.DEDUCTIONS: read off the official table alone, and only one that can be trusted."""
        from vega.forecast import DEDUCTIONS

        # Alpha: 2 wins, 6 points, 2 taken; Bravo a draw, 1 point; Charlie a win and a draw, 4 points.
        table = [(1, 1, 2, 2, 0, 0, 4), (3, 2, 2, 1, 1, 0, 4), (2, 3, 2, 0, 1, 1, 1)]

        def taken(rows, *, group=None, stage=None, source="sportscore"):
            self.db.execute("DELETE FROM core.standings_official")
            for team, position, played, won, drawn, lost, points in rows:
                self.db.execute(
                    """INSERT INTO core.standings_official(competition_season_id, stage, group_name, team_id, position, played, won, drawn, lost,
                         points, source, as_of) VALUES (1, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())""",
                    (stage, group, team, position, played, won, drawn, lost, points, source),
                )
            return self.db.execute(DEDUCTIONS, ([1],)).fetchall()

        def but(team, **changes):
            fields = ("team", "position", "played", "won", "drawn", "lost", "points")
            return [tuple({**dict(zip(fields, row)), **changes}.values()) if row[0] == team else row for row in table]

        try:
            self.assertEqual(taken(table), [(1, 1, 2)])
            self.assertEqual(taken(but(1, points=6)), [])  # nothing taken
            self.assertEqual(taken(but(1, points=7)), [])  # points given (a shoot-out won): no deduction
            self.assertEqual(taken(but(3, points=2)), [])  # two clubs of three: another way to count points
            self.assertEqual(taken(but(1, played=3)), [])  # a row that contradicts itself
            self.assertEqual(taken(but(1, points=None)), [])
            self.assertEqual(taken(table[:2]), [])  # one club of two
            self.assertEqual(taken(but(2, position=2)), [])  # one place, two totals
            self.assertEqual(taken(but(2, position=5)), [])  # a table short of rows
            self.assertEqual(taken(table, group="East"), [])
            self.assertEqual(taken(table, stage="playoffs"), [])
            self.assertEqual(self.db.execute(DEDUCTIONS, ([],)).fetchall(), [])
        finally:
            self.db.execute("DELETE FROM core.standings_official")
