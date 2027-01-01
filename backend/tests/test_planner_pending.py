"""The minute planner leaves work that is already queued to the collector."""

from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import Mock

from prerequisites import required
from template_base import fresh
from vega import jobs, planner, webhooks

DSN = os.environ.get("VEGA_V2_WORKER_TEST_DSN")


@required(DSN, "requires dedicated local vega_v2_worker_test DB")
class PendingJobsTest(unittest.TestCase):
    def setUp(self):
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.now = datetime(2030, 9, 10, 7, tzinfo=timezone.utc)
        self.x("""INSERT INTO core.seasons(id,label) VALUES (2030,'2030/2031');
                  SELECT core.ensure_season_partitions(2029), core.ensure_season_partitions(2030);
                  INSERT INTO core.competitions(id,name) VALUES (1,'League');
                  INSERT INTO core.competition_seasons(id,competition_id,season_id) VALUES (1,1,2030)""")
        self.x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, kickoff_at)
                  SELECT id, 1, 2030, 'pitchapi', 'not_started', %s + minutes * interval '1 minute'
                  FROM (VALUES (1,120),(2,120),(3,120),(4,62),(5,180),(6,10),(7,10),(8,180)) t(id, minutes)""", (self.now,))
        self.x("INSERT INTO ops.match_watch(match_id,kickoff_at) SELECT id,kickoff_at FROM core.matches")
        self.x("""INSERT INTO ops.fetch_jobs(lane, family, entity_type, entity_id, state, run_after, attempts,
                                            lease_token, lease_until, priority, last_error_code)
                  SELECT 'backfill', family::ops.fetch_family, 'match', id, state::ops.job_state, %(now)s + interval '1 hour', 2,
                         CASE WHEN state='leased' THEN gen_random_uuid() END, %(now)s + minutes * interval '1 minute',
                         12, 'DAILY_QUOTA_EXCEEDED'
                  FROM (VALUES (1,'pending',NULL),(2,'leased',5),(3,'leased',-5),(4,'failed',NULL),(5,'done',NULL)) t(id,state,minutes)
                  CROSS JOIN unnest('{lineups,h2h}'::text[]) family""", {"now": self.now})
        self.x("INSERT INTO ops.family_state(match_id,family,status) VALUES (8,'h2h','unavailable')")

    def test_failed_live_summaries_share_the_catch_up_limit_and_priority(self):
        failed = self.now - timedelta(days=8)
        self.x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, kickoff_at)
                  SELECT id, 1, 2030, 'pitchapi', 'finished', %s FROM generate_series(101,220) id""", (failed,))
        self.x("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id)
                  SELECT 'match', 'pitchapi', 'm_' || lpad(id::text, 6, '0'), id FROM generate_series(101,220) id""")
        self.x("""INSERT INTO ops.fetch_jobs(lane, family, entity_type, entity_id, state, run_after,
                                            attempts, updated_at, priority, last_error_code)
                  SELECT 'score', 'summary', 'match', id, 'failed', %s, 1, %s, %s, 'RESOURCE_NOT_FOUND'
                  FROM generate_series(101,220) id""", (failed, failed, planner.PRIORITY["summary"]))
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            for tick in range(25):
                planner._missed(self.db, self.now + tick * timedelta(minutes=15))
        pending = self.x("""SELECT count(*), max(priority) FROM ops.fetch_jobs
                            WHERE family='summary' AND state='pending'""").fetchone()
        self.assertEqual(pending, (planner.MISSED_A_DAY, planner.PRIORITY["missed"]))
        completed = self.now + timedelta(hours=7)
        job = jobs.claim(self.db, "score", family="summary", now=completed)
        jobs.ack(self.db, job["id"], job["lease_token"], now=completed)
        self.assertEqual(planner._missed(self.db, completed), 0)
        self.assertEqual(planner._missed(self.db, completed + timedelta(days=1, minutes=1)), 1)

    def test_an_early_finished_notification_preserves_the_original_correction_time(self):
        self.x("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id)
                  VALUES ('match', 'pitchapi', 'm_abc123', 8)""")
        kickoff = self.now - timedelta(hours=2)
        self.x("UPDATE core.matches SET status='finished', kickoff_at=%s WHERE season_id=2030 AND id=8", (kickoff,))

        def finished(when, changed=False):
            return planner.after_summary(self.db, 8, kickoff_at=kickoff, status="finished", now=when, summary_changed=changed)

        def acknowledge(when):
            job = jobs.claim(self.db, "score", family="summary", now=when)
            self.assertEqual(job["entity_id"], 8)
            jobs.ack(self.db, job["id"], job["lease_token"], now=when)

        def check_details(when):
            pending = self.x("""SELECT family::text, priority FROM ops.fetch_jobs
                                WHERE lane='details' AND entity_id=8 AND state='pending' ORDER BY id""").fetchall()
            self.assertEqual(pending, [
                (family, planner.PRIORITY["details" if family in jobs.FIRST_FAMILIES else "details_rest"])
                for family in jobs.DETAIL_FAMILIES if family != "h2h"
            ])
            for family, _priority in pending:
                job = jobs.claim(self.db, "details", family=family, now=when)
                self.assertEqual(job["entity_id"], 8)
                jobs.ack(self.db, job["id"], job["lease_token"], now=when)

        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            self.assertEqual(finished(self.now), "final")
            check_details(self.now)
            due = self.now + planner.CORRECTION_DELAY
            for n, changed in enumerate((False, True), 1):
                early = self.now + timedelta(minutes=n)
                event = dict(event_type="match.finished", match_key="m_abc123")
                self.assertEqual(webhooks.process_event(self.db, event, now=early), "woke_summary")
                acknowledge(early)
                self.assertEqual(finished(early, changed), "final")
                if changed:
                    check_details(early)
                else:
                    self.assertIsNone(jobs.claim(self.db, "details", now=early))
                self.assertEqual(self.x("SELECT next_check_at FROM ops.match_watch WHERE match_id=8").fetchone()[0], due)
            self.assertIsNone(jobs.claim(self.db, "score", now=due - timedelta(seconds=1)))
            acknowledge(due)
            self.assertEqual(finished(due, True), "corrected")
            check_details(due)
            self.assertIsNone(jobs.claim(self.db, "score", now=due + timedelta(days=1)))

    def test_only_due_jobs_reach_enqueue_and_a_failed_lineup_is_revived(self):
        # Replay the original enqueue calls for these fixtures in a savepoint. Conflicting
        # inserts consume sequence numbers, so compare job order and every field but id.
        queue = "SELECT row_number() OVER (ORDER BY id), to_jsonb(j) - 'id' AS job FROM ops.fetch_jobs j"
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            with self.db.transaction(force_rollback=True):
                for mid in (6, 7, 4, 1, 2, 3, 5, 8):
                    target = dict(entity_type="match", entity_id=mid, run_after=self.now)
                    jobs.enqueue_or_revive(self.db, "details", "lineups", priority=9 if mid in (6, 7, 4) else 5, **target)
                for mid in (6, 7, 4, 1, 2, 3, 5):
                    jobs.enqueue(self.db, "details", "h2h", entity_type="match", entity_id=mid, run_after=self.now, priority=1)
                expected = self.x(f"SELECT jsonb_agg(r)::text FROM ({queue}) r").fetchone()[0]

            counted = Mock(wraps=self.db)
            self.assertEqual(planner._lineups(counted, self.now), 5)
            self.assertEqual(planner._h2h(counted, self.now), 3)
            self.assertEqual(self.x(f"""WITH wanted AS (SELECT value FROM jsonb_array_elements(%s::jsonb)),
                                            actual AS (SELECT to_jsonb(r) FROM ({queue}) r)
                                       (TABLE wanted EXCEPT ALL TABLE actual) UNION ALL
                                       (TABLE actual EXCEPT ALL TABLE wanted)""", (expected,)).fetchall(), [])
            # Two reads, seven new jobs, one failed lineup (insert attempt and revive).
            self.assertEqual(counted.execute.call_count, 11)

    def test_waiting_jobs_take_one_read_per_rule_even_with_completed_history(self):
        self.x("""INSERT INTO ops.fetch_jobs(lane,family,entity_type,entity_id,state)
                  SELECT 'details', f::ops.fetch_family, 'match', i, 'done'
                  FROM generate_series(1,10000) i CROSS JOIN unnest('{lineups,h2h}'::text[]) f""")
        # A check at T-10 with no outstanding job must still consult this season's confirmed lineups.
        self.x("INSERT INTO ops.family_state(match_id,family,status,last_attempt_at) VALUES (6,'lineups','ok',%s)", (self.now,))
        planner._lineups(self.db, self.now)
        planner._h2h(self.db, self.now)
        self.x("ANALYZE ops.fetch_jobs, ops.match_watch, core.matches, ops.family_state")
        self.x("SET ROLE vega_collect; SET random_page_cost = 1.1; SET work_mem = '16MB'; SET max_parallel_workers_per_gather = 0")
        snapshot = "SELECT j.*, xmin::text FROM ops.fetch_jobs j WHERE state <> 'done' ORDER BY id"
        before = self.x(snapshot).fetchall()

        def nodes(node):
            yield node
            for child in node.get("Plans", ()):
                yield from nodes(child)

        for rule in (planner._lineups, planner._h2h):
            with self.subTest(rule=rule.__name__):
                counted = Mock(wraps=self.db)
                self.assertEqual(rule(counted, self.now), 0)
                self.assertEqual(counted.execute.call_count, 1)
                sql, params = counted.execute.call_args.args
                plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0][0]["Plan"]
                self.assertEqual(plan["Temp Written Blocks"], 0)
                self.assertIn("fetch_jobs_active_target", {n.get("Index Name") for n in nodes(plan)})
                for n in nodes(plan):
                    if n.get("Relation Name") == "fetch_jobs":
                        self.assertLess((n["Actual Rows"] + n.get("Rows Removed by Filter", 0)) * n["Actual Loops"], 50)
                if rule == planner._lineups:
                    self.assertEqual({n["Relation Name"] for n in nodes(plan)
                                      if n.get("Relation Name", "").startswith("lineups") and n["Actual Loops"]}, {"lineups_s2030"})
        self.assertEqual(self.x(snapshot).fetchall(), before)
