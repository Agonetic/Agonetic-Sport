"""Historical scheduling under the collector's limits on disposable PostgreSQL 18."""

from collections import Counter
from datetime import datetime, timezone
import os
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import planner
from vega.store import connect_local


DSN = os.getenv("VEGA_V2_WORKER_TEST_DSN")
NOW = datetime(2027, 7, 1, tzinfo=timezone.utc)
FAMILIES = list(planner.BACKFILL_FAMILIES)


class Calls:
    def __init__(self, db):
        self.db = db
        self.transaction = db.transaction
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))
        return self.db.execute(query, params)


@unittest.skipUnless(DSN, "requires a disposable PostgreSQL 18 worker database")
class Backfill(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_worker_test",)):
            raise RuntimeError("local disposable database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.assertGreaterEqual(self.db.info.server_version, 180000)
        self.assertIsNone(self.db.prepare_threshold)
        self.x("""SET ROLE vega_collect;
                  SET work_mem = '16MB';
                  SET random_page_cost = 1.1;
                  SET jit = off;
                  SET max_parallel_workers_per_gather = 0;
                  INSERT INTO core.seasons(id,label) VALUES (2026,'2026/2027'),(2027,'2027/2028');
                  INSERT INTO core.competitions(id,name) VALUES (1,'A'),(2,'B'),(3,'C'),(4,'D');
                  INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES ('competition','pitchapi','l_aaaaaa',1,true),('competition','pitchapi','l_bbbbbb',2,true),
                         ('competition','pitchapi','l_aaaaab',1,false),('competition','pitchapi','l_cccccc',3,false);
                  INSERT INTO core.competition_seasons(id,competition_id,season_id)
                  VALUES (1,1,2027),(2,1,2026),(3,2,2027),(4,3,2027),(5,4,2027);
                  INSERT INTO core.teams(id,name) VALUES (1,'West'),(2,'East');
                  INSERT INTO core.matches(id,season_id,competition_season_id,source,status,kickoff_at,match_date,
                                           home_team_id,away_team_id,home_score,away_score)
                  SELECT i,cs.season_id,cs.id,'pitchapi',
                         CASE WHEN i=6 THEN 'postponed' ELSE 'finished' END::core.match_status,
                         CASE WHEN i<>3 THEN make_date(cs.season_id,7,1) END,make_date(cs.season_id,7,1),1,2,1,0
                  FROM (VALUES (1,1),(2,1),(3,1),(4,2),(5,4),(6,3),(7,5)) m(i,edition)
                  JOIN core.competition_seasons cs ON cs.id=m.edition;
                  INSERT INTO ops.collection_progress(source,competition_season_id,family,last_success_at)
                  VALUES ('pitchapi',1,'league_matches',now()),('pitchapi',2,'league_matches',NULL),
                         ('pitchapi',3,'league_matches',now()),('other',2,'league_matches',now()),
                         ('pitchapi',3,'shots',now());
                  INSERT INTO ops.family_state(match_id,family,status,last_success_at)
                  VALUES (1,'summary','ok',now()),(1,'lineups','unavailable',NULL),
                         (1,'events','error',now()-interval '2 days'),(2,'events','pending',NULL);
                  INSERT INTO ops.fetch_jobs(id,lane,family,entity_type,entity_id,state,lease_token,lease_until)
                  VALUES (305,'details','h2h','match',1,'leased',gen_random_uuid(),now()+interval '1 hour');
                  INSERT INTO ops.fetch_jobs(id,lane,family,entity_type,entity_id,state)
                  VALUES (301,'details','advanced','match',1,'pending'),(302,'details','network','match',1,'failed'),
                         (303,'backfill','events','match',1,'done'),(304,'backfill','summary','match',5,'pending')""")

    def test_order_counts_and_progress(self):
        with self.db.transaction():
            # The original cross product, including failed attempts with an earlier success.
            self.x("""CREATE TEMP TABLE expected_progress AS
                      SELECT 'pitchapi'::core.provider AS source,m.competition_season_id,f.family::ops.fetch_family AS family,
                        count(*)::int AS expected,count(*) FILTER (WHERE s.status='ok')::int AS done,
                        count(*) FILTER (WHERE s.status='unavailable')::int AS empty,
                        count(*) FILTER (WHERE s.status='error')::int AS failed,max(s.last_success_at) AS last_success_at,
                        now() AS updated_at
                      FROM core.matches m CROSS JOIN unnest(%s::text[]) f(family)
                      LEFT JOIN ops.family_state s ON s.match_id=m.id AND s.family::text=f.family
                      WHERE m.status='finished' AND m.competition_season_id IN (1,2,3)
                      GROUP BY m.competition_season_id,f.family""", (FAMILIES,))
            self.x("""INSERT INTO expected_progress SELECT * FROM ops.collection_progress;
                      CREATE TEMP TABLE expected_jobs (LIKE ops.fetch_jobs INCLUDING DEFAULTS INCLUDING IDENTITY);
                      INSERT INTO expected_jobs SELECT * FROM ops.fetch_jobs""")
            self.x("""INSERT INTO expected_jobs(lane,family,competition_season_id,run_after)
                      VALUES ('backfill','league_matches',2,%s)""", (NOW,))
            self.x("""INSERT INTO expected_jobs(lane,family,entity_type,entity_id,run_after)
                      SELECT 'backfill',f.family::ops.fetch_family,'match',m.id,%s
                      FROM core.matches m CROSS JOIN unnest(%s::text[]) f(family)
                      WHERE m.status='finished' AND m.competition_season_id IN (1,2,3)
                        AND NOT EXISTS (SELECT FROM ops.family_state s WHERE s.match_id=m.id AND s.family::text=f.family
                                        AND s.status IN ('ok','unavailable'))
                        AND NOT EXISTS (SELECT FROM ops.fetch_jobs j WHERE j.entity_type='match' AND j.entity_id=m.id
                                        AND j.family::text=f.family AND j.state<>'done')
                      ORDER BY m.kickoff_at DESC NULLS LAST,m.id,f.family LIMIT 39""", (NOW, FAMILIES))
            calls = Calls(self.db)
            counts = planner.plan_backfill(calls, NOW, first_season=2026, limit=39)
            self.assertEqual(counts, Counter(f for f, in self.x("SELECT family::text FROM expected_jobs WHERE id<301")))
            for actual, expected in (("ops.fetch_jobs", "expected_jobs"), ("ops.collection_progress", "expected_progress")):
                self.assertEqual(self.x(f"""(TABLE {actual} EXCEPT ALL TABLE {expected}) UNION ALL
                                             (TABLE {expected} EXCEPT ALL TABLE {actual})""").fetchall(), [])
            self.assertLessEqual(len(calls.calls), 7)  # lock, editions, calendar, depth, matches, enqueue, progress
            self.assertEqual(planner.plan_backfill(self.db, NOW, first_season=2026, limit=39), {})

    def test_scope_and_lock(self):
        with connect_local(DSN) as other, other.transaction():
            other.execute("SELECT pg_advisory_xact_lock(hashtextextended('vega_v2_backfill_planner',0))")
            self.assertEqual(planner.plan_backfill(self.db, NOW), {})
        for competitions in ([], ["l_aaaaab", "l_cccccc", "l_absent"]):
            calls = Calls(self.db)
            self.assertEqual(planner.plan_backfill(calls, NOW, competitions=competitions), {})
            self.assertFalse(any("core.matches" in sql for sql, _ in calls.calls))
        self.assertEqual(planner.plan_backfill(self.db, NOW.replace(month=6), first_season=2026, limit=0),
                         {"league_matches": 1})
        self.assertEqual(self.x("SELECT DISTINCT competition_season_id FROM ops.collection_progress WHERE expected>0").fetchall(),
                         [(2,)])
        self.assertEqual(planner.plan_backfill(self.db, NOW, first_season=2027, competitions=["l_bbbbbb"]), {})
        self.assertFalse(self.x("SELECT FROM ops.fetch_jobs WHERE id<301 AND entity_id IS NOT NULL").fetchone())

    def test_scoped_plans(self):
        # A few selected matches alongside a much larger, complete edition.
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,source,status,kickoff_at,match_date,
                                          home_team_id,away_team_id,home_score,away_score)
                  SELECT i,2026,2,'pitchapi','finished',date '2026-07-01' + make_interval(mins=>i),
                         date '2026-07-01'+i/1440,1,2,1,0 FROM generate_series(100,8099)i;
                  INSERT INTO ops.fetch_jobs(id,lane,family,entity_type,entity_id)
                  SELECT id+10000,'details','summary','match',id FROM core.matches WHERE id>=100;
                  UPDATE ops.collection_progress SET last_success_at=now() WHERE family='league_matches'""")
        self.x("""INSERT INTO ops.family_state(match_id,family,status)
                  SELECT id, f, 'ok' FROM core.matches CROSS JOIN unnest(%s::ops.fetch_family[]) f WHERE id>=100""",
               (FAMILIES,))
        self.x("RESET ROLE; ANALYZE core.matches; ANALYZE ops.family_state; ANALYZE ops.fetch_jobs; SET ROLE vega_collect")

        def scans(node):
            if node.get("Relation Name"):
                yield node
            for child in node.get("Plans", []):
                yield from scans(child)

        for first, rows in ((2027, 3), (2026, 8004)):
            with self.subTest(first=first), self.db.transaction(force_rollback=True):
                calls = Calls(self.db)
                planner.plan_backfill(calls, NOW, first_season=first, competitions=["l_aaaaaa"])
                heavy = 0
                for sql, params in calls.calls:
                    if "ops." in sql:
                        heavy += "ops.family_state" in sql
                        plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0][0]["Plan"]
                        self.assertEqual(plan["Temp Written Blocks"], 0)
                        for node in scans(plan):
                            name = node["Relation Name"]
                            self.assertIn(name, {"matches", "family_state", "fetch_jobs", "collection_progress",
                                                 "competition_seasons", "provider_ids"})
                            visited = (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"]
                            if name in ("family_state", "matches"):
                                self.assertLessEqual(visited, rows * len(FAMILIES), name)
                            if name == "fetch_jobs":
                                self.assertLess(visited, 100)  # No walk through the 8,000 active jobs of another lane.
                self.assertEqual(heavy, 2)
                self.assertLessEqual(len(calls.calls), 6)

    def test_same_transaction_no_op_and_new_round_freshness(self):
        with self.db.transaction():
            planner.plan_backfill(self.db, NOW, limit=1)
            versions = "SELECT xmin::text,ctid,* FROM ops.collection_progress ORDER BY source,competition_season_id,family"
            before = self.x(versions).fetchall()
            self.assertEqual(planner.plan_backfill(self.db, NOW, limit=1), {})
            self.assertEqual(self.x(versions).fetchall(), before)
        with self.db.transaction():
            self.assertEqual(planner.plan_backfill(self.db, NOW, limit=1), {})
            after = self.x(versions).fetchall()
            for old, new in zip(before, after, strict=True):
                if old[4] == 'league_matches' or old[3] == 3:
                    self.assertEqual(old, new)
                else:
                    self.assertEqual(old[2:-1], new[2:-1])
                    self.assertGreater(new[-1], old[-1])

    def test_active_target_won_elsewhere_and_late_success(self):
        class Race(Calls):
            def execute(self, query, params=None):
                if query.startswith("INSERT INTO ops.fetch_jobs") and not self.ran:
                    self.ran = True
                    other.execute("""INSERT INTO ops.fetch_jobs(lane,family,entity_type,entity_id)
                                     VALUES ('details','advanced_players','match',1);
                                     UPDATE ops.family_state SET status='ok',last_success_at=now()
                                     WHERE match_id=2 AND family='events'""")
                return super().execute(query, params)

        with connect_local(DSN) as other:
            other.execute("SET ROLE vega_collect")
            race = Race(self.db)
            race.ran = False
            counts = planner.plan_backfill(race, NOW, first_season=2027, limit=2)
            self.assertTrue(race.ran)
            self.assertEqual(counts, {"events": 1})
            self.assertEqual(self.x("""SELECT done,failed FROM ops.collection_progress
                                       WHERE competition_season_id=1 AND family='events'""").fetchone(), (1, 1))

    def test_disconnect_before_progress_rolls_back_both_kinds_of_job(self):
        import psycopg

        class Disconnect(Calls):
            def execute(self, query, params=None):
                if query.startswith("INSERT INTO ops.collection_progress"):
                    self.db.close()
                return super().execute(query, params)

        before = self.x("SELECT * FROM ops.fetch_jobs ORDER BY id").fetchall()
        with connect_local(DSN) as dropped:
            dropped.execute("SET ROLE vega_collect")
            with self.assertRaises((psycopg.InterfaceError, psycopg.OperationalError)):
                planner.plan_backfill(Disconnect(dropped), NOW)
        with self.db.transaction():
            self.x("SELECT pg_advisory_xact_lock(hashtextextended('vega_v2_backfill_planner',0))")
            self.assertEqual(self.x("SELECT * FROM ops.fetch_jobs ORDER BY id").fetchall(), before)
            self.assertGreater(sum(planner.plan_backfill(self.db, NOW).values()), 1)

    def test_current_progress_excludes_an_edition_that_lost_its_last_result(self):
        current = """SELECT sum(expected), sum(done + empty), sum(failed)
                     FROM api.ops_collection_progress WHERE family <> 'league_matches'"""
        previous = """SELECT xmin::text,* FROM ops.collection_progress
                      WHERE competition_season_id=2 ORDER BY source,family"""
        planner.plan_backfill(self.db, NOW, limit=0)
        history = self.x(previous).fetchall()
        def counts(games):
            self.x("SET ROLE vega_read")
            try:
                self.assertEqual(self.x(current).fetchone(), (len(FAMILIES) * games, 2, 1))
                self.assertEqual(self.x("""SELECT count(*) FROM api.ops_collection_progress
                                           WHERE competition_season_id=2 AND family='league_matches'""").fetchone(), (2,))
                plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + current).fetchone()[0][0]["Plan"]
                self.assertEqual(plan["Temp Written Blocks"], 0)
            finally:
                self.x("SET ROLE vega_collect")

        counts(4)
        for season, edition, status, games in ((2027, 1, "finished", 4), (2026, 2, "finished", 4),
                                                (2026, 2, "canceled", 3)):
            self.x("""UPDATE core.matches SET season_id=%s, competition_season_id=%s, status=%s
                      WHERE id=4""", (season, edition, status))
            planner.plan_backfill(self.db, NOW, limit=0)
            if edition == 2 and status == "finished":
                # A nonempty edition gets the current run's refresh timestamp.
                history = self.x(previous).fetchall()
            else:
                self.assertEqual(self.x(previous).fetchall(), history)
            counts(games)

    def test_invalid_local_match_rolls_back_and_corrected_edition_is_recounted(self):
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,source,status)
                  VALUES (0,2027,1,'pitchapi','finished')""")
        with self.assertRaisesRegex(ValueError, "invalid entity id"):
            planner.plan_backfill(self.db, NOW)
        self.assertFalse(self.x("SELECT FROM ops.fetch_jobs WHERE id<301").fetchone())
        self.x("DELETE FROM core.matches WHERE id=0")
        self.assertEqual(planner.plan_backfill(self.db, NOW, limit=0), {"league_matches": 1})
        previous = "SELECT xmin::text,* FROM ops.collection_progress WHERE competition_season_id=2 ORDER BY source,family"
        old = self.x(previous).fetchall()
        self.x("UPDATE core.matches SET season_id=2027,competition_season_id=1 WHERE id=4")
        self.assertEqual(planner.plan_backfill(self.db, NOW, limit=0), {})
        self.assertEqual(self.x(previous).fetchall(), old)  # No finished matches left in the old edition.
        self.assertEqual(self.x("""SELECT DISTINCT expected FROM ops.collection_progress
                                   WHERE competition_season_id=1 AND family<>'league_matches'""").fetchall(), [(4,)])
