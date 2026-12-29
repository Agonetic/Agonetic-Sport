"""PannaData's schema, its login and the half-time pair a selection governs (backend/panna/FAILURE_MODES.md GH278-ah,
ai, al, S1-d, S1-p and S1-r). The loader that wrote these tables left the repository; the migrate task still applies
backend/panna/sql behind the switch, ROLLBACK.sql still undoes it, and vega.store still leaves a governed pair alone.

End to end on a disposable local PostgreSQL 18, migrated by the real migrate task with V2_PANNA_PASSWORD. The pair is
published by core.publish_score_pair (186) on a match the real Pitch writer wrote. Synthetic keys and values only.

  VEGA_V2_PANNA_TEST_DSN=postgresql://postgres@127.0.0.1:55483/vega_v2_panna_test \\
    PYTHONPATH=..:. python3 -m unittest -v test_panna_schema      # from backend/tests
"""

from datetime import datetime
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlparse, urlunparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from prerequisites import required  # noqa: E402

try:
    import psycopg
    from psycopg.types.json import Jsonb
    from template_base import fresh
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_PANNA_TEST_DSN")
PASSWORD = "panna-test-only-1"
ROLLBACK = (ROOT / "panna" / "ROLLBACK.sql").read_text()
LEAGUE, MATCH, HOME, AWAY = "l_s1ucl0", "m_s1psgr", "t_s1psg0", "t_s1rom0"
KEY = "opta0s1test0psg0roma00001"
S1_TABLES = ("core.match_score_observations", "core.match_score_selections", "core.observation_batches")
OURS = "('vega_panna', 'vega_v2_panna')"
# Roles belong to the whole server: another database of a shared local server may still grant to vega_panna, and
# ROLLBACK.sql then keeps both roles.
ELSEWHERE = """SELECT count(*) FROM pg_shdepend s JOIN pg_database d ON d.oid = s.dbid
               WHERE s.refclassid = 'pg_authid'::regclass AND d.datname <> current_database()
                 AND s.refobjid = (SELECT oid FROM pg_roles WHERE rolname = 'vega_panna')"""


def local(dsn):
    return dsn and urlparse(dsn).hostname in ("127.0.0.1", "localhost", "::1")


def goal(team, minute, period):
    return {"event_type": "Goal", "team_id": team, "minute": minute, "period": period, "is_own_goal": False}


@required(psycopg is not None and local(DSN),
          "psycopg and VEGA_V2_PANNA_TEST_DSN (a local disposable database) are required")
