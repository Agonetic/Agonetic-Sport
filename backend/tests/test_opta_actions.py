"""Opta action values on the calculator connection and the migrated PostgreSQL schema."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prerequisites import required
from template_base import fresh
from vega import actions

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_MODELS_TEST_DSN")


def nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from nodes(child)


@required(DSN and psycopg, "requires a disposable local models DB and psycopg")
class OptaActionsTest(unittest.TestCase):
    def setUp(self):
        from vega.store import connect_local

        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.calc = connect_local(DSN)
        self.addCleanup(self.calc.close)
        self.calc.execute("SET ROLE vega_calc")
        self.calc.execute("SET work_mem = '32MB'; SET max_parallel_workers_per_gather = 0; SET random_page_cost = 1.1")
        self.db.execute("""
            INSERT INTO core.seasons(id,label) VALUES (2030,'2030/2031'), (2031,'2031/2032');
            SELECT core.ensure_season_partitions(2030);
            SELECT core.ensure_season_partitions(2031);
            INSERT INTO core.competitions(id,name,kind) VALUES (1,'League','league'), (2,'Cup','cup');
            INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label)
              VALUES (1,1,2030,'2030'), (2,2,2030,'2030'), (3,1,2031,'2031');
            INSERT INTO core.teams(id,name) VALUES (1,'Home'), (2,'Away');
            INSERT INTO core.players(id,name) SELECT i,'Player '||i FROM generate_series(1,8) i;
            INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date)
              SELECT i, CASE i WHEN 6 THEN 2 WHEN 8 THEN 3 ELSE 1 END, CASE i WHEN 8 THEN 2031 ELSE 2030 END,
                     'opta', 'finished', 1, 2, date '2030-10-01'+i FROM generate_series(1,8) i;
            UPDATE core.matches SET status='not_started' WHERE id=7;
            INSERT INTO agg.player_opta_xmetrics(season_id,player_id,minutes,version)
              VALUES (2030,8,900,'stale'), (2031,8,900,'other season');
        """)

    def stamps(self, season=2030):
        return {p: (xmin, stamp) for p, xmin, stamp in self.db.execute(
            "SELECT player_id, xmin::text, computed_at FROM agg.player_opta_xmetrics WHERE season_id=%s", (season,)
        )}

    def test_exact_values_and_only_changed_rows_get_new_timestamps(self):
        x = self.db.execute
        x("""
            WITH run AS (
              INSERT INTO agg.level_runs(season_id,version,status,settings)
              VALUES (2030,'test','published','{}') RETURNING id)
            INSERT INTO agg.player_level(season_id,player_id,position,team_id,universe,eligible,linked,minutes,
                   level,own,blocks,starts,club,start_share,club_level,score,rank,position_rank,run_id)
              SELECT 2030,p,role,1,'men',true,true,900,0,0,0,0,0,0,0,0,p,p,id
              FROM run CROSS JOIN (VALUES (1,'winger'),(2,'winger'),(4,'goalkeeper'),(5,'unknown')) r(p,role);
            INSERT INTO core.opta_player_xmetrics(season_id,player_id,match_id,minutes,chain_xg,
                xpass_overperformance,placement_added,aerial_woe,takeon_woe,tackle_poss_woe) VALUES
              (2030,1,1,500,99,99,99,99,99,99), (2030,1,6,900.5,1.5,-2,3,4,5,6),
              (2030,2,1,450,0,1,2,3,4,5), (2030,2,2,449.75,2,1,2,3,4,5),
              (2030,3,1,450,null,-1,0,1,2,3), (2030,5,1,451,1,0,2,1,4,0),
              (2030,4,1,451.5,1,2,3,4,5,6), (2030,4,6,451.5,6,5,4,3,2,1),
              (2030,6,1,449.75,1,2,3,4,5,6), (2030,7,7,500,1,2,3,4,5,6),
              (2031,1,8,1800,99,99,99,99,99,99);
        """)
        other = self.stamps(2031)
        self.assertEqual(actions.pending(self.calc), [2030])
        # Ties take the first competition returned, whichever order PostgreSQL chose.
        tied = []
        execute = self.calc.execute

        def observe(query, params):
            cursor = execute(query, params)
            if "FROM core.opta_player_xmetrics" in query:
                tied.extend(row[1] for row in cursor if row[0] == 4)
                cursor.scroll(0, mode="absolute")
            return cursor

        with self.calc.transaction():
            computed_at = execute("SELECT now()").fetchone()[0]
            with patch.object(self.calc, "execute", observe):
                self.assertEqual(actions.refresh(self.calc, 2030), (0, 0))
        self.assertCountEqual(tied, [1, 2])
        self.assertEqual(actions.pending(self.calc), [])
        first = self.stamps()
        run = "SELECT computed_at FROM agg.action_value_runs WHERE season_id=2030"
        first_run = x(run).fetchone()[0]
        # Independent selection and scalar float8 -> real inserts, as before batching.
        groups = [
            [(1, 2, "winger", 900.5, [1.5, -2, 3, 4, 5, 6]), (2, 1, "winger", 899.75, [2, 2, 4, 6, 8, 10])],
            [(3, 1, None, 450, [0, -1, 0, 1, 2, 3]), (5, 1, "unknown", 451, [1, 0, 2, 1, 4, 0])],
            [(4, tied[0], "goalkeeper", 451.5, [1, 2, 3, 4, 5, 6] if tied[0] == 1 else [6, 5, 4, 3, 2, 1])],
        ]
        x("CREATE TEMP TABLE expected (LIKE agg.player_opta_xmetrics)")
        for peers in groups:
            minutes = sum(row[3] for row in peers)
            priors = [90 * sum(row[4][i] for row in peers) / minutes for i in range(6)]
            for pid, comp, role, mins, values in peers:
                shrunk = [actions.eb_shrink(v, mins, prior) for v, prior in zip(values, priors)]
                x("""INSERT INTO expected VALUES (2030,%s,%s,%s,%s,'opta_xmetrics',
                     %s,%s,%s,%s,%s,%s,%s,%s)""", (pid, comp, role, round(mins), *shrunk, actions.MODEL_VERSION, computed_at))
        self.assertEqual(x("""
            (SELECT * FROM expected EXCEPT ALL SELECT * FROM agg.player_opta_xmetrics WHERE season_id=2030)
            UNION ALL
            (SELECT * FROM agg.player_opta_xmetrics WHERE season_id=2030 EXCEPT ALL SELECT * FROM expected)
        """).fetchall(), [])

        self.assertEqual(actions.refresh(self.calc, 2030), (0, 0))
        self.assertGreater(x(run).fetchone()[0], first_run)
        self.assertEqual(self.stamps(), first)
        x("UPDATE core.opta_player_xmetrics SET chain_xg=25 WHERE season_id=2030 AND player_id=4")
        self.assertEqual(actions.refresh_opta_xmetrics(self.calc, 2030), 5)
        revised = self.stamps()
        self.assertEqual({p for p in first if first[p] != revised[p]}, {4})
        self.assertGreater(revised[4][1], first[4][1])
        self.assertEqual(x("SELECT computed_at FROM api.player_opta_xmetrics WHERE season_id=2030 AND player_key=4").fetchone()[0],
                         revised[4][1])
        # A change in model label, source, or role alone must also be repaired.
        x("""
            UPDATE agg.player_opta_xmetrics SET version='old' WHERE season_id=2030 AND player_id=1;
            UPDATE agg.player_opta_xmetrics SET source='old' WHERE season_id=2030 AND player_id=2;
            UPDATE agg.player_opta_xmetrics SET role='unknown' WHERE season_id=2030 AND player_id=3;
        """)
        actions.refresh_opta_xmetrics(self.calc, 2030)
        self.assertEqual(x("""SELECT a.player_id FROM agg.player_opta_xmetrics a JOIN expected e USING (season_id,player_id)
                             WHERE (a.version,a.source,a.role) IS DISTINCT FROM (e.version,e.source,e.role)""").fetchall(), [])
        x("DELETE FROM core.opta_player_xmetrics WHERE season_id=2030")
        self.assertEqual(actions.refresh_opta_xmetrics(self.calc, 2030), 0)
        self.assertEqual(self.stamps(), {})
        self.assertEqual(self.stamps(2031), other)

    def test_bounded_work_rollback_and_retry(self):
        x = self.db.execute
        x("""
            INSERT INTO core.players(id,name) SELECT i,'Player '||i FROM generate_series(9,4101) i;
            INSERT INTO core.opta_player_xmetrics(season_id,player_id,match_id,minutes,chain_xg)
              SELECT 2030, i, j, 90, i%17/10.0 FROM generate_series(9,4102) i CROSS JOIN generate_series(1,5) j;
            ANALYZE core.opta_player_xmetrics;
        """)
        before = self.stamps()
        # The last player is missing. Roll back previous batches and the stale-row delete together.
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            actions.refresh_opta_xmetrics(self.calc, 2030)
        self.assertEqual(self.stamps(), before)
        x("INSERT INTO core.players(id,name) VALUES (4102,'Last player')")
        count = 4102 - 8
        with patch.object(self.calc, "execute", wraps=self.calc.execute) as calls:
            self.assertEqual(actions.refresh_opta_xmetrics(self.calc, 2030), count)
        self.assertLessEqual(calls.call_count, 5)
        first = self.stamps()
        self.assertEqual(set(first), set(range(9, 4103)))
        self.assertEqual(actions.refresh_opta_xmetrics(self.calc, 2030), count)
        self.assertEqual(self.stamps(), first)

        x("ANALYZE agg.player_opta_xmetrics")
        scans = []
        batches = []
        for call in calls.call_args_list:
            sql, params = call.args
            plan = self.calc.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            for node in nodes(plan):
                # PostgreSQL prints a rounded per-loop average.
                visited = round(node["Actual Rows"] * node["Actual Loops"])
                if node.get("Relation Name", "").startswith("opta_player_xmetrics"):
                    scans.append(node["Relation Name"])
                    self.assertLessEqual(visited, count * 5)
                if node.get("Relation Name") == "player_opta_xmetrics":
                    self.assertLessEqual(visited + node.get("Rows Removed by Filter", 0), count + 1)
                if node["Node Type"] == "Function Scan":
                    batches.append(visited)
        self.assertEqual(scans, ["opta_player_xmetrics_s2030"])
        self.assertEqual(sum(batches), count)
        self.assertLessEqual(max(batches), 2048)
