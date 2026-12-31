"""The worker asks for the data of the matches that come next while it writes the one before (Worker._read_ahead).

What must hold: the same requests, once each; written one by one, in the queue's order, by the thread that owns the
connection; one call at a time again as soon as an answer goes wrong; nothing kept when the process stops; no event lost.

DB tests need VEGA_V2_WORKER_TEST_DSN (a disposable local base).
"""

import contextlib
import io
import json
import os
import threading
import time
import unittest
import unittest.mock
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from prerequisites import required  # noqa: E402
from template_base import fresh  # noqa: E402

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_WORKER_TEST_DSN")
STACK = (Path(__file__).resolve().parents[2] / "infra/aws/worker.yaml").read_text()


class CommandTest(unittest.TestCase):
    """What production runs."""

    def command(self, task):
        block = STACK.split(f"\n  {task}:\n", 1)[1]
        return [part.strip(" '") for part in re.search(r"\n          Command: \[(.*)\]\n", block)[1].split(", ")]

    def test_the_worker_reads_ahead_and_the_backfill_keeps_its_pace(self):
        worker = self.command("WorkerTask")
        pace = float(worker[worker.index("--ahead-interval") + 1])
        self.assertGreaterEqual(pace, 0.1)  # 600 calls a minute, what the provider allows on its free plan
        self.assertNotIn("--interval", worker)  # one call at a time stays at the usual pace
        for task in ("BackfillTask", "DailyTask"):
            self.assertNotIn("--ahead-interval", self.command(task))

    def test_a_pace_the_shared_bucket_refuses_and_bounded_runs_are_errors(self):
        from vega import worker

        for extra in (["0.01"], ["0.6"], ["0.125", "--max-requests", "5"], ["0.125", "--max-jobs", "5"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                worker.main(["--ahead-interval", *extra])


class Provider:
    """Answers after `latency`, and keeps when each request started and how many were in the air."""

    def __init__(self, latency=0.15):
        self.latency, self.routes, self.wrong = latency, {}, {}
        self.asked, self.now, self.most, self.lock = [], 0, 0, threading.Lock()

    def __call__(self, request, timeout):
        path = urlparse(request.full_url).path.removeprefix("/v1")
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
            self.asked.append((time.monotonic(), path, self.now))
            wrong = self.wrong.get(path) and self.wrong[path].pop(0)
        try:
            time.sleep(self.latency)
            if wrong:
                return wrong()
            if path not in self.routes:
                return 404, {}, b'{"error":{"code":"RESOURCE_NOT_FOUND"}}'
            return 200, {}, json.dumps({"data": self.routes[path]}).encode()
        finally:
            with self.lock:
                self.now -= 1


def cut():
    raise OSError("connection reset")


@unittest.skipUnless(required(psycopg is not None and DSN, "psycopg, VEGA_V2_WORKER_TEST_DSN"), "PG18 required")
class ReadAheadTest(unittest.TestCase):
    def setUp(self):
        from test_worker import AWAY, HOME, PLAYER, details, match
        from vega import planner
        from vega.pitchapi import DbPacer, PitchClient
        from vega.store import Store
        from vega.worker import Worker

        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.kickoff = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=2)
        self.api, self.keys = Provider(), ["m_aaaaaa", "m_bbbbbb", "m_cccccc"]
        self.matches = {}
        for n, key in enumerate(self.keys):
            home, away = dict(HOME, id=f"t_h{n:05d}"), dict(AWAY, id=f"t_w{n:05d}")
            self.api.routes.update(details(key))
            self.api.routes[f"/matches/{key}/players"][0]["team_id"] = home["id"]
            for family in ("lineups", "stats"):
                self.api.routes[f"/matches/{key}/{family}"].update(home_team=home, away_team=away)
            self.api.routes["/matches/" + key] = self.matches[key] = match(key, self.kickoff, "finished", (2, 0), home=home, away=away)
        self.api.routes["/players/" + PLAYER["id"]] = PLAYER
        day = self.kickoff.date().isoformat()
        self.api.routes["/date/" + day] = {"date": day, "matches": [dict(m, status="in_play") for m in self.matches.values()]}
        # 0.5 s, the pace of one call at a time, is too long for a test: 0.2 s here.
        self.client = PitchClient("pk_test_synthetic", interval=0.2, transport=self.api, pacer=DbPacer(self.db))
        self.worker = Worker(Store(self.db), self.client, lanes=("score", "details"), ahead_interval=0.05)
        self.worker._step = 2  # as after good answers; it begins at 0 (test_it_begins_at_the_usual_pace...)
        planner.enqueue(self.db, "score", "calendar", target_date=self.kickoff.date())
        self.quiet(self.worker.step)
        self.db.execute("DELETE FROM ops.fetch_jobs")
        self.api.asked.clear()

    def quiet(self, call, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()) as self.log:
            return call(*args, **kwargs)

    def mid(self, key):
        return self.db.execute("SELECT entity_id FROM core.provider_ids WHERE provider_key=%s", (key,)).fetchone()[0]

    def queue(self, *families, keys=None, lane="details"):
        from vega.jobs import enqueue

        for key in keys or self.keys:
            for family in families:
                enqueue(self.db, lane, family, entity_type="match", entity_id=self.mid(key), run_after=datetime.now(timezone.utc) - timedelta(minutes=1))

    def drain(self, limit=200):
        def steps():
            while self.worker.step() or self.worker._provider_paused_until is not None:
                self.assertLess(len(self.api.asked), limit)
                if self.worker._provider_paused_until is not None:
                    time.sleep(0.05)
        self.quiet(steps)

    def states(self):
        return dict(self.db.execute("SELECT state::text, count(*) FROM ops.fetch_jobs WHERE run_after <= now() AND lane IN ('score', 'details') GROUP BY 1").fetchall())

    def asked(self):
        return [path for _, path, _ in self.api.asked]

    def _controlled_worker(self, transport, ahead=True):
        from vega.worker import Worker

        self.client._transport = transport
        self.client._provider_paused_until = None  # Each test scenario has an independent provider clock.
        self.client._pacer.acquire = lambda interval: 0
        self.client._jitter = lambda base: 0
        self.seconds = 0

        def advance(duration):
            self.seconds += duration

        self.client._sleep = advance
        self.client._clock = lambda: self.seconds
        start = datetime.now(timezone.utc)
        self.worker = Worker(self.worker.store, self.client, lanes=("score", "details"), ahead_interval=0.05 if ahead else 0)
        self.worker.clock = lambda: start + timedelta(seconds=self.seconds)
        return start

    def test_overlapping_refusals_keep_the_longest_deadline_in_either_order(self):
        for code, seconds in (("RATE_LIMIT_EXCEEDED", 25), ("DAILY_QUOTA_EXCEEDED", 3600), ("RATE_LIMIT_EXCEEDED", 3600)):
            for longer in (0, 1):
                for completes_first in (0, 1):
                    with self.subTest(code=code, longer=longer, first=completes_first), self.db.transaction(force_rollback=True):
                        self.queue("summary", keys=self.keys[:2], lane="score")
                        sent, meeting, finished = [], threading.Barrier(2, timeout=5), threading.Event()

                        def transport(req, timeout):
                            path = urlparse(req.full_url).path.removeprefix("/v1")
                            sent.append(path)
                            if len(sent) > 2:
                                return 200, {}, json.dumps({"data": self.api.routes[path]}).encode()
                            slot = self.keys.index(path.rsplit("/", 1)[1])
                            meeting.wait()
                            if slot == completes_first:
                                finished.set()
                            elif not finished.wait(5):
                                raise AssertionError("parallel answer did not finish")
                            reason = code if slot == longer else "RATE_LIMIT_EXCEEDED"
                            return 429, {"Retry-After": str(seconds if slot == longer else 1)}, json.dumps({"error": {"code": reason}}).encode()

                        now = self._controlled_worker(transport)
                        for _ in range(2):
                            self.assertTrue(self.quiet(self.worker.step))
                        self.seconds = 2
                        self.assertFalse(self.quiet(self.worker.step))
                        self.assertEqual(len(sent), 2)
                        self.assertEqual(self.worker._provider_paused_until, now + timedelta(seconds=seconds))

    def test_earlier_parallel_answers_cannot_speed_up_the_first_round_after_a_failure(self):
        from vega.worker import ALONE_FOR

        self.queue("events", "lineups", "player_stats", keys=self.keys[:2])
        batch = threading.Barrier(6, timeout=10)
        sent = []

        def transport(req, timeout):
            path = urlparse(req.full_url).path.removeprefix("/v1")
            sent.append(path)
            if len(sent) <= 6:
                batch.wait()
                if path == f"/matches/{self.keys[0]}/events":
                    return 200, {}, b'{"data":'
            return 200, {}, json.dumps({"data": self.api.routes[path]}).encode()

        start = self._controlled_worker(transport)
        self.worker._step = 2
        for _ in range(6):
            self.assertTrue(self.quiet(self.worker.step))
        self.assertEqual(len(sent), 6)
        self.assertEqual(self.worker._alone_until, start + timedelta(seconds=ALONE_FOR))
        self.assertEqual((self.worker._step, self.worker._good), (0, 0))
        self.assertTrue(self.quiet(self.worker.step))
        self.assertEqual(sent[-1], f"/matches/{self.keys[0]}/events")
        self.assertEqual(self.states(), {"done": 6})
        self.seconds = ALONE_FOR
        self.queue("shots", "momentum")
        self.assertTrue(self.quiet(self.worker.step))
        self.assertEqual(self.worker._ahead_pace(), (2, self.client.interval))
        self.assertEqual(len(self.worker._held), 1)
        self.drain()
        self.assertEqual(self.worker._step, 1)

    def test_long_read_ahead_deferral_still_charges_the_serial_retry(self):
        self.queue("summary", keys=self.keys[:1], lane="score")
        sent = []

        def refused(req, timeout):
            sent.append(self.seconds)
            return 503, {"Retry-After": "120"}, b'{"error":{"code":"INTERNAL_SERVER_ERROR"}}'

        now = self._controlled_worker(refused)
        self.client.retries = 0
        check = "SELECT attempts, run_after FROM ops.fetch_jobs WHERE family='summary'"
        for index in range(3):
            self.seconds = index * 120
            self.assertTrue(self.quiet(self.worker.step))
            self.assertEqual(self.db.execute(check).fetchone(), (index, now + timedelta(seconds=self.seconds + 120)))
        self.assertEqual(sent, [0, 120, 240])
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.fetch_log WHERE family='summary'").fetchone()[0], 3)

    def test_a_late_job_waits_for_the_later_of_the_outage_and_server_deadlines(self):
        for delay, expected in ((120, 600), (3600, 3600)):
            with self.subTest(delay=delay), self.db.transaction(force_rollback=True):
                self.queue("summary", keys=self.keys[:1], lane="score")
                self.db.execute("UPDATE ops.fetch_jobs SET attempts=5,last_error_code='HTTP_SERVER_ERROR'")
                sent = []

                def unavailable(req, timeout):
                    sent.append((self.seconds, timeout))
                    return 503, {"Retry-After": str(delay)}, b'{"error":{"code":"INTERNAL_SERVER_ERROR"}}'

                self._controlled_worker(unavailable)
                self.assertTrue(self.quiet(self.worker.step))
                self.seconds = expected - 1
                self.assertFalse(self.quiet(self.worker.step))
                self.seconds = expected
                self.assertTrue(self.quiet(self.worker.step))
                self.assertEqual(sent, [(0, 10), (expected, 10)])

    def test_an_earlier_kickoff_and_webhook_cannot_shorten_a_provider_hold(self):
        from vega import planner, webhooks

        key = self.keys[0]
        self.queue("summary", keys=[key], lane="score")
        sent = []

        def transport(req, timeout):
            sent.append(self.seconds)
            if len(sent) == 1:
                return 503, {"Retry-After": "120"}, b'{"error":{"code":"INTERNAL_SERVER_ERROR"}}'
            return 200, {}, json.dumps({"data": self.matches[key]}).encode()

        start = self._controlled_worker(transport)
        self.assertTrue(self.quiet(self.worker.step))
        self.seconds = 5
        now = self.worker.clock()
        planner.observe(self.db, self.mid(key), kickoff_at=self.kickoff, status="finished", now=now)
        event = {"event_type": "match.finished", "match_key": key}
        self.assertEqual(webhooks.process_event(self.db, event, now=now), "woke_summary")
        self.assertEqual(self.db.execute("SELECT priority, run_after FROM ops.fetch_jobs WHERE family='summary'").fetchone(),
                         (webhooks.WEBHOOK_PRIORITY, start + timedelta(seconds=120)))
        self.assertFalse(self.quiet(self.worker.step))
        self.seconds = 120
        self.assertTrue(self.quiet(self.worker.step))
        self.assertEqual(sent, [0, 120])

    def test_a_reconnected_worker_keeps_the_pause_on_its_live_client(self):
        from vega.worker import Worker

        self.queue("summary", keys=self.keys[:1], lane="score")
        sent = []

        def refused(req, timeout):
            sent.append(self.seconds)
            return 429, {"Retry-After": "3600"}, b'{"error":{"code":"RATE_LIMIT_EXCEEDED"}}'

        self._controlled_worker(refused)
        self.client.retries = 0
        self.assertTrue(self.quiet(self.worker.step))
        self.queue("summary", keys=self.keys[1:2], lane="score")
        other = Worker(self.worker.store, self.client, lanes=("score",), clock=self.worker.clock, ahead_interval=0.05)
        self.seconds = 5
        self.assertFalse(self.quiet(other.step))
        self.seconds = 3600
        self.assertTrue(self.quiet(other.step))
        self.assertEqual(sent, [0, 3600])

    def test_a_held_response_cannot_start_a_team_lookup_during_a_pause(self):
        self.queue("summary", keys=self.keys[:2], lane="score")
        sent = []
        both = threading.Barrier(2, timeout=5)

        def transport(req, timeout):
            path = urlparse(req.full_url).path.removeprefix("/v1")
            sent.append(path)
            if path.startswith("/teams/"):
                return 200, {}, b'{"data":{"id":"t_zzzzzz","name":"Other"}}'
            both.wait()
            if path.endswith(self.keys[0]):
                return 429, {"Retry-After": "3600"}, b'{"error":{"code":"RATE_LIMIT_EXCEEDED"}}'
            match = dict(self.matches[self.keys[1]], home_team={"id": "t_zzzzzz"})
            return 200, {}, json.dumps({"data": match}).encode()

        start = self._controlled_worker(transport)
        self.assertTrue(self.quiet(self.worker.step))
        self.seconds = 2
        self.assertTrue(self.quiet(self.worker.step))
        self.assertCountEqual(sent, [f"/matches/{key}" for key in self.keys[:2]])
        self.assertEqual(self.db.execute("""SELECT state, attempts, run_after FROM ops.fetch_jobs
                                            WHERE entity_id=%s AND family='summary'""", (self.mid(self.keys[1]),)).fetchone(),
                         ("pending", 0, start + timedelta(seconds=3600)))

    def test_a_serial_limit_longer_than_the_client_sleep_returns_to_the_queue(self):
        self.queue("summary", keys=self.keys[:2], lane="score")
        sent = []

        def transport(req, timeout):
            sent.append(self.seconds)
            if len(sent) == 1:
                return 429, {"Retry-After": "3600"}, b'{"error":{"code":"RATE_LIMIT_EXCEEDED"}}'
            key = req.full_url.rsplit("/", 1)[1]
            return 200, {}, json.dumps({"data": self.matches[key]}).encode()

        self._controlled_worker(transport, ahead=False)
        self.assertTrue(self.quiet(self.worker.step))
        self.assertEqual(sent, [0])
        self.seconds = 3599
        self.assertFalse(self.quiet(self.worker.step))
        self.seconds = 3600
        self.assertTrue(self.quiet(self.worker.step))
        self.assertEqual(sent, [0, 3600])

    def test_a_serial_refusal_preserves_the_provider_deadline_for_other_queued_matches(self):
        self.queue("summary", keys=self.keys[:2], lane="score")
        sent = []

        def refused(req, timeout):
            sent.append(req.full_url)
            return 429, {"Retry-After": "25"}, b'{"error":{"code":"RATE_LIMIT_EXCEEDED"}}'

        self._controlled_worker(refused, ahead=False)
        self.client.retries = 0
        self.quiet(self.worker.step)
        self.seconds = 2
        self.quiet(self.worker.step)
        self.assertEqual(len(sent), 1)
        self.seconds = 25
        self.quiet(self.worker.step)
        self.assertEqual(len(sent), 2)

    def test_retry_after_on_an_unavailable_summary_also_applies_to_the_queue(self):
        for ahead in (False, True):
            with self.subTest(ahead=ahead), self.db.transaction(force_rollback=True):
                sent = []
                self.queue("summary", keys=self.keys[:1], lane="score")

                def transport(req, timeout):
                    sent.append(self.seconds)
                    if len(sent) == 1:
                        return 503, {"Retry-After": "5"}, b'{"error":{"code":"INTERNAL_SERVER_ERROR"}}'
                    return 200, {}, json.dumps({"data": self.matches[self.keys[0]]}).encode()

                self._controlled_worker(transport, ahead)
                self.quiet(self.worker.step)
                if ahead:
                    self.seconds = 4.999
                    self.quiet(self.worker.step)
                    self.assertEqual(sent, [0])
                    self.seconds = 5
                    self.quiet(self.worker.step)
                self.assertEqual(sent, [0, 5])

    def test_a_late_summary_gets_one_ten_second_attempt_and_other_matches_continue(self):
        for ahead in (False, True):
            with self.subTest(ahead=ahead), self.db.transaction(force_rollback=True):
                self.queue("summary", keys=self.keys[:1], lane="score")
                self.db.execute("UPDATE ops.fetch_jobs SET attempts=5,last_error_code='HTTP_SERVER_ERROR'")
                # A successful summary also schedules a later check. Only the two original jobs are charged.
                self.queue("summary", keys=self.keys[1:2], lane="score")
                sent = []

                def transport(req, timeout):
                    key = req.full_url.rsplit("/", 1)[1]
                    sent.append((key, timeout))
                    if key == self.keys[0]:
                        return 503, {}, b'{"error":{"code":"INTERNAL_SERVER_ERROR"}}'
                    return 200, {}, json.dumps({"data": self.matches[key]}).encode()

                self._controlled_worker(transport, ahead)
                for _ in range(3):
                    self.quiet(self.worker.step)
                self.assertEqual([t for key, t in sent if key == self.keys[0]], [10])
                self.assertIn((self.keys[1], 30), sent)
                self.assertEqual(self.db.execute("""SELECT attempts,state::text FROM ops.fetch_jobs
                                      WHERE family='summary' ORDER BY id LIMIT 2""").fetchall(), [(6, "pending"), (1, "done")])
                self.assertEqual(self.db.execute("SELECT count(*) FROM ops.fetch_log WHERE family='summary'").fetchone()[0], 2)

    def test_asked_for_together_once_each_and_written_in_order(self):
        from vega.pitchapi import Ahead

        self.queue("events", "lineups", "player_stats", "shots", "heatmaps")
        order = [row[0] for row in self.db.execute("SELECT id FROM ops.fetch_jobs ORDER BY priority DESC, run_after, id")]
        ran, waited, me = [], [], threading.get_ident()
        details, sent = self.worker.details, Ahead.sent

        def run(job):
            ran.append((job["id"], threading.get_ident()))
            return details(job)

        def idle(answer):
            waited.append(self.db.info.transaction_status)
            return sent(answer)

        with unittest.mock.patch.object(self.worker, "details", run), unittest.mock.patch.object(Ahead, "sent", idle):
            self.drain()
        self.assertEqual(ran, [(job, me) for job in order])
        self.assertEqual(set(waited), {psycopg.pq.TransactionStatus.IDLE})
        self.assertEqual((len(self.asked()), len(set(self.asked()))), (15, 15))
        self.assertGreater(self.api.most, 1)
        self.assertLessEqual(self.api.most, 8)
        starts = [at for at, _, _ in self.api.asked]
        self.assertGreaterEqual(min(b - a for a, b in zip(starts, starts[6:])), 6 * 0.05 - 0.08)  # the shared pace, whatever the threads
        self.assertEqual(self.states(), {"done": 15})
        self.assertEqual(self.db.execute("SELECT count(*), count(DISTINCT duration_ms >= 100), min(duration_ms) >= 100 FROM ops.fetch_log WHERE family <> 'calendar'").fetchone(), (15, 1, True))
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.player_match_stats").fetchone()[0], 3)

    def pace(self):
        """How many at once at most and how close together, as Worker says it: its last line."""
        return re.findall(r"^read ahead: at_once=(\d+) per_minute=(\d+) (\S+)", self.log.getvalue(), re.M)

    def test_it_begins_at_the_usual_pace_and_goes_faster_only_while_answers_are_good(self):
        self.worker._step, self.api.latency = 0, 0.5
        self.queue("events", "lineups", "player_stats", "shots", "momentum", "team_stats", "heatmaps", "network")
        self.drain()
        self.assertEqual(self.pace(), [("2", "300", "start"), ("4", "600", "good_answers"), ("8", "1200", "good_answers")])
        starts = [at for at, _, _ in self.api.asked]
        self.assertGreaterEqual(min(b - a for a, b in zip(starts, starts[1:5])), 0.18)  # the usual pace: 0.2 s here
        self.assertGreaterEqual(min(b - a for a, b in zip(starts[5:], starts[6:12])), 0.08)
        self.assertLessEqual(max(now for _, _, now in self.api.asked[:5]), 2)
        self.assertLessEqual(max(now for _, _, now in self.api.asked[:12]), 4)
        self.assertGreater(self.api.most, 4)
        self.assertEqual((self.states(), len(self.asked()), len(set(self.asked()))), ({"done": 24}, 24, 24))

    def test_answers_that_get_slower_bring_back_the_usual_pace(self):
        from vega import worker as worker_mod

        self.queue("events", "lineups", "player_stats", "shots", "momentum", "team_stats")
        with unittest.mock.patch.object(worker_mod, "AHEAD_FAST", 0.1):
            self.drain()
        self.assertEqual(self.pace(), [("8", "1200", "start"), ("2", "300", "slow_answer")])
        self.assertLessEqual(max(now for _, _, now in self.api.asked[-6:]), 2)
        self.assertEqual((self.states(), len(self.asked()), len(set(self.asked()))), ({"done": 18}, 18, 18))

    def test_a_refusal_brings_back_the_usual_pace_for_hours_and_a_restart_does_not_forget_it(self):
        from vega.pitchapi import DbPacer, PitchClient
        from vega.store import Store
        from vega.worker import Worker

        self.queue("events", "lineups", "player_stats")
        bad = f"/matches/{self.keys[0]}/lineups"
        self.api.wrong = {bad: [lambda: (429, {"Retry-After": "1"}, b'{"error":{"code":"RATE_LIMIT_EXCEEDED"}}')]}
        self.drain()
        self.assertEqual(self.pace(), [("8", "1200", "start"), ("1", "300", "RATE_LIMIT_EXCEEDED")])
        self.assertIn("RATE_LIMIT_EXCEEDED for_s=21600\n", self.log.getvalue())
        self.assertRetryAlone(bad, gap=0.9, seconds=600)
        first, retry = (at for at, path, _ in self.api.asked if path == bad)
        self.assertGreaterEqual(retry - first, 1, "Retry-After")
        self.assertAlmostEqual(self.db.execute("SELECT extract(epoch FROM slowed_until - now())::float FROM ops.rate_bucket WHERE bucket = 'pitchapi-ahead'").fetchone()[0], 6 * 3600, delta=60)
        # A pace that was not the usual one was refused: the usual one is back after a minute, not ten, for the backfill too.
        self.assertFalse(self.client.slowed)
        self.assertLess(self.db.execute("SELECT extract(epoch FROM slowed_until - now())::float FROM ops.rate_bucket WHERE bucket = 'pitchapi'").fetchone()[0], 61)
        self.db.execute("DELETE FROM ops.rate_bucket WHERE bucket = 'pitchapi'")
        self.api.most = 0
        self.worker = Worker(Store(self.db), PitchClient("pk_test_synthetic", interval=0.2, transport=self.api, pacer=DbPacer(self.db)),
                             lanes=("score", "details"), ahead_interval=0.05)
        self.queue("momentum", "team_stats")
        self.drain()
        self.assertEqual((self.api.most, self.pace(), self.states()), (1, [("1", "300", "switched_off")], {"done": 15}))
        self.db.execute("UPDATE ops.rate_bucket SET slowed_until = now() - interval '1 second' WHERE bucket = 'pitchapi-ahead'")
        self.worker._looked, self.api.latency = float("-inf"), 0.3
        self.queue("shots", "heatmaps")
        self.drain()
        self.assertGreater(self.api.most, 1)

    def test_it_is_switched_off_and_on_without_a_deploy(self):
        from vega import worker as worker_mod

        def switch(to):
            with unittest.mock.patch.dict(os.environ, {"V2_DATABASE_URL": DSN}), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(worker_mod.main(["--read-ahead", to]), 0)
            return out.getvalue()

        self.assertIn("read ahead: off", switch("off"))
        with unittest.mock.patch.object(worker_mod, "AHEAD_LOOK", 0), unittest.mock.patch.object(self.client, "ahead", side_effect=AssertionError):
            self.queue("events", "lineups", keys=self.keys[:2])
            leases = []
            with unittest.mock.patch.object(self.worker, "details", side_effect=lambda job, run=self.worker.details: (leases.append(self.leases()), run(job))):
                self.drain()
        self.assertEqual((self.api.most, self.states()), (1, {"done": 4}))
        self.assertEqual({len(held) for held in leases}, {1})  # one job taken at a time, for five minutes, as without --ahead-interval
        self.assertGreater(min(left for held in leases for left in held.values()), 290)
        self.assertIn("read ahead: on", switch("on"))
        self.queue("shots", "momentum", "team_stats")
        with unittest.mock.patch.object(worker_mod, "AHEAD_LOOK", 0):
            self.drain()
        self.assertGreater(self.api.most, 1)
        self.assertEqual(self.states(), {"done": 13})

    def test_switched_off_while_jobs_are_held_it_writes_them_and_takes_no_other(self):
        from vega import worker as worker_mod

        self.queue("events", "lineups", "player_stats", "shots", "momentum")
        self.quiet(self.worker.step)
        held = len(self.worker._held)
        self.assertGreater(held, 1)
        worker_mod.switch_ahead(self.db, False)
        with unittest.mock.patch.object(worker_mod, "AHEAD_LOOK", 0):
            for left in range(held - 1, -1, -1):
                self.quiet(self.worker.step)
                self.assertEqual(len(self.worker._held), left)
            self.drain()
        self.assertEqual((self.states(), len(self.asked()), len(set(self.asked()))), ({"done": 15}, 15, 15))

    def test_whatever_goes_wrong_in_asking_ahead_the_job_runs_alone(self):
        self.queue("events", "lineups", keys=self.keys[:2])
        with unittest.mock.patch.object(self.client, "ahead", side_effect=ValueError("a bug")):
            self.drain()
        self.assertEqual((self.api.most, self.states(), len(self.asked())), (1, {"done": 4}, 4))

    def test_an_answer_that_goes_wrong_brings_back_one_call_at_a_time(self):
        from vega.worker import ALONE_FOR

        wrong = {
            "500": lambda: (500, {}, b"<html>"),
            "garbage": lambda: (200, {}, b'{"data":'),
            "cut": cut,
        }
        families = ("events", "lineups", "player_stats")
        for name, answer in wrong.items():
            with self.subTest(name):
                self.db.execute("DELETE FROM ops.fetch_jobs; DELETE FROM ops.rate_bucket; DELETE FROM ops.fetch_log")
                self.worker._alone_until, self.worker._step, self.worker._looked, self.api.most = None, 2, float("-inf"), 0
                self.api.asked.clear()
                self.queue(*families)
                bad = f"/matches/{self.keys[0]}/lineups"
                self.api.wrong = {bad: [answer]}
                self.drain()
                self.assertRetryAlone(bad, gap=0.18, seconds=ALONE_FOR)

    def assertRetryAlone(self, bad, *, gap, seconds):
        self.assertEqual(self.states(), {"done": 9})
        # Nothing is counted against the job, and every other answer is used: that one alone is asked for again.
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.fetch_jobs WHERE lane = 'details' AND (attempts <> 1 OR last_error_code IS NOT NULL)").fetchone()[0], 0)
        self.assertEqual(Counter(self.asked()) - Counter(set(self.asked())), Counter({bad: 1}))
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.fetch_log WHERE error_code IS NOT NULL").fetchone()[0], 1)
        again = max(n for n, path in enumerate(self.asked()) if path == bad)
        alone = self.api.asked[again:]
        self.assertGreater(len(alone), 1)
        self.assertEqual({now for _, _, now in alone}, {1})
        gaps = [b[0] - a[0] for a, b in zip(alone, alone[1:])]
        self.assertGreaterEqual(min(gaps), gap)
        left = (self.worker._alone_until - datetime.now(timezone.utc)).total_seconds()
        self.assertGreater(left, seconds - 30)
        self.assertEqual((self.worker._step, self.pace()[-1][0]), (0, "1"))

    def test_a_slow_provider_is_asked_one_thing_at_a_time_then_together_again(self):
        from vega import worker as worker_mod

        self.queue("events", "lineups", "player_stats", "shots")
        with unittest.mock.patch.object(worker_mod, "AHEAD_SLOW", 0.1), unittest.mock.patch.object(worker_mod, "ALONE_FOR", 600):
            self.drain()
        self.assertEqual({now for _, _, now in self.api.asked[8:]}, {1})
        self.assertEqual((self.states(), len(self.asked()), len(set(self.asked()))), ({"done": 12}, 12, 12))
        self.worker._alone_until, self.api.most, self.api.latency = datetime.now(timezone.utc), 0, 0.3
        self.queue("momentum", "team_stats")
        self.drain()
        self.assertGreater(self.api.most, 1)

    def test_a_job_the_provider_never_answers_fails_as_it_did(self):
        self.queue("events", "lineups", keys=self.keys[:1])
        self.api.wrong = {f"/matches/{self.keys[0]}/events": [cut] * 9}
        self.client._jitter = lambda base: 0
        self.drain()
        self.assertEqual(self.db.execute("SELECT family::text, state::text, attempts, last_error_code FROM ops.fetch_jobs WHERE lane = 'details' ORDER BY id").fetchall(),
                         [("events", "pending", 1, "TRANSPORT_ERROR"), ("lineups", "done", 1, None)])
        self.assertEqual(self.asked().count(f"/matches/{self.keys[0]}/events"), 1 + 4)  # ahead, then the client's four attempts

    def test_what_is_held_goes_back_to_the_queue_when_the_process_stops(self):
        self.queue("events", "lineups", "player_stats", "shots")
        self.quiet(self.worker.step)
        self.assertGreater(self.states()["leased"], 1)
        stopping = []

        def written(job, run=self.worker.details):
            stopping.append(True)
            return run(job)

        with unittest.mock.patch.object(self.worker, "details", written):
            self.quiet(self.worker.run, stop=lambda: bool(stopping), plan_every=3600)
        self.assertEqual(self.states(), {"done": 2, "pending": 10})
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.fetch_jobs WHERE lane = 'details' AND state = 'pending' AND (attempts <> 0 OR lease_token IS NOT NULL)").fetchone()[0], 0)

    def leases(self):
        """Seconds left to each lease, by its job."""
        return dict(self.db.execute("SELECT id, extract(epoch FROM lease_until - clock_timestamp())::float FROM ops.fetch_jobs WHERE state = 'leased'").fetchall())

    def test_a_process_killed_leaves_its_jobs_a_minute_and_the_one_being_written_as_before(self):
        self.queue("events", "lineups", "player_stats", "shots")
        written = []

        def run(job, real=self.worker.details):
            written.append(self.leases().pop(job["id"]))
            return real(job)

        with unittest.mock.patch.object(self.worker, "details", run):
            self.quiet(self.worker.step)
            left = self.leases()
            self.assertGreater(len(left), 1)
            self.assertLessEqual(max(left.values()), 60)
            self.drain()
        self.assertGreater(min(written), 290)  # LEASE_SECONDS from its turn, however long it was held
        # Nothing else than the lease holds them: another process takes them a minute later.
        from vega.jobs import claim

        self.queue("momentum", "team_stats", "heatmaps")
        self.assertTrue(self.worker._read_ahead())
        later, taken = datetime.now(timezone.utc) + timedelta(seconds=61), 0
        while claim(self.db, "details", now=later):
            taken += 1
        self.assertEqual(taken, 9)

    def test_a_write_that_lasts_loses_none_of_the_jobs_after_it(self):
        # 61 s in one write (the calculator holding the match): the leases of those held have run out, nobody took them.
        self.queue("events", "lineups", "player_stats", "shots")
        self.quiet(self.worker.step)
        held = [job["id"] for job, _ in self.worker._held]
        self.assertGreater(len(held), 1)
        self.db.execute("UPDATE ops.fetch_jobs SET lease_until = now() - interval '1 second' WHERE id = ANY(%s)", (held,))
        for job, _ in self.worker._held:
            job["lease_until"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.drain()
        self.assertEqual((self.states(), len(self.asked()), len(set(self.asked()))), ({"done": 12}, 12, 12))
        self.assertEqual(self.db.execute("SELECT max(attempts) FROM ops.fetch_jobs WHERE lane = 'details'").fetchone()[0], 1)

    def test_a_job_another_worker_took_meanwhile_is_left_to_it(self):
        from vega.jobs import ack, claim

        self.queue("events", "lineups", "player_stats", "shots")
        self.quiet(self.worker.step)
        held = [job["id"] for job, _ in self.worker._held]
        self.db.execute("UPDATE ops.fetch_jobs SET lease_until = now() - interval '1 second' WHERE id = ANY(%s)", (held,))
        taken = []
        while len(taken) < len(held):
            taken.append(claim(self.db, "details", now=datetime.now(timezone.utc)))
        self.assertLessEqual(set(held) - {job["id"] for job in taken}, set())
        ran = []
        with unittest.mock.patch.object(self.worker, "details", lambda job, real=self.worker.details: (ran.append(job["id"]), real(job))):
            self.drain()
        self.assertFalse(set(ran) & set(held))
        for job in taken:
            ack(self.db, job["id"], job["lease_token"])
        self.assertEqual(self.states(), {"done": 12})

    def test_nothing_is_asked_while_a_429_says_to_wait_not_even_the_calendar_held(self):
        from vega.jobs import enqueue

        self.queue("summary", keys=self.keys[:1], lane="score")
        day = "/date/" + self.kickoff.date().isoformat()
        enqueue(self.db, "score", "calendar", target_date=self.kickoff.date(), run_after=datetime.now(timezone.utc) - timedelta(seconds=30))
        first = "/matches/" + self.keys[0]
        self.api.wrong = {first: [lambda: (429, {"Retry-After": "1"}, b'{"error":{"code":"RATE_LIMIT_EXCEEDED"}}')]}
        while len(self.asked()) < 3:
            self.quiet(self.worker.step)
            time.sleep(0.05)
        self.assertEqual(self.asked(), [first, first, day])
        self.assertGreaterEqual(self.api.asked[1][0] - self.api.asked[0][0], 1)

    def test_nothing_is_held_when_the_planner_runs_or_an_event_is_read(self):
        # An event about a match whose job is claimed would be lost: enqueue_or_accelerate only moves a pending one.
        from vega import worker as worker_mod

        self.queue("events", "lineups", "player_stats", "shots")
        held, test = [], self

        class Events:
            def list_pending(self, limit=50):
                held.append(test.states().get("leased", 0))
                return []

        def plan(conn, now, *, slow):
            held.append(test.states().get("leased", 0))

        self.worker.webhook_queue, most = Events(), []
        step = self.worker.step

        def counted():
            worked = step()
            most.append(self.states().get("leased", 0))
            return worked

        with unittest.mock.patch.object(worker_mod.planner, "plan", plan), unittest.mock.patch.object(self.worker, "step", counted):
            self.quiet(self.worker.run, stop=lambda: self.states() == {"done": 12}, plan_every=0.1, webhook_every=0.02, idle_sleep=0.05)
        self.assertGreater(max(most), 1)
        self.assertGreater(len(held), 2)  # the first round's plan and events, then at least one while jobs were held
        self.assertEqual(set(held), {0})
        self.assertEqual(self.worker.done, 12)

    def test_take_only_shared_slots_inside_the_read_ahead_window(self):
        for slots, sent in (([1.2], []), ([0.8, 1.3], [0.8])):
            with self.subTest(slots=slots), self.db.transaction(force_rollback=True):
                self.queue("summary", keys=self.keys[:2], lane="score")
                with unittest.mock.patch.object(self.client._pacer, "acquire", side_effect=slots), \
                        unittest.mock.patch.object(self.client, "ahead") as request:
                    self.assertTrue(self.quiet(self.worker._read_ahead))
                    self.worker.release_held()
                    self.assertEqual([call.kwargs["wait"] for call in request.call_args_list], sent)

    def test_a_result_is_read_ahead_and_a_calendar_runs_alone(self):
        from vega.jobs import enqueue

        self.queue("summary", lane="score")
        enqueue(self.db, "score", "calendar", target_date=self.kickoff.date(), run_after=datetime.now(timezone.utc) - timedelta(seconds=30))
        with unittest.mock.patch.object(self.worker, "calendar", side_effect=lambda job, run=self.worker.calendar: (self.assertFalse(self.worker._held), run(job))):
            self.drain()
        first = self.asked()[:4]
        self.assertEqual(first, [*("/matches/" + key for key in self.keys), "/date/" + self.kickoff.date().isoformat()])
        self.assertEqual(self.api.asked[3][2], 1)
        # The three results gave their matches' details, all read.
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.matches WHERE status = 'finished'").fetchone()[0], 3)
        self.assertEqual((len(self.asked()), self.states()), (4 + 3 * 12, {"done": 4 + 3 * 12}))

    def test_a_refused_answer_survives_a_key_change_lost_lease_and_shutdown(self):
        for reason in ("changed_key", "lost_lease", "released"):
            with self.subTest(reason=reason), self.db.transaction(force_rollback=True):
                key = self.keys[0]
                self.queue("summary", keys=[key], lane="score")
                sent = []

                def refuse(req, timeout):
                    sent.append((self.seconds, req.full_url.split("/")[-1]))
                    if len(sent) == 1:
                        return 429, {"Retry-After": "3600"}, b'{"error":{"code":"RATE_LIMIT_EXCEEDED"}}'
                    return 404, {}, b'{"error":{"code":"RESOURCE_NOT_FOUND"}}'

                start = self._controlled_worker(refuse)
                self.client.retries = 0
                self.assertTrue(self.quiet(self.worker._read_ahead))
                self.assertTrue(self.worker._held[0][1].sent())
                if reason == "changed_key":
                    self.db.execute("UPDATE core.provider_ids SET provider_key='m_zzzzzz' WHERE provider_key=%s", (key,))
                    self.quiet(self.worker.step)
                elif reason == "lost_lease":
                    self.db.execute("UPDATE ops.fetch_jobs SET lease_token=gen_random_uuid() WHERE family='summary'")
                    self.quiet(self.worker.step)
                else:
                    self.quiet(self.worker.release_held)
                self.assertEqual(sent, [(0, key)])
                self.assertEqual(self.worker._provider_paused_until, start + timedelta(hours=1))
                self.assertTrue(self.db.execute("""SELECT slowed_until > now() + interval '5 hours'
                                                FROM ops.rate_bucket WHERE bucket='pitchapi-ahead'""").fetchone()[0])
                self.assertEqual(self.db.execute("SELECT count(*) FROM ops.fetch_log WHERE family='summary'").fetchone()[0], 1)
                self.assertFalse(self.quiet(self.worker.step))

    def test_a_match_whose_key_changed_meanwhile_is_asked_for_again(self):
        self.queue("events", "momentum", keys=self.keys[:1])
        self.assertTrue(self.worker._read_ahead())
        self.db.execute("UPDATE core.provider_ids SET provider_key = 'm_zzzzzz' WHERE provider_key = %s", (self.keys[0],))
        for suffix in ("/events", "/momentum"):
            self.api.routes["/matches/m_zzzzzz" + suffix] = self.api.routes[f"/matches/{self.keys[0]}{suffix}"]
        self.drain()
        self.assertEqual(self.asked()[2:], ["/matches/m_zzzzzz/events", "/matches/m_zzzzzz/momentum"])
        self.assertEqual(self.states(), {"done": 2})

    def test_two_workers_share_the_queue_and_the_pace(self):
        from vega.pitchapi import DbPacer, PitchClient
        from vega.store import Store, connect_local
        from vega.worker import Worker

        self.queue("events", "lineups", "player_stats", "shots", "momentum", "team_stats")
        other = connect_local(DSN)
        self.addCleanup(other.close)
        second = Worker(Store(other), PitchClient("pk_test_synthetic", interval=0.2, transport=self.api, pacer=DbPacer(other)),
                        lanes=("score", "details"), ahead_interval=0.05)
        second._step = 2
        thread = threading.Thread(target=lambda: [None for _ in iter(second.step, False)])
        with contextlib.redirect_stdout(io.StringIO()):
            thread.start()
            while self.worker.step():
                pass
            thread.join(30)
        self.assertEqual((self.states(), len(self.asked()), len(set(self.asked()))), ({"done": 18}, 18, 18))
        self.assertGreater(second.results[("shots", "ok")] + second.results[("events", "ok")], 0)
        starts = sorted(at for at, _, _ in self.api.asked)
        self.assertGreaterEqual((starts[-1] - starts[0]) / 17, 0.045)


if __name__ == "__main__":
    unittest.main()
