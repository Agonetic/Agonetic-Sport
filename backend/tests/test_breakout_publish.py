"""PostgreSQL 18: publish one complete breakout list without replacing its unchanged players."""

from concurrent.futures import ThreadPoolExecutor
import os
from time import monotonic
import unittest
from unittest.mock import patch

from template_base import fresh, is_disposable_local_dsn
from vega import breakout

DSN = os.getenv("VEGA_V2_SOURCES_TEST_DSN")
PARAMS = dict(season=2030, minutes=breakout.MIN_MINUTES, top=breakout.TOP_SHARE,
              regulars=breakout.MIN_REGULARS, age=breakout.MAX_AGE)


def nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from nodes(child)


@unittest.skipUnless(DSN, "requires a disposable PostgreSQL 18 database")
class BreakoutPublish(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_sources_test",)):
            raise RuntimeError("local disposable database required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)
        cls.db.execute("""
            INSERT INTO core.seasons(id,label) VALUES (2029,'2029/2030'), (2030,'2030/2031');
            INSERT INTO core.teams(id,name) VALUES (1,'Club');
            INSERT INTO core.players(id,name,birth_date)
              SELECT i,'Player '||i,'2010-03-01' FROM generate_series(1,8300) i;
            INSERT INTO agg.level_runs(id,season_id,version,status,settings)
              VALUES (1,2030,'fixture','published','{}');
            INSERT INTO agg.power_runs(id,kind,season_id,method_version,status)
              VALUES (1,'players',2030,'fixture','published');
            INSERT INTO agg.player_breakouts(season_id,player_id,role,minutes,rate,percentile,regulars,rank)
              SELECT 2029,i,'FW',300,50,80,40,i FROM generate_series(1,8300) i;
            INSERT INTO agg.breakout_runs(season_id,version,candidates,flagged) VALUES (2029,'old',8300,8300);
            ANALYZE agg.player_breakouts;
            SET ROLE vega_calc;
            SET work_mem='32MB';
            CREATE TEMP TABLE expected (LIKE agg.player_breakouts)""")

    def setUp(self):
        self.x = self.db.execute
        self.x("""
            DELETE FROM agg.player_breakouts WHERE season_id=2030;
            DELETE FROM agg.breakout_runs WHERE season_id=2030;
            DELETE FROM agg.player_power;
            DELETE FROM agg.player_level;
            INSERT INTO agg.player_level(season_id,player_id,position,team_id,universe,eligible,linked,minutes,
                   level,own,blocks,starts,club,start_share,club_level,score,rank,position_rank,run_id)
              SELECT 2030,i,'FW',CASE WHEN i%2=0 THEN 1 END,'women',i<=37,true,270.5+i%2,
                     0,CASE WHEN i<=37 THEN i/7.1 WHEN i=42 THEN 0 WHEN i=39 THEN 6 ELSE 4.65 END,
                     0,0,0,0,0,0,i,i,1
              FROM generate_series(1,42) i""")

    def versions(self):
        return dict(self.x("SELECT player_id,xmin FROM agg.player_breakouts WHERE season_id=2030 ORDER BY rank"))

    def run_row(self):
        return self.x("SELECT xmin,* FROM agg.breakout_runs WHERE season_id=2030").fetchone()

    def check_reference(self):
        # The former scalar INSERT, including the database's coercions of fractional minutes and numeric percentiles.
        self.x("TRUNCATE expected")
        records = []
        for rank, (player, role, team, universe, minutes, rate, pct, regulars, threshold, sd) in enumerate(
                self.x(breakout.FLAG, PARAMS).fetchall(), 1):
            prob = breakout.exceedance_probability(rate, minutes, threshold, prior_sd=max(float(sd or 0), 1.0))
            records.append((player, role, team, minutes, rate, pct, regulars, rank, universe, prob))
        with self.db.cursor() as cursor:
            cursor.executemany("""INSERT INTO expected(season_id,player_id,role,team_id,minutes,rate,percentile,
                                  regulars,rank,universe,exceedance_prob) VALUES (2030,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", records)
        self.assertEqual(self.x("""WITH actual AS (SELECT * FROM agg.player_breakouts WHERE season_id=2030)
            (TABLE actual EXCEPT ALL TABLE expected) UNION ALL (TABLE expected EXCEPT ALL TABLE actual)""").fetchall(), [])

    def test_exact_values_and_only_changed_ranks_move(self):
        previous = self.x("SELECT xmin,* FROM agg.breakout_runs WHERE season_id=2029").fetchone()
        self.assertEqual(breakout.refresh(self.db, 2030), (5, 4))
        self.check_reference()
        before, run = self.versions(), self.run_row()
        self.assertEqual(list(before), [39, 38, 40, 41])
        self.check_repeat((5, 4))
        self.assertGreater(self.run_row()[3], run[3])
        self.x("UPDATE agg.player_level SET minutes=minutes+1, team_id=NULL WHERE player_id=40")
        breakout.refresh(self.db, 2030)
        self.check_reference()
        after = self.versions()
        self.assertEqual([p for p in after if before[p] != after[p]], [40])
        self.x("UPDATE agg.player_level SET linked=false WHERE player_id=38")
        self.assertEqual(breakout.refresh(self.db, 2030), (4, 3))
        self.check_reference()
        moved = self.versions()
        self.assertEqual(list(moved), [39, 40, 41])
        self.assertEqual([p for p in moved if after[p] != moved[p]], [40, 41])
        self.x("""INSERT INTO agg.player_power(season_id,player_id,role,team_id,universe,matches,minutes,total,rate,eligible,linked,run_id)
                  SELECT season_id,player_id,'CB',NULL,'men',20,minutes,0,own/9.3,eligible,linked,1 FROM agg.player_level;
                  DELETE FROM agg.player_level""")
        self.assertEqual(breakout.refresh(self.db, 2030), (4, 3))
        self.check_reference()
        self.x("DELETE FROM agg.player_power")
        self.assertEqual(breakout.refresh(self.db, 2030), (0, 0))
        self.assertEqual(self.versions(), {})
        self.assertEqual(self.run_row()[-2:], (0, 0))
        # Repair a stale list even when the previous run already reported no flags.
        self.x("""INSERT INTO agg.player_breakouts(season_id,player_id,role,minutes,rate,percentile,regulars,rank)
                  VALUES (2030,39,'FW',300,50,80,40,1)""")
        self.assertEqual(breakout.refresh(self.db, 2030), (0, 0))
        self.assertEqual(self.versions(), {})
        self.assertEqual(self.x("SELECT xmin,* FROM agg.breakout_runs WHERE season_id=2029").fetchone(), previous)
        self.assertEqual(self.x("SELECT count(*) FROM agg.player_breakouts WHERE season_id=2029 AND xmin=%s", (previous[0],)).fetchone(), (8300,))

    def test_many_flags_bounded_writes_and_plans(self):
        self.x("""INSERT INTO agg.player_level(season_id,player_id,position,team_id,universe,eligible,linked,minutes,
                         level,own,blocks,starts,club,start_share,club_level,score,rank,position_rank,run_id)
                  SELECT 2030,i,position,NULL,universe,false,linked,minutes,level,own,blocks,starts,club,
                         start_share,club_level,score,i,i,run_id
                  FROM agg.player_level CROSS JOIN generate_series(43,8235) i WHERE player_id=38""")
        self.assertEqual(breakout.refresh(self.db, 2030), (8198, 8197))
        self.check_reference()  # Including ties and ranks on both sides of each batch boundary.
        self.check_repeat((8198, 8197))

    def check_repeat(self, counts):
        before = self.versions()
        with patch.object(self.db, "execute", wraps=self.x) as query:
            self.assertEqual(breakout.refresh(self.db, 2030), counts)
        writes = [c.args for c in query.call_args_list if "agg.player_breakouts" in c.args[0]]
        self.assertTrue(1 <= len(writes) <= 6, len(writes))
        self.assertEqual(self.versions(), before)
        for sql, params in writes:
            plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            scans = [n for n in nodes(plan) if "Scan" in n["Node Type"]]
            self.assertTrue(all(n.get("Relation Name", "player_breakouts") == "player_breakouts" for n in scans))
            # For four flags PG probes the four-element ID array 1+2+3+4 times but reads
            # just four table rows. Bound both costs separately, including rejected rows.
            visits = {"array": 0, "table": 0}
            for scan in scans:
                kind = "array" if scan["Node Type"] == "Function Scan" else "table"
                visits[kind] += (scan["Actual Rows"] + scan.get("Rows Removed by Filter", 0)) * scan["Actual Loops"]
            self.assertLessEqual(visits["table"], 3 * len(before))
            self.assertLessEqual(visits["array"], 3 * len(before))

    def test_failed_or_duplicate_publication_keeps_previous_run(self):
        from psycopg import errors

        breakout.refresh(self.db, 2030)
        before = self.versions(), self.run_row()
        self.x("UPDATE agg.player_level SET linked=false WHERE player_id=39")
        with patch.object(breakout, "exceedance_probability", side_effect=[0.6, RuntimeError("lost"), 0.4]):
            with self.assertRaisesRegex(RuntimeError, "lost"):
                breakout.refresh(self.db, 2030)
        self.assertEqual((self.versions(), self.run_row()), before)
        with patch.object(breakout, "exceedance_probability", side_effect=[0.6, 0.4, 2.0]):
            with self.assertRaises(errors.CheckViolation):
                breakout.refresh(self.db, 2030)
        self.assertEqual((self.versions(), self.run_row()), before)
        duplicate = """SELECT 1+(i-1)%%8200, 'FW', NULL::int, 'men', 300, 10.1::float8,
                       91.2::numeric, 40, 8::float8, 1::float8 FROM generate_series(1,8201) i ORDER BY i"""
        with patch.object(breakout, "FLAG", duplicate):
            with self.assertRaises(errors.UniqueViolation):
                breakout.refresh(self.db, 2030)
        self.assertEqual((self.versions(), self.run_row()), before)

    def test_waiting_publisher_replaces_with_a_disjoint_or_empty_list(self):
        from vega.store import connect_local

        with connect_local(DSN) as other, ThreadPoolExecutor(max_workers=1) as pool:
            other.execute("SET ROLE vega_calc; SET work_mem='32MB'")
            for second in ([41], []):
                self.x("DELETE FROM agg.player_breakouts WHERE season_id=2030")
                self.x("UPDATE agg.player_level SET linked=player_id IN (38,39) WHERE NOT eligible")
                with self.db.transaction():
                    self.assertEqual(breakout.refresh(self.db, 2030), (2, 2))
                    other.execute("UPDATE agg.player_level SET linked=player_id=ANY(%s::integer[]) WHERE NOT eligible", (second,))
                    pending = pool.submit(breakout.refresh, other, 2030)
                    end = monotonic() + 10
                    while not self.x("SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s))", (other.info.backend_pid,)).fetchone()[0]:
                        if pending.done():
                            self.fail(f"publication did not wait: {pending.result()}")
                        self.assertLess(monotonic(), end)
                self.assertEqual(pending.result(timeout=10), (len(second), len(second)))
                self.assertEqual(list(self.versions()), second)
                self.assertEqual(self.run_row()[-2:], (len(second), len(second)))
