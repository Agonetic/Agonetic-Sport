"""The rows every player list reads, kept in the base's memory (vega/list_rows.py): what one pass leaves there, and what it must
never do. Failure modes: docs/audits/2026-12-30/FAILURE_MODES_LIST_ROWS.md, LR1 to LR7."""
import io
import os
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from template_base import fresh, is_disposable_local_dsn
from vega import list_rows, worker

DSN = os.getenv("VEGA_V2_AGG_TEST_DSN")
LISTS = "agg.player_list_editions", "agg.player_list_teams", "agg.player_list_positions", "agg.player_level"
NAMES = "core.players", "core.assets", "core.provider_ids"
# The indexes that answer a list without its rows (215, 218), and the levels' (a list sorted by score).
COVERS = (
    "agg.player_list_editions_rollup_cover", "agg.player_list_teams_season_player_cover", "agg.player_list_positions_season_player_cover",
    "agg.player_list_positions_season_edition_cover", "agg.player_level_season_score",
)
PLAYERS = 4000


@unittest.skipUnless(DSN, "requires a disposable PostgreSQL 18 database")
class ListRowsOnABase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError("local disposable database required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)
        cls.x = cls.db.execute
        cls.x("CREATE EXTENSION IF NOT EXISTS pg_buffercache")
        # Three seasons, one after the other in each table. Edition 1 is the Premier League's, edition 2 one that nobody lists by default:
        # the first 500 players are in the first, all are in the second. No other parent row: the keys are not what is tested.
        cls.x("SET session_replication_role = replica")
        cls.fill("core.assets", "generate_series(1, %s) i" % PLAYERS, id="i", kind="'photo'", source_url="'https://photos.test/' || i || repeat('x', 150)")
        cls.fill("core.players", "generate_series(1, %s) i" % PLAYERS, id="i", name="'Player ' || i || repeat('x', 100)", photo_asset_id="i")
        for provider in ("pitchapi", "transfermarkt"):
            cls.fill("core.provider_ids", "generate_series(1, %s) i" % PLAYERS, entity_type="'player'", provider=f"'{provider}'", provider_key="'p_' || i || repeat('x', 100)", entity_id="i")
        cls.fill("core.provider_ids", "generate_series(1, 2) i", entity_type="'competition'", provider="'pitchapi'", provider_key="CASE i WHEN 1 THEN 'l_4WFCIZ' ELSE 'l_none' END", entity_id="i")
        for season in (2024, 2025, 2026):
            cls.fill("core.competition_seasons", "generate_series(1, 2) i", id=f"{season} * 10 + i", competition_id="i", season_id=season)
            rows = f"generate_series(1, 2) e CROSS JOIN generate_series(1, {PLAYERS}) i WHERE e = 2 OR i <= 500"
            of = {"competition_season_id": f"{season} * 10 + e", "player_id": "i", "season_id": season}
            cls.fill("agg.player_list_editions", rows, **of)
            cls.fill("agg.player_list_teams", rows, **of)
            cls.fill("agg.player_list_positions", rows, **of)
            cls.fill("agg.player_level", f"generate_series(1, {PLAYERS}) i", season_id=season, player_id="i")
        cls.x("RESET session_replication_role")
        for table in (*LISTS, *NAMES, "core.competition_seasons"):
            cls.x(f"VACUUM (ANALYZE) {table}")

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("DROP SCHEMA IF EXISTS api, ops, agg, core CASCADE")

    @classmethod
    def fill(cls, table, rows, **values):
        """Rows with these columns, and something in every other one that must hold something."""
        types = {"text": "'x'", "boolean": "true", "date": "'2026-12-30'", "timestamp with time zone": "now()"}
        for name, kind in cls.x("""SELECT attname, format_type(atttypid, NULL) FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0
                                   AND NOT attisdropped AND attnotnull AND NOT atthasdef AND attidentity = '' AND attgenerated = ''""", (table,)):
            values.setdefault(name, types.get(kind, "1"))
        cls.x(f"INSERT INTO {table}({', '.join(values)}) OVERRIDING SYSTEM VALUE SELECT {', '.join(map(str, values.values()))} FROM {rows}")

    def forget(self):
        self.x("CHECKPOINT")
        self.x("SELECT pg_buffercache_evict_all()")

    def missing(self, table, where):
        """The pages of these rows that the base would read from the disk."""
        return self.x(f"""SELECT count(*) FROM (SELECT DISTINCT split_part(trim('(' FROM ctid::text), ',', 1)::bigint page FROM {table} WHERE {where}) r
                          WHERE page NOT IN (SELECT relblocknumber FROM held WHERE file = pg_relation_filenode('{table}') AND relforknumber = 0)""").fetchone()[0]

    def passed(self):
        """What the memory holds after everything was forgotten and one pass."""
        self.forget()
        list_rows.read(self.db)
        self.x("DROP TABLE IF EXISTS held")
        self.x("CREATE TEMP TABLE held AS SELECT relfilenode::bigint file, relforknumber, relblocknumber FROM pg_buffercache WHERE relfilenode IS NOT NULL")

    def test_LR1_a_pass_leaves_the_two_latest_seasons_in_memory_and_no_older_one(self):
        self.passed()
        for table in LISTS:
            with self.subTest(table=table):
                self.assertEqual(self.missing(table, "season_id >= 2025"), 0)
                # Its first page aside, which it may share with the next season.
                self.assertGreater(self.missing(table, "season_id = 2024"), 5)

    def test_LR1_and_the_indexes_that_answer_without_the_rows(self):
        self.passed()
        for index in COVERS:
            with self.subTest(index=index):
                held, pages = self.x(f"SELECT (SELECT count(*) FROM held WHERE file = pg_relation_filenode('{index}') AND relforknumber = 0), pg_relation_size('{index}') / 8192").fetchone()
                # Two seasons of three, in the order of the seasons.
                self.assertGreater(held, pages * 0.6)

    def test_LR2_the_players_of_the_listed_competitions_are_named_and_not_everyone(self):
        self.passed()
        for table, one in (("core.players", "id"), ("core.assets", "id"), ("core.provider_ids", "entity_type = 'player' AND entity_id")):
            with self.subTest(table=table):
                self.assertEqual(self.missing(table, f"{one} <= 500"), 0)
                self.assertGreater(self.missing(table, f"{one} > 600"), 20)

    def test_LR3_it_only_reads_and_the_calculators_role_may(self):
        self.x("SET default_transaction_read_only = on")
        self.x("SET ROLE vega_calc")
        try:
            list_rows.read(self.db)
        finally:
            self.x("RESET ROLE")
            self.x("RESET default_transaction_read_only")

    def test_LR3_its_settings_do_not_outlive_it(self):
        names = "statement_timeout", "enable_seqscan", "enable_mergejoin", "enable_hashjoin"
        before = [self.x(f"SHOW {name}").fetchone() for name in names]
        list_rows.read(self.db)
        self.assertEqual([self.x(f"SHOW {name}").fetchone() for name in names], before)

    def test_LR4_the_seasons_are_those_that_have_a_list(self):
        self.assertEqual(list_rows.seasons(self.db), [2026, 2025])
        with self.db.transaction(force_rollback=True):
            self.x("SET LOCAL session_replication_role = replica")
            self.fill("agg.player_list_editions", "generate_series(1, 1) i", competition_season_id="20271", player_id="i", season_id=2027)
            self.assertEqual(list_rows.seasons(self.db), [2027, 2026])
            self.x("DELETE FROM agg.player_list_editions WHERE season_id < 2027")
            self.assertEqual(list_rows.seasons(self.db), [2027])
            self.x("DELETE FROM agg.player_list_editions")
            self.assertEqual(list_rows.seasons(self.db), [])
            list_rows.read(self.db)  # a new base: nothing to read, no error


class InTheLoop(unittest.TestCase):
    def test_LR5_the_calculator_reads_them_at_its_start_then_every_five_minutes(self):
        now, at = [0.0], []
        fake = type("W", (), {"calc_conn": MagicMock(closed=False), "calculate": lambda self, **kw: 0, "list_rows": lambda self: at.append(now[0])})()
        worker.calc_loop(fake, stop=lambda: now[0] > 700, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
        self.assertEqual(at, [0, 300, 600])

    def held(self):
        held = worker.Worker.__new__(worker.Worker)
        held._calc_conn = object()
        return held

    def test_LR6_a_pass_that_fails_is_one_line_and_stops_nothing(self):
        out = io.StringIO()
        with patch("vega.list_rows.seasons", side_effect=ValueError("secret")), redirect_stdout(out):
            self.held().list_rows()
        self.assertRegex(out.getvalue(), r"^list rows error=WORKER_VALUEERROR@\S+\n$")
        self.assertNotIn("secret", out.getvalue())

    def test_LR6_only_a_pass_that_waited_for_the_disk_is_said(self):
        for seconds, said in ((0.2, ""), (3.5, "list rows read from the disk ms=3500\n")):
            clock, out = iter((10.0, 10.0 + seconds)), io.StringIO()
            with patch("vega.list_rows.seasons", return_value=[]), redirect_stdout(out):
                list_rows.read(None, clock=lambda: next(clock))
            self.assertEqual(out.getvalue(), said)

    def test_LR7_every_table_of_the_lists_is_read(self):
        # A table added to the lists and forgotten here would bring the wait back without a sign.
        route = (ROOT / "api/src/routes/players.mjs").read_text()
        listed = set(re.findall(r"api\.(player_list_\w+)", route))
        self.assertEqual(listed, {"player_list_editions", "player_list_teams", "player_list_positions"})
        for table in listed:
            self.assertIn(f"count(ctid) FROM agg.{table} ", " ".join(list_rows.SEASON))


if __name__ == "__main__":
    unittest.main()