class PannaSchemaTest(unittest.TestCase):
    def setUp(self):
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.addCleanup(lambda: self.db.execute(ROLLBACK))  # no login left on the server for the other suites
        self.db.execute(ROLLBACK)
        self.migrate(PASSWORD)

    def migrate(self, password=None, backend=ROOT, expect=0):
        env = {k: v for k, v in os.environ.items() if not k.startswith("V2_")}
        env.update(V2_MIGRATION_DATABASE_URL=DSN, PYTHONPATH=str(backend), PYTHONDONTWRITEBYTECODE="1")
        if password:
            env["V2_PANNA_PASSWORD"] = password
        done = subprocess.run([sys.executable, "-m", "vega.migrate"], cwd=backend, env=env, capture_output=True,
                              text=True, timeout=900)
        self.assertEqual(done.returncode, expect, done.stdout + done.stderr)
        return done

    def one(self, sql, *params):
        return self.db.execute(sql, params or None).fetchone()[0]

    def connect(self, role=None):
        url = urlparse(DSN)
        if role is None:
            url = url._replace(netloc=f"vega_v2_panna:{PASSWORD}@{url.hostname}:{url.port or 5432}")
        connection = psycopg.connect(urlunparse(url), autocommit=True)
        self.addCleanup(connection.close)
        if role:
            connection.execute(f"SET ROLE {role}")
        return connection

    def refused(self, connection, *statements):
        for statement in statements:
            with self.subTest(statement=statement[:90]), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                connection.execute(statement)

    # --- a match of Pitch and its published half-time pair ------------------------------------------------------------
    def summary(self, kickoff="20:00", **cells):
        from vega.normalize import normalize_family

        batch = normalize_family("summary", {
            "id": MATCH, "home_team": {"id": HOME, "name": "Paris Saint-Germain"}, "away_team": {"id": AWAY, "name": "Roma"},
            "status": "finished", "date": "2026-11-25", "time_utc": f"2026-11-25T{kickoff}:00Z", "score_home": 2,
            "score_away": 2}, match_id=MATCH)
        batch.rows["core.matches"][0].update(cells)
        return batch

    def written_by_pitch(self, **cells):
        """The parent as the worker writes it: the league, the summary, then its goals (1-1 at half time, 2-2)."""
        from vega.normalize import normalize_family
        from vega.store import Store

        store = Store(self.connect("vega_collect"))
        store.save_references(normalize_family("league", {"id": LEAGUE, "name": "UEFA Champions League",
                                                          "country_code": "FRA", "season": "2026/2027"}))
        edition = self.one("SELECT id FROM core.competition_seasons ORDER BY id LIMIT 1")
        (match,) = store.save_matches(self.summary(**cells), edition)
        goals = [goal(AWAY, 5, "FirstHalf"), goal(HOME, 31, "FirstHalf"), goal(HOME, 62, "SecondHalf"),
                 goal(AWAY, 78, "SecondHalf")]
        store.save_family(match, "events", normalize_family("events", {"match_id": MATCH, "events": goals}, match_id=MATCH))
        return store, match, edition

    def publish(self, match):
        """The half-time pair 1-1 of one Opta key, through the function the panna entry point calls (186)."""
        parent = self.one("""SELECT jsonb_build_object('match_id', id, 'public_id', %s::text, 'season_id', season_id,
                               'competition_season_id', competition_season_id, 'home_team_id', home_team_id,
                               'away_team_id', away_team_id, 'match_date', match_date, 'status', status,
                               'parent_source', source) FROM core.matches WHERE id = %s""", MATCH, match)
        return self.one("""SELECT core.publish_score_pair('opta', %s, 'opta_fixtures', '{1}', '{1}', '{2}', '{2}', '2026-11-25',
                             'Paris Saint-Germain FC', 'AS Roma', 'pannadata', 'opta_fixtures.parquet', NULL, %s, NULL,
                             '2026-11-26T10:00:00Z', NULL, NULL, NULL, %s, %s, 'opta-half-time-s1', '2026-11-28')""",
                        KEY, hashlib.sha256(b"object").digest(), match, Jsonb(parent))

    def half_time(self, match):
        return self.db.execute("SELECT home_score_ht, away_score_ht FROM core.matches WHERE id = %s", (match,)).fetchone()

    def test_GH278_S1_d_the_pitch_writer_leaves_a_governed_pair_alone(self):
        # Without a selection, the writer writes the cells its row carries.
        store, match, edition = self.written_by_pitch(home_score_ht=0, away_score_ht=0)
        self.assertEqual(self.half_time(match), (0, 0))
        verdict = self.publish(match)
        self.assertEqual((verdict["status"], verdict["changed"]), ("published", True), verdict)
        self.assertEqual(self.half_time(match), (1, 1))
        revision = self.one("SELECT revision FROM core.matches WHERE id = %s", match)
        # With it, a row that carries other cells and a new kick-off changes the kick-off only.
        later = self.summary("20:45", home_score_ht=0, away_score_ht=3)
        store.save_matches(later, edition)
        self.assertEqual(self.half_time(match), (1, 1))
        self.assertEqual(self.one("SELECT kickoff_at FROM core.matches WHERE id = %s", match),
                         datetime.fromisoformat("2026-11-25T20:45:00+00:00"))
        self.assertEqual(self.one("SELECT revision FROM core.matches WHERE id = %s", match), revision + 1)
        # The same row again: the governed cells are not compared either.
        store.save_matches(later, edition)
        self.assertEqual(self.one("SELECT revision FROM core.matches WHERE id = %s", match), revision + 1)

    def test_GH278_ai_S1_p_the_roles_hold_only_what_the_dictionary_grants(self):
        login, collect = self.connect(), self.connect("vega_collect")
        self.refused(
            login, "DELETE FROM panna_data.opta_fixtures", "TRUNCATE panna_data.opta_events", "DROP TABLE panna_data.opta_events",
            "ALTER TABLE panna.segments ADD COLUMN x int", "CREATE TABLE panna_data.x (a int)", "DELETE FROM panna.segments",
            "UPDATE panna_data.opta_fixtures SET season = 'x'", "SELECT 1 FROM core.matches", "UPDATE core.matches SET revision = 1",
            "SELECT 1 FROM agg.player_season_stats", "SELECT 1 FROM ops.fetch_jobs", "SELECT 1 FROM api.publication",
            "SELECT 1 FROM core.provider_ids", *(f"SELECT 1 FROM {table}" for table in S1_TABLES),
            "INSERT INTO panna.canonical_applications (segment_id) VALUES (1)", "DELETE FROM panna.canonical_applications",
            "UPDATE panna.identity_reviews SET is_current = false",
            "SELECT core.publish_score_pair(" + ", ".join(["NULL"] * 23) + ")",
            "SELECT core.revert_score_selection(NULL, NULL, NULL, NULL, NULL)")
        for table in ("panna.canonical_applications", "panna.identity_reviews"):
            self.assertEqual(login.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0, table)
        self.assertEqual(self.one("SELECT rolconnlimit FROM pg_roles WHERE rolname = 'vega_v2_panna'"), 4)
        self.assertTrue(self.one("SELECT has_schema_privilege('vega_v2_panna', 'core', 'USAGE')"))
        # What the login and the collector execute beyond what every role does (PUBLIC, seen through a role granted
        # nothing): core's two writing functions are reached only through the panna ones, never called directly.
        self.db.execute("DROP ROLE IF EXISTS panna_public_probe")
        self.db.execute("CREATE ROLE panna_public_probe NOLOGIN")
        self.addCleanup(self.db.execute, "DROP ROLE IF EXISTS panna_public_probe")
        functions = self.db.execute(
            """SELECT n.nspname || '.' || p.proname, p.prosecdef, p.proconfig, has_function_privilege('vega_v2_panna', p.oid, 'EXECUTE'),
                      has_function_privilege('vega_collect', p.oid, 'EXECUTE'), has_function_privilege('panna_public_probe', p.oid, 'EXECUTE')
               FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname IN ('core', 'panna')""").fetchall()
        self.assertEqual({name for name, _, _, panna, _, public in functions if panna and not public},
                         {"core.score_pair_verdict", "panna.apply_score_segment", "panna.revert_score_application",
                          "panna.segments_as_of"})
        entries = {"core.score_pair_verdict", "core.publish_score_pair", "core.revert_score_selection",
                   "panna.apply_score_segment", "panna.revert_score_application"}
        self.assertEqual({(name, secure, "search_path=pg_catalog, pg_temp" in config, collector, public)
                          for name, secure, config, _, collector, public in functions if name in entries},
                         {(name, True, True, False, False) for name in entries})
        # The collector reads the S1 tables and writes none.
        for table in S1_TABLES:
            self.assertTrue(self.one("SELECT has_table_privilege('vega_collect', %s, 'SELECT')", table), table)
            for right in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                self.assertFalse(self.one("SELECT has_table_privilege('vega_collect', %s, %s)", table, right), (table, right))
        for sequence in ("core.match_score_observations_id_seq", "core.observation_batches_id_seq"):
            self.assertFalse(self.one("SELECT has_sequence_privilege('vega_collect', %s, 'USAGE')", sequence), sequence)
        self.refused(collect, "INSERT INTO core.match_score_selections VALUES (1, 'half_time', 1, now(), 'x')")

    def test_GH278_ah_al_S1_r_the_rollback_then_the_migrate_task_with_and_without_the_password(self):
        _, match, _ = self.written_by_pitch()
        self.assertEqual(self.publish(match)["status"], "published")
        football = "SELECT count(*) FROM pg_tables WHERE schemaname IN ('core', 'agg', 'ops', 'api')"
        tables = self.one(football)
        # On a database of this server without the schema core, while the roles exist: no error, and they stay.
        bare = "vega_v2_panna_test_bare"
        self.db.execute(f'DROP DATABASE IF EXISTS "{bare}" WITH (FORCE)')
        self.db.execute(f'CREATE DATABASE "{bare}"')
        self.addCleanup(self.db.execute, f'DROP DATABASE IF EXISTS "{bare}" WITH (FORCE)')
        with psycopg.connect(urlunparse(urlparse(DSN)._replace(path="/" + bare)), autocommit=True) as other:
            other.execute(ROLLBACK)
        self.assertEqual(self.one(f"SELECT count(*) FROM pg_roles WHERE rolname IN {OURS}"), 2)
        # The documented rollback: the panna schemas and the roles' rights on core go, the business data stays. The
        # roles go too, unless another database of this server still uses them.
        shared = self.one(ELSEWHERE)
        self.db.execute(ROLLBACK)
        self.assertEqual(self.one("SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'panna%'"), 0)
        self.assertEqual(self.one(f"SELECT count(*) FROM pg_roles WHERE rolname IN {OURS}"), 2 if shared else 0)
        self.assertEqual(self.one(f"""SELECT count(*) FROM pg_shdepend s JOIN pg_database d ON d.oid = s.dbid
                                      WHERE d.datname = current_database() AND s.refclassid = 'pg_authid'::regclass
                                        AND s.refobjid IN (SELECT oid FROM pg_roles WHERE rolname IN {OURS})"""), 0)
        self.assertEqual(self.one(football), tables)
        self.assertEqual(self.half_time(match), (1, 1))
        self.assertEqual(self.one("SELECT count(*) FROM core.match_score_selections"), 1)
        self.assertEqual(self.one("SELECT entity_id FROM core.provider_ids WHERE provider = 'opta' AND provider_key = %s", KEY), match)
        # Without V2_PANNA_PASSWORD, nothing of panna.
        self.assertNotIn("panna", self.migrate().stdout)
        self.assertEqual(self.one("SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'panna%'"), 0)
        # With it: applied once, recorded, the login set; a second run applies nothing.
        files = sorted((ROOT / "panna" / "sql").glob("*.sql"))
        self.assertRegex(self.migrate(PASSWORD).stdout, rf"panna applied={len(files)} total={len(files)} .*logins=vega_v2_panna")
        self.assertEqual(self.db.execute("SELECT name, sha256 FROM panna_admin.applied ORDER BY name").fetchall(),
                         [(f.name, hashlib.sha256(f.read_bytes()).hexdigest()) for f in files])
        self.assertRegex(self.migrate(PASSWORD).stdout, rf"panna applied=0 total={len(files)} ")
        self.assertEqual(self.connect().execute("SELECT current_user").fetchone()[0], "vega_v2_panna")
        # A recorded file whose bytes changed stops the run.
        with tempfile.TemporaryDirectory() as tmp:
            backend = Path(tmp) / "backend"
            shutil.copytree(ROOT / "vega", backend / "vega", ignore=shutil.ignore_patterns("__pycache__"))
            for folder in ("sql", "account/sql", "panna/sql"):
                shutil.copytree(ROOT / folder, backend / folder)
            first = backend / "panna" / "sql" / files[0].name
            first.write_text(first.read_text() + "\n-- edited\n")
            self.assertIn("PANNA_SQL_CHANGED", self.migrate(PASSWORD, backend=backend, expect=1).stderr)


if __name__ == "__main__":
    unittest.main()
