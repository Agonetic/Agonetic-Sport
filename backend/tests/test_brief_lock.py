"""A migration that locks an existing table for an instant applies while the worker runs
(docs/audits/2026-12-25/FAILURE_MODES_BRIEF_LOCK.md, BL2 to BL7, BL10, BL12; the guardrail in test_db_guardrails.py, the Deploy in
test_deploy_flow.py).

The real `python -m vega.migrate` of a copy of this backend with files of its own after this tree's, on a disposable
base, other sessions holding the table meanwhile.
"""

import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from prerequisites import required  # noqa: E402

try:
    import psycopg
    from template_base import fresh
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_DEPLOY_TEST_DSN")
BRIEF = "-- vega:brief-lock\nSET LOCAL lock_timeout = '3s';\n"
ADD = BRIEF + "ALTER TABLE ops.brief_probe ADD COLUMN women boolean NOT NULL DEFAULT false;\n"


@required(psycopg is not None and DSN, "psycopg and VEGA_V2_DEPLOY_TEST_DSN (a local vega_v2_deploy_test base)")
class BriefLockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="vega-brief-lock-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)

    def setUp(self):
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE ops.brief_probe (id integer PRIMARY KEY)")
        self.db.execute("INSERT INTO ops.brief_probe SELECT generate_series(1, 100)")
        self.tree = Path(tempfile.mkdtemp(dir=self.tmp))
        for part in ("vega", "sql"):
            shutil.copytree(ROOT / part, self.tree / part, ignore=shutil.ignore_patterns("__pycache__"))

    def file(self, name, text):
        (self.tree / "sql" / name).write_text(text)

    def migrate(self, *args, wait=True):
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(self.tree), "V2_MIGRATION_DATABASE_URL": DSN}
        run = subprocess.Popen([sys.executable, "-m", "vega.migrate", *args], cwd=self.tree, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: run.poll() is None and run.kill())
        return self.ended(run) if wait else run

    @staticmethod
    def ended(run):
        out, err = run.communicate(timeout=60)
        return run.returncode, out + err

    def applied(self, name):
        return self.db.execute("SELECT count(*) FROM ops.schema_migrations WHERE version = %s", (name,)).fetchone()[0] == 1

    def has_column(self):
        return self.db.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'ops' AND table_name = 'brief_probe' AND column_name = 'women'").fetchone()[0] == 1

    def holding(self, statement="SELECT count(*) FROM ops.brief_probe"):
        """Another session in a transaction that has read (or written) the table, as a calculation does."""
        other = psycopg.connect(DSN)
        self.addCleanup(other.close)
        other.execute(statement)
        return other

    def test_BL2_a_table_held_for_a_while(self):
        self.file("901_brief.sql", ADD)
        # BL3 covers a reader that stays. Release this writer only after the
        # first refusal, however long Python and the database took to start.
        other = self.holding("INSERT INTO ops.brief_probe VALUES (1000)")
        run = self.migrate("--online", wait=False)
        ready, _, _ = select.select([run.stderr], [], [], 30)
        self.assertTrue(ready, "no lock refusal from the migrator")
        refusal = run.stderr.readline()
        self.assertIn("901_brief.sql", refusal)
        self.assertIn("attempt 1 of 5", refusal)
        self.assertIsNone(run.poll(), "it asks again")
        self.assertFalse(self.applied("901_brief.sql"))
        other.commit()
        code, said = self.ended(run)
        self.assertEqual(code, 0, said)
        self.assertTrue(self.applied("901_brief.sql") and self.has_column())

    def test_BL3_BL6_a_table_that_stays_held(self):
        self.file("900_online.sql", "-- vega:online\nCREATE TABLE ops.brief_before (id integer);\n")
        self.file("901_brief.sql", ADD)
        self.file("902_online.sql", "-- vega:online\nCREATE TABLE ops.brief_after (id integer);\n")
        other = self.holding()
        started = time.monotonic()
        code, said = self.migrate("--online")
        self.assertEqual(code, 3, said)
        self.assertGreater(time.monotonic() - started, 14, "five attempts of 3 s")
        self.assertIn("STOP_REQUIRED", said)
        self.assertIn("901_brief.sql", said)
        self.assertEqual([self.applied(n) for n in ("900_online.sql", "901_brief.sql", "902_online.sql")], [True, False, False])
        self.assertFalse(self.has_column())
        # What the Deploy does next: the services stopped (their sessions gone), the full migrate.
        other.close()
        code, said = self.migrate()
        self.assertEqual(code, 0, said)
        self.assertTrue(self.has_column() and self.applied("902_online.sql"))

    def test_BL4_BL10_a_file_longer_than_an_instant(self):
        self.file("901_brief.sql", ADD + "SELECT pg_sleep(4);\nSELECT pg_sleep(4);\n")
        started = time.monotonic()
        code, said = self.migrate("--online")
        seconds = time.monotonic() - started
        self.assertEqual(code, 3, said)
        self.assertIn("STOP_REQUIRED", said)
        self.assertLess(seconds, 11, "ended at 6 s, asked once")
        self.assertFalse(self.has_column())
        code, said = self.migrate()  # the services stopped: no limit
        self.assertEqual(code, 0, said)
        self.assertTrue(self.has_column())

    def test_BL5_an_error_in_the_file_never_stops_the_services(self):
        self.file("901_brief.sql", ADD + "SELECT 1 / 0;\n")
        code, said = self.migrate("--online")
        self.assertEqual(code, 1, said)
        self.assertNotIn("STOP_REQUIRED", said)
        self.assertFalse(self.has_column())

    def test_BL6_an_unmarked_file_stops_the_services_before_anything_is_applied(self):
        self.file("901_brief.sql", ADD)
        self.file("902_unmarked.sql", "CREATE TABLE ops.brief_unmarked (id integer);\n")
        code, said = self.migrate("--online")
        self.assertEqual(code, 3, said)
        self.assertIn("902_unmarked.sql", said)
        self.assertNotIn("901_brief.sql", said)
        self.assertFalse(self.has_column())

    def migrate_under_load(self, clients, query):
        """Start the migration only after each session has completed its first operation."""
        stop = threading.Event()
        ready = threading.Barrier(clients + 1, timeout=15)
        failures, threads = [], []

        def run(slot):
            try:
                with psycopg.connect(DSN, autocommit=True, prepare_threshold=None, connect_timeout=5,
                                     options="-c statement_timeout=10000") as db:
                    query(db, slot, 0)
                    ready.wait()
                    turn = 1
                    while not stop.is_set():
                        query(db, slot, turn)
                        turn += 1
            except threading.BrokenBarrierError:
                # The main thread reports the failed startup.
                return
            except Exception as exc:
                failures.append(exc)
                ready.abort()

        try:
            for slot in range(clients):
                thread = threading.Thread(target=run, args=(slot,), daemon=True)
                thread.start()
                threads.append(thread)
            try:
                ready.wait()
            except threading.BrokenBarrierError:
                self.fail(f"clients did not start: {failures}")
            code, said = self.migrate("--online")
        finally:
            stop.set()
            ready.abort()
            for thread in threads:
                thread.join(timeout=12)
            self.assertFalse(any(thread.is_alive() for thread in threads), "client still running after migration")
        self.assertEqual((code, failures), (0, []), said)

    def test_BL7_readers_and_writers_wait_and_none_fails(self):
        self.file("901_brief.sql", ADD + "SELECT pg_sleep(1);\n")
        waits, written = [], []

        def use(db, slot, turn):
            n = (10_000, 1_000_000)[slot] + turn
            started = time.monotonic()
            db.execute("SELECT count(*) FROM ops.brief_probe").fetchone()
            db.execute("INSERT INTO ops.brief_probe (id) VALUES (%s)", (n,))
            if turn:
                waits.append(time.monotonic() - started)
            written.append(n)
            time.sleep(0.01)

        self.migrate_under_load(2, use)
        self.assertGreater(max(waits), 0.8, "they waited for the lock")
        self.assertLess(max(waits), 6)
        kept = {i for (i,) in self.db.execute("SELECT id FROM ops.brief_probe WHERE id >= 10000").fetchall()}
        self.assertEqual(kept, set(written))

    def test_BL12_a_column_then_its_view_in_the_next_file_cancels_no_reader(self):
        """In one file, PostgreSQL cancels readers of the view (40P01: 89 of them in eight tries): the guardrail refuses it."""
        self.db.execute("CREATE VIEW ops.brief_view AS SELECT id FROM ops.brief_probe")
        self.file("901_brief.sql", ADD)
        self.file("902_view.sql", "-- vega:online\nSET LOCAL lock_timeout = '3s';\nCREATE OR REPLACE VIEW ops.brief_view AS SELECT id, women FROM ops.brief_probe;\n")
        reads = [0] * 4

        def read(db, slot, turn):
            result = db.execute("SELECT count(*) FROM ops.brief_view a JOIN ops.brief_view b USING (id)").fetchone()
            self.assertEqual(result, (100,))
            reads[slot] = turn + 1

        self.migrate_under_load(len(reads), read)
        self.assertGreater(sum(reads), 10)
        self.db.execute("SELECT women FROM ops.brief_view LIMIT 1")


if __name__ == "__main__":
    unittest.main()
