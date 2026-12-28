"""A season calendar can repeat each matchday many times and replay every result."""

from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import patch

from template_base import fresh
from test_worker import LIGUE1, match
from vega.normalize import normalize_family
from vega.store import Store, StoreError, connect_local

DSN = os.environ.get("VEGA_V2_WORKER_TEST_DSN")


@unittest.skipUnless(DSN, "requires a disposable worker database")
class CalendarReplayTest(unittest.TestCase):
    def setUp(self):
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.db.execute("SET ROLE vega_collect")
        self.store = Store(self.db)
        self.year = datetime.now(timezone.utc).year + 1
        self.edition = self.new_edition(self.year)

    def new_edition(self, year):
        league = dict(LIGUE1, season=f"{year}/{year + 1}")
        self.store.save_references(normalize_family("league", league))
        return self.db.execute("SELECT id FROM core.competition_seasons WHERE is_current").fetchone()[0]

    def fixture(self, n, name, *, final=True, year=None):
        year = year or self.year
        kickoff = datetime(year, 9, 1, 16, tzinfo=timezone.utc) + timedelta(days=n)
        home = {"id": f"t_{2*n:06d}", "name": f"Home {n}"}
        away = {"id": f"t_{2*n+1:06d}", "name": f"Away {n}"}
        row = match(f"m_{n:06d}", kickoff, "finished" if final else "not_started",
                    (2, 1) if final else None, f"{year}/{year + 1}", home, away)
        return dict(row, round=name)

    def save(self, *rows, edition=None):
        batch = normalize_family("league_matches", {"league": LIGUE1, "matches": list(rows)})
        return self.store.save_matches(batch, edition or self.edition, family="league_matches")

    def test_replay_locks_each_round_once_and_preserves_every_row_version(self):
        rows = [self.fixture(3, "Group A"), self.fixture(1, "Group a"),
                self.fixture(2, "  Group A ", final=False), self.fixture(4, "Group a")]
        ids = self.save(*rows)
        x = self.db.execute
        x("UPDATE core.rounds SET stage='playoff' WHERE name='Group A'")

        def versions(table):
            return x(f"SELECT xmin::text,ctid,to_jsonb(t) FROM core.{table} t ORDER BY id").fetchall()

        before = versions("matches"), versions("rounds")
        with self.db.transaction():
            with patch.object(self.db, "execute", wraps=x) as executed:
                self.assertEqual(self.save(*reversed(rows)), ids[::-1])
            with connect_local(DSN) as other:
                for table in ("matches", "rounds"):
                    self.assertEqual(other.execute(f"SELECT id FROM core.{table} FOR UPDATE SKIP LOCKED").fetchall(), [])
        for table, expected in zip(("matches", "rounds"), before):
            with self.subTest(table=table):
                self.assertEqual(versions(table), expected)
        self.assertEqual(sum("core.rounds" in str(call.args[0]) for call in executed.call_args_list), 2)
        self.assertEqual(x("SELECT name,stage::text FROM core.rounds ORDER BY id").fetchall(),
                         [("Group A", "playoff"), ("Group a", "group")])

    def test_a_competing_round_insert_keeps_its_id_and_stage(self):
        # The round can appear after the first lookup. The existing upsert settles that race.
        with connect_local(DSN) as other:
            inserted = []

            def create_first(edition, name):
                self.assertEqual(inserted, [])
                inserted.append(other.execute(
                    "INSERT INTO core.rounds(competition_season_id,name,stage) VALUES(%s,%s,'playoff') RETURNING id",
                    (edition, name),
                ).fetchone()[0])
                return Store.round(self.store, edition, name)

            with patch.object(self.store, "round", side_effect=create_first):
                self.save(self.fixture(1, "Group A"), self.fixture(2, "Group A"))
        self.assertEqual(self.db.execute("""SELECT r.id,r.stage::text,count(*) FROM core.matches m
                                           JOIN core.rounds r ON m.round_id=r.id GROUP BY r.id""").fetchall(),
                         [(inserted[0], "playoff", 2)])

    def test_a_result_can_change_without_resetting_its_first_whistle(self):
        first, next_up = self.fixture(1, "Final"), self.fixture(2, "Final", final=False)
        old, new = self.save(first, next_up)
        x = self.db.execute

        def stamps():
            return dict(x("SELECT id,first_finished_at FROM core.matches"))

        start = stamps()
        self.assertIsNotNone(start[old])
        self.assertIsNone(start[new])
        corrected = dict(first, score_home=3)
        finished = self.fixture(2, "Final")
        self.assertEqual(self.save(finished, corrected), [new, old])
        self.assertEqual(x("SELECT home_score FROM core.matches WHERE id=%s", (old,)).fetchone(), (3,))
        self.assertEqual(stamps()[old], start[old])
        self.assertIsNotNone(stamps()[new])
        x("UPDATE core.matches SET first_finished_at=NULL WHERE id=%s", (new,))
        before = x("SELECT xmin::text FROM core.matches WHERE id=%s", (old,)).fetchone()
        self.save(corrected, finished)
        self.assertIsNotNone(stamps()[new])
        self.assertEqual(x("SELECT xmin::text FROM core.matches WHERE id=%s", (old,)).fetchone(), before)

        # A direct Store caller can supply a timestamp column, even though calendars omit it.
        batch = normalize_family("league_matches", {"matches": [corrected]})
        batch.rows["core.matches"][0]["first_finished_at"] = None
        with self.db.transaction():
            self.store.save_matches(batch, self.edition, family="league_matches")
            self.assertEqual(stamps()[old], x("SELECT now()").fetchone()[0])

    def test_round_ids_do_not_escape_a_failed_savepoint_or_an_edition(self):
        first = self.fixture(1, " Quarter-finals ")
        other = self.fixture(2, "Quarter-finals", year=self.year + 1)
        x = self.db.execute
        with self.db.transaction():
            with self.assertRaisesRegex(StoreError, "MATCH_SEASON_CHANGED"):
                self.save(first, other)
            self.assertEqual(x("SELECT count(*) FROM core.rounds").fetchone(), (0,))
            self.save(first, self.fixture(3, ""), self.fixture(4, ["bad"]), self.fixture(5, None))
            self.save(other, edition=self.new_edition(self.year + 1))
        self.assertEqual(x("""SELECT r.name,r.stage::text,r.competition_season_id=m.competition_season_id
                              FROM core.matches m JOIN core.rounds r ON m.round_id=r.id""").fetchall(),
                         [("Quarter-finals", "knockout", True)] * 2)
        self.assertEqual(x("SELECT count(*) FROM core.matches WHERE round_id IS NULL").fetchone(), (3,))
