"""A night whose files say nothing new writes nothing and publishes nothing, on PostgreSQL 18.

PannaData rebuilds its consolidated files every day: all their matches come again, almost all as they were. What a loader
rewrites or publishes for nothing is paid three times: WAL, the calculations queued again, the caches emptied.
Failure modes: docs/FAILURE_MODES_NIGHTLY_COLLECTION.md.

  VEGA_V2_PANNADATA_E2E_DSN=postgresql://postgres:postgres@127.0.0.1:55517/vega_v2_pannadata_e2e \\
    PYTHONPATH=backend:backend/tests python3 -m unittest -v test_panna_unchanged_files_e2e
"""

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_panna_halves_e2e import A, CARD, DSN, GOAL, H, MISS, SAVED, OptaFilesCase, pa, pq, psycopg, raw_file  # noqa: E402

TABLES = ("match_events", "shots", "match_actions", "player_match_stats", "opta_player_match_extra", "player_match_advanced",
          "team_match_stats", "match_coverage", "matches", "lineups", "lineup_players", "opta_lineup_details", "opta_player_xmetrics")
TWO = ("m1", "m2")
EVENTS = [(m, *e) for m in TWO for e in (
    ("goal", 20, 0, H, "h1", None), ("yellow_card", 30, 0, A, "a1", None), ("goal", 70, 0, A, "a2", None))]
SHOTS = [(m, *s) for m in TWO for s in ((1, 20, 0, H, "h1", GOAL), (2, 50, 0, H, "h2", MISS), (3, 70, 0, A, "a2", GOAL))]
FIGURES = [(m, *f) for m in TWO for f in ((H, "h1", 1, 0), (H, "h2", 0, 0), (A, "a1", 0, 0), (A, "a2", 1, 0))]
RAW = [(m, *r) for m in TWO for r in (
    (1, GOAL, 1, 20, 0, H, "h1"), (9, CARD, 1, 30, 0, A, "a1"), (2, MISS, 2, 50, 0, H, "h2"), (3, GOAL, 2, 70, 0, A, "a2"))]
LINEUPS = [(m, *r) for m in TWO for r in ((H, "h1", True, 1, 90), (H, "h2", True, 2, 90), (A, "a1", True, 1, 90), (A, "a2", True, 2, 90))]
# 0.1 and 0.123456789 have no exact form in a `real` column.
XMETRICS = [(m, *r) for m in TWO for r in ((H, "h1", 0.123456789, 0.1), (H, "h2", 0.0, None), (A, "a1", None, 0.3), (A, "a2", 0.7, 0.2))]
FILES = {"events": EVENTS, "shots": SHOTS, "figures": FIGURES, "raw": RAW, "lineups": LINEUPS, "xmetrics": XMETRICS}


def changed(rows, at, new):
    """`rows` with the one that starts like `at` replaced (or taken away, for None)."""
    assert sum(r[:len(at)] == at for r in rows) == 1, at
    return [r if r[:len(at)] != at else new for r in rows if r[:len(at)] != at or new is not None]


@unittest.skipUnless(DSN and psycopg and pq, "VEGA_V2_PANNADATA_E2E_DSN not set")
class UnchangedFilesTest(OptaFilesCase):
    def setUp(self):
        super().setUp()
        self.m1, self.m2 = self.match("m1"), self.match("m2")

    def rows(self, *mids, but=()):
        """The physical version of every row of the matches."""
        out = {t: sorted(self.db.execute(
            f"SELECT xmin::text, ctid::text FROM core.{t} WHERE {'id' if t == 'matches' else 'match_id'} = ANY(%s)", (list(mids),)).fetchall())
            for t in TABLES if t not in but}
        out["provenance"] = sorted(self.db.execute("SELECT xmin::text, match_id, family::text FROM ops.family_provenance WHERE match_id = ANY(%s)",
                                                   (list(mids),)).fetchall())
        return out

    def facts(self, *mids):
        """What the base says of the matches, whenever it was written."""
        return {t: sorted(str(r[0]) for r in self.db.execute(
            f"SELECT to_jsonb(t) - 'updated_at' - 'revision' - 'created_at' FROM core.{t} t WHERE {'id' if t == 'matches' else 'match_id'} = ANY(%s)",
            (list(mids),))) for t in TABLES}

    def published(self):
        return Counter({(k, i): v for k, i, v in self.db.execute("SELECT resource_kind::text, resource_id, version FROM ops.resource_versions")})

    def queued(self):
        return {r[0] for r in self.db.execute("SELECT team_id FROM ops.dirty_scopes WHERE scope_kind = 'team_season'")}

    def night(self, but=(), **files):
        return self.sync(**{k: v for k, v in {**FILES, **files}.items() if k not in but})

    def settled(self, **files):
        """Two nights: the halves of the raw file are in the base from the second on. Then nothing waits."""
        self.night(**files)
        self.night(**files)
        self.db.execute("DELETE FROM ops.dirty_scopes")

    def assert_published(self, before, *mids):
        moved = self.published() - before
        self.assertEqual({i for k, i in moved if k == "match"}, set(mids))
        for what in (("home", 1), ("competition_season", self.ed)):
            (self.assertIn if mids else self.assertNotIn)(what, moved)
        self.assertEqual(self.queued(), set(self.team.values()) if mids else set())
        return moved

    def test_a_played_keeper_gets_the_first_measured_zero_even_on_an_unchanged_metrics_file(self):
        from vega.panna import ingest
        path = self.dir / "opta_xmetrics_bymatch.parquet"
        pq.write_table(pa.table({"match_id": ["m1", "m1"], "team_id": [H, H], "player_id": ["h1", "h2"],
                                 "gsaa": [0.0, 0.0], "xgot_faced": [0.0, 0.0]}), path)
        ingest.load_xmetrics(self.db, path)
        self.db.execute("""INSERT INTO core.player_match_stats
                           (season_id, match_id, team_id, player_id, position_id, minutes_played, updated_at)
                           VALUES (2026,%s,%s,%s,11,90,now()-interval '5 minutes'),
                                  (2026,%s,%s,%s,75,90,now()-interval '5 minutes')""",
                        (self.m1, self.team[H], self.player["h1"], self.m1, self.team[H], self.player["h2"]))

        def stats():
            return self.db.execute("""SELECT goals_prevented, xgot_faced, updated_at FROM core.player_match_stats
                                      WHERE season_id=2026 AND match_id=%s ORDER BY player_id""", (self.m1,)).fetchall()

        for expected in ((self.m1,), ()):
            self.db.execute("DELETE FROM ops.dirty_scopes")
            before, previous = self.published(), stats()
            ingest.load_xmetrics(self.db, path)
            current = stats()
            self.assertEqual([row[:2] for row in current], [(0, 0), (None, None)])
            self.assertGreater(current[0][2], previous[0][2])
            moved = self.assert_published(before, *expected)
            self.assertEqual(moved["player", self.player["h1"]], len(expected))

    def test_metrics_and_shot_sync_count_actual_primary_row_changes(self):
        from vega.panna.sync import run_sync

        for name, table in (("opta_shots.parquet", "opta_shot_aggregates"),
                            ("opta_xmetrics_bymatch.parquet", "opta_player_xmetrics")):
            path = self.dir / name
            old = {}
            for value, expected in ((0, 8), (0, 0), (1, 1), (1, 0)):
                with self.subTest(asset=name, expected=expected):
                    rows = [dict(match_id=m, team_id=team, player_id=pid, goals=value if idx == 0 else 0)
                            for idx, (m, team, pid, *_) in enumerate(XMETRICS)]
                    pq.write_table(pa.Table.from_pylist(rows), path)
                    asset = dict(release_tag="opta-latest", name=name, path=str(path), size=path.stat().st_size)
                    done = run_sync(self.db, assets=[asset], scratch_dir=self.dir / "scratch", force=True)
                    self.assertEqual(done["status"], "ok", done)
                    latest = {(mid, pid): xmin for mid, pid, xmin in self.db.execute(
                        f"SELECT match_id, player_id, xmin FROM core.{table} WHERE season_id=2026")}
                    self.assertEqual(sum(old.get(k) != v for k, v in latest.items()), expected)
                    old = latest
                    stored = self.db.execute("""SELECT rows_processed, rows_written FROM ops.panna_sync_state
                                                WHERE release_tag='opta-latest' AND asset_name=%s""", (name,)).fetchone()
                    self.assertEqual((stored, done["rows_written"]), ((8, expected), expected))

    def test_metrics_keep_mixed_provider_roles_without_reading_unrelated_seasons(self):
        from vega.panna import ingest
        self.key("match", "m_mixed_2026", self.m1, provider="pitchapi")
        self.db.execute("UPDATE core.matches SET source='pitchapi' WHERE id=%s", (self.m1,))
        self.db.execute("""INSERT INTO core.opta_lineup_details(season_id, match_id, player_id, sub_position)
                           VALUES (2026, %s, %s, 'Goalkeeper')""", (self.m1, self.player["h1"]))
        self.db.execute("""INSERT INTO core.player_match_stats
                           (season_id, match_id, team_id, player_id, position_id, minutes_played, goals_prevented)
                           VALUES (2026,%s,%s,%s,75,12,0.75), (2026,%s,%s,%s,75,78,NULL)""",
                        (self.m1, self.team[H], self.player["h1"], self.m1, self.team[H], self.player["h2"]))
        path = self.dir / "opta_xmetrics_bymatch.parquet"
        pq.write_table(pa.table({"match_id": ["m1", "m1"], "team_id": [H, H], "player_id": ["h1", "h2"],
                                 "gsaa": [0.0, 0.0], "xgot_faced": [0.0, 0.0]}), path)
        with self.db.transaction():
            ingest.load_xmetrics(self.db, path)
            delta = self.db.execute(
                """WITH expected(player_id, prevented, faced) AS (VALUES (%s::int,0.75::real,0::real), (%s,NULL,NULL)),
                         actual AS (SELECT player_id, goals_prevented, xgot_faced FROM core.player_match_stats
                                    WHERE season_id=2026 AND match_id=%s)
                   (TABLE expected EXCEPT ALL TABLE actual) UNION ALL (TABLE actual EXCEPT ALL TABLE expected)""",
                (self.player["h1"], self.player["h2"], self.m1)).fetchall()
            self.assertEqual(delta, [])
            plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + ingest._PLAYER_XMETRICS,
                                   {"sid": 2026}).fetchone()[0][0]["Plan"]
            stack, checked = [plan], set()
            while stack:
                node = stack.pop()
                self.assertEqual(node["Temp Written Blocks"], 0)
                table = node.get("Relation Name", "")
                if node["Actual Loops"] and table.startswith(("lineup_players_", "player_match_stats_", "opta_lineup_details_")):
                    self.assertTrue(table.endswith("s2026"), table)
                    self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 4)
                    checked.add(table)
                stack.extend(node.get("Plans", []))
            self.assertIn("player_match_stats_s2026", checked)
            self.assertIn("opta_lineup_details_s2026", checked)

    def test_the_same_files_again_write_and_publish_nothing(self):
        """N1, N8, N10. The expected goals still date their rows of player_match_stats again (their own UPDATE)."""
        for but in (("xmetrics",), ()):
            with self.subTest(without=but):
                self.settled(**{k: None for k in but})
                still = ("player_match_stats",) if not but else ()
                rows, published, facts = self.rows(self.m1, self.m2, but=still), self.published(), self.facts(self.m1, self.m2)
                self.night(but)
                self.assertEqual(self.rows(self.m1, self.m2, but=still), rows)
                self.assertEqual(self.facts(self.m1, self.m2), facts)
                self.assertEqual(self.published(), published)
                self.assertEqual(self.queued(), set())

    def test_late_files_clear_missing_families_even_after_the_last_retry(self):
        for match, family, due in ((self.m1, "events", False), (self.m1, "shots", True),
                                   (self.m1, "network", False), (self.m2, "shots", True)):
            self.db.execute("""INSERT INTO ops.missing_match_data(match_id, family, reason, requests, next_request_at)
                               VALUES (%s, %s, 'unavailable', 3, CASE WHEN %s THEN now()+interval '1 hour' END)""",
                            (match, family, due))
        for _ in range(2):
            self.sync(shots=[s for s in SHOTS if s[0] == "m1"], events=[e for e in EVENTS if e[0] == "m1"])
            self.assertEqual(self.db.execute("""SELECT match_id, family::text FROM ops.missing_match_data ORDER BY 1, 2""").fetchall(),
                             [(self.m1, "network"), (self.m2, "shots")])

    def test_the_same_fixtures_again_write_and_publish_nothing(self):
        """N1: the fixtures too, and only the one that moved."""
        day = self.db.execute("SELECT match_date::text FROM core.matches WHERE id = %s", (self.m1,)).fetchone()[0]
        fixtures = [(m, day, H, A, (1, 1), (1, 0), "Ligue_1") for m in TWO]
        self.settled(fixtures=fixtures)
        rows, published = self.rows(self.m1, self.m2, but=("player_match_stats",)), self.published()
        self.night(fixtures=fixtures)
        self.assertEqual(self.rows(self.m1, self.m2, but=("player_match_stats",)), rows)
        self.assertEqual(self.published(), published)
        self.night(fixtures=[(*fixtures[0][:5], (0, 1), "Ligue_1"), fixtures[1]])
        self.assert_published(published, self.m1)

    def test_a_venue_a_referee_or_an_attendance_does_not_calculate_an_old_season_again(self):
        """OM1 to OM4: told to the pages and read again whole, but not dated: the worker leaves the season's models alone."""
        from vega.worker import due_seasons

        old = str(date.today() - timedelta(days=400))
        self.db.execute("UPDATE core.matches SET match_date = %s", (old,))
        ground = {"venue_id": "v1", "venue_name": "Old Ground", "referee_id": "r1", "referee_name": "A. Referee", "attendance": "10000"}
        first = [(m, old, H, A, (1, 1), (1, 0), "Ligue_1", "Played", ground) for m in TWO]
        self.settled(fixtures=first)
        self.night(fixtures=first)
        fact = {"venue": "venue_id", "referee": "referee_id", "attendance": "attendance"}

        def night(files=FILES, **moved):
            """The night after a daily pass of the season: (is it due again, does the match's date move, was it published)."""
            self.db.execute("DELETE FROM agg.calc_runs")
            self.db.execute("""INSERT INTO agg.calc_runs(kind, model_version, cohort_definition, status, started_at)
                               VALUES ('levels', 'test', 'season:2026', 'published', now())""")
            read = lambda: self.db.execute("SELECT updated_at, revision FROM core.matches WHERE id = %s", (self.m1,)).fetchone()  # noqa: E731
            before, published = read(), self.published()
            row = dict(zip(("score", "ht", "competition", "status", "ground"), first[0][4:]), **moved)
            self.night(**{**files, "fixtures": [(*first[0][:4], *row.values()), first[1]]})
            after = read()
            told = ("match", self.m1) in self.published() - published
            self.assertEqual(told, after[1] > before[1])
            return bool(due_seasons(self.db, datetime.now(timezone.utc) + timedelta(hours=13))), after[0] != before[0], told

        for name, new in {"attendance": {"attendance": "10012"}, "referee": {"referee_id": "r2", "referee_name": "B. Referee"},
                          "venue": {"venue_id": "v2", "venue_name": "New Ground"}}.items():
            with self.subTest(name):
                self.assertEqual(night(ground={**ground, **new}), (False, False, True))
                stored = self.db.execute(f"SELECT {fact[name]} FROM core.matches WHERE id = %s", (self.m1,)).fetchone()[0]
                self.assertIsNotNone(stored)
                self.assertEqual(night(ground={**ground, **new}), (False, False, False))
                self.assertEqual(night(ground=ground), (False, False, True))
                self.assertNotEqual(self.db.execute(f"SELECT {fact[name]} FROM core.matches WHERE id = %s", (self.m1,)).fetchone()[0], stored)
        for name, new in {"score": {"score": (2, 1)}, "half time": {"ht": (1, 1)}}.items():
            with self.subTest(name):
                self.assertEqual(night(**new), (True, True, True))
                self.assertEqual(night(), (True, True, True))
        with self.subTest("an attendance, and a card that the other files correct"):
            events = changed(EVENTS, ("m1", "yellow_card"), ("m1", "yellow_card", 31, 0, A, "a1", None))
            self.assertEqual(night({**FILES, "events": events}), (False, False, False))  # an old match, as before
            self.assertEqual(night({**FILES, "events": events}, ground={**ground, "attendance": "10013"}), (True, True, True))

    def test_metadata_keeps_the_local_match_day_and_elo_order_at_both_utc_boundaries(self):
        from vega import calculator, power, worker

        old = date.today() - timedelta(days=440)
        self.db.execute("UPDATE core.matches SET match_date=%s", (old,))
        ground = dict(venue_id="v1", venue_name="Ground", referee_id="r1", referee_name="Referee", attendance="10000")
        initial = [(m, str(old), H, A, (1, 1), (1, 0), "Ligue_1", "Played", ground) for m in TWO]
        self.settled(fixtures=initial)
        self.night(fixtures=initial)
        for offset, clock in ((1, "00:30"), (-1, "23:30"), (0, "20:30")):
            with self.subTest(offset=offset):
                self.db.execute("UPDATE core.matches SET kickoff_at = (match_date + time '21:00') AT TIME ZONE 'UTC'")
                self.db.execute("UPDATE core.matches SET kickoff_at=((match_date+%s::int)+%s::time) AT TIME ZONE 'UTC' WHERE id=%s",
                                (offset, clock, self.m1))
                self.db.execute("DELETE FROM ops.dirty_scopes; DELETE FROM agg.calc_runs")
                self.db.execute("""INSERT INTO agg.calc_runs(kind, model_version, cohort_definition, status, started_at)
                                   VALUES ('levels','test','season:2026','published',now())""")

                def read():
                    return self.db.execute("SELECT kickoff_at,updated_at,revision,attendance FROM core.matches WHERE id=%s", (self.m1,)).fetchone()

                before, published = read(), self.published()
                order = [r[0] for r in self.db.execute(power.ELO_MATCHES)]
                changed_ground = dict(ground, attendance=str(10012 + offset))
                self.night(fixtures=[(*initial[0][:-1], changed_ground), initial[1]])
                after = read()
                self.assertEqual(after[:2], before[:2])
                self.assertGreater(after[2], before[2])
                self.assertEqual(after[3], 10012 + offset)
                self.assertIn(("competition_season", self.ed), self.published() - published)
                self.assertEqual([r[0] for r in self.db.execute(power.ELO_MATCHES)], order)
                self.assertFalse(worker.due_seasons(self.db, datetime.now(timezone.utc) + timedelta(hours=13)))
                self.assertEqual(calculator.process_dirty(self.db), 0)

        self.night(fixtures=[(initial[0][0], str(old + timedelta(days=10)), *initial[0][2:]), initial[1]])
        moved = read()
        self.assertIsNone(moved[0])
        self.assertGreater(moved[1], after[1])
        self.assertTrue(worker.due_seasons(self.db, datetime.now(timezone.utc) + timedelta(hours=13)))

    def test_only_the_match_that_moved_is_written_and_published(self):
        """N2, N3, N7, R1, R3: a value, a row less, a row more, nothing that becomes zero."""
        cases = {
            "events: a minute": ("events", changed(EVENTS, ("m1", "yellow_card"), ("m1", "yellow_card", 31, 0, A, "a1", None))),
            "events: one less": ("events", changed(EVENTS, ("m1", "yellow_card"), None)),
            "events: one more": ("events", [*EVENTS, ("m1", "yellow_card", 80, 0, H, "h2", None)]),
            "shots: an outcome": ("shots", changed(SHOTS, ("m1", 2), ("m1", 2, 50, 0, H, "h2", SAVED))),
            "shots: one less": ("shots", changed(SHOTS, ("m1", 2), None)),
            "figures: an own goal": ("figures", changed(FIGURES, ("m1", H, "h2"), ("m1", H, "h2", 0, 1))),
            "raw: a minute": ("raw", changed(RAW, ("m1", 9), ("m1", 9, CARD, 1, 31, 0, A, "a1"))),
            "raw: one less": ("raw", changed(RAW, ("m1", 9), None)),
            "lineups: a substitute": ("lineups", changed(LINEUPS, ("m1", A, "a2"), ("m1", A, "a2", False, None, 90))),
            "lineups: minutes": ("lineups", changed(LINEUPS, ("m1", A, "a2"), ("m1", A, "a2", True, 2, 61))),
            "xmetrics: a figure": ("xmetrics", changed(XMETRICS, ("m1", H, "h1"), ("m1", H, "h1", 0.2, 0.1))),
            "xmetrics: nothing becomes zero": ("xmetrics", changed(XMETRICS, ("m1", H, "h2"), ("m1", H, "h2", 0.0, 0.0))),
        }
        # Reuse the two unchanged nights, but let each file prove it alone
        # can publish a change. Roll it back before the next case.
        self.settled()
        mine = ("player_match_stats",)
        still, facts, own, published = self.rows(self.m2, but=mine), self.facts(self.m2), self.facts(self.m1), self.published()
        for name, (file, rows) in cases.items():
            with self.subTest(name), self.db.transaction(force_rollback=True):
                self.night(**{file: rows})
                self.assertEqual(self.rows(self.m2, but=mine), still)
                self.assertEqual(self.facts(self.m2), facts)
                self.assertNotEqual(self.facts(self.m1), own)
                moved = self.assert_published(published, self.m1)
                for who in ("h2", "a1"):
                    self.assertIn(("player", self.player[who]), moved)

    def test_the_base_ends_with_the_file_whatever_was_there(self):
        """N3, N9, N10: a base that went through other files ends as one that read the last ones alone."""
        last = {"events": changed(EVENTS, ("m1", "yellow_card"), None), "shots": changed(SHOTS, ("m2", 3), ("m2", 3, 71, 0, A, "a2", GOAL)),
                "figures": changed(FIGURES, ("m2", A, "a1"), ("m2", A, "a1", 0, 1)), "raw": changed(RAW, ("m1", 9), None),
                "lineups": LINEUPS, "xmetrics": XMETRICS}
        self.settled(**last)
        alone = self.facts(self.m1, self.m2)
        self.settled(events=[*EVENTS, ("m1", "red_card", 89, 0, H, "h3", None)], shots=[*SHOTS, ("m2", 4, 88, 0, H, "h1", MISS)])
        self.assertNotEqual(self.facts(self.m1, self.m2)["shots"], alone["shots"])
        self.settled(**last)
        after = self.facts(self.m1, self.m2)
        for table in ("match_events", "shots", "match_actions", "player_match_stats", "lineup_players", "opta_player_xmetrics"):
            self.assertEqual(after[table], alone[table], table)

    def test_a_match_that_leaves_the_file_stays(self):
        """N5."""
        self.settled()
        facts, published = self.facts(self.m1, self.m2), self.published()
        self.night(**{k: [r for r in rows if r[0] != "m1"] for k, rows in FILES.items()})
        self.assertEqual(self.facts(self.m1, self.m2), facts)
        self.assertEqual(self.published(), published)

    def test_an_unchanged_appearance_counts_once_only_when_one_of_its_rows_changes(self):
        from test_panna_halves_e2e import figures_file, lineups_file
        from vega.panna.sync import run_sync

        # A lineup player has independent detail and starter rows.
        for name, write, rows, correction in (
            ("opta_lineups.parquet", lineups_file, LINEUPS, ("m1", H, "h1", True, 1, 25)),
            ("opta_player_stats.parquet", figures_file, FIGURES, ("m1", H, "h1", 2, 0)),
        ):
            edited = changed(rows, correction[:3], correction)
            for batch, expected in ((rows, 8), (rows, 0), (edited, 1), (edited, 0)):
                with self.subTest(asset=name, expected=expected):
                    path = write(self.dir / name, batch)
                    asset = dict(release_tag="opta-latest", name=name, path=str(path), size=path.stat().st_size)
                    before = self.rows(self.m1, self.m2)
                    done = run_sync(self.db, assets=[asset], scratch_dir=self.dir / "scratch", force=True)
                    self.assertEqual(done["status"], "ok", done)
                    if not expected:
                        self.assertEqual(self.rows(self.m1, self.m2), before)
                    stored = self.db.execute("""SELECT rows_processed, rows_written FROM ops.panna_sync_state
                                                WHERE release_tag='opta-latest' AND asset_name=%s""", (name,)).fetchone()
                    self.assertEqual((stored, done["rows_written"]), ((8, expected), expected))

    def test_a_final_correction_in_another_batch_does_not_republish_on_replay(self):
        from test_panna_halves_e2e import figures_file, lineups_file, xmetrics_file
        from vega.panna import ingest
        for write, read, earlier, final in (
            (lineups_file, lambda p: ingest.load_lineups(self.db, p, {}, set()),
             (True, 1, 90), (False, None, 15)),
            (figures_file, lambda p: ingest.load_player_stats(self.db, p, {}, set()), (0, 0), (3, 0)),
            (xmetrics_file, lambda p: ingest.load_xmetrics(self.db, p), (0.25, 0.1), (0.85, 0.3)),
        ):
            path = write(self.dir / "corrections.parquet", [
                ("m1", H, "h1", *earlier), ("unknown", H, "h1", *earlier),
                ("m2", H, "h2", *earlier), ("m1", H, "h1", *final)])
            with self.subTest(asset=write.__name__), mock.patch.object(ingest, "BATCH_SIZE", 2):
                read(path)
                self.db.execute("DELETE FROM ops.dirty_scopes")
                before = self.published()
                # Metrics refresh played rows' timestamps, even when the measures stay the same.
                refreshed = ("player_match_stats",) if write is xmetrics_file else ()
                prior = self.rows(self.m1, self.m2, but=refreshed)
                self.assertEqual(read(path), (4, 0))
                self.assertEqual(self.rows(self.m1, self.m2, but=refreshed), prior)
                self.assert_published(before)
                self.assertEqual(self.published(), before)
        self.assertEqual(self.db.execute(
            """SELECT d.minutes_played, s.goals, x.xg
               FROM core.opta_lineup_details d JOIN core.player_match_stats s USING (season_id,match_id,player_id)
               JOIN core.opta_player_xmetrics x USING (season_id,match_id,player_id)
               WHERE d.season_id=2026 AND d.match_id=%s AND d.player_id=%s""",
            (self.m1, self.player["h1"])).fetchone(), (15, 3, 0.85))

    def test_a_row_twice_in_a_file_is_not_published_every_night(self):
        """N6: the last one counts, tonight and tomorrow."""
        twice = {"figures": [*FIGURES, ("m1", H, "h2", 0, 1)], "xmetrics": [*XMETRICS, ("m1", H, "h1", 0.9, 0.8)],
                 "lineups": [*LINEUPS, ("m1", A, "a2", True, 2, 45)]}
        self.settled(**twice)
        facts, published = self.facts(self.m1, self.m2), self.published()
        self.assertEqual(self.db.execute("SELECT own_goals, (SELECT xg FROM core.player_match_stats WHERE match_id = %s AND player_id = %s) "
                                         "FROM core.player_match_stats WHERE match_id = %s AND player_id = %s",
                                         (self.m1, self.player["h1"], self.m1, self.player["h2"])).fetchone(), (1, 0.9))
        self.night(**twice)
        self.assertEqual(self.facts(self.m1, self.m2), facts)
        self.assertEqual(self.published(), published)
        self.assertEqual(self.queued(), set())

    def test_a_player_and_a_club_that_become_others(self):
        """N9: the files are the same, their keys name another player, then another club, of ours."""
        self.settled()
        new = self.db.execute("INSERT INTO core.players(name) VALUES ('h2 again') RETURNING id").fetchone()[0]
        self.db.execute("UPDATE core.provider_ids SET entity_id = %s WHERE entity_type = 'player' AND provider = 'opta' AND provider_key = 'h2'", (new,))
        published = self.published()
        self.night()
        for table in ("shots", "match_actions"):
            self.assertEqual(self.db.execute(f"SELECT count(*) FILTER (WHERE player_id = %s), count(*) FILTER (WHERE player_id = %s) "
                                             f"FROM core.{table} WHERE match_id IN (%s, %s)", (self.player["h2"], new, self.m1, self.m2)).fetchone(), (0, 2), table)
        self.assert_published(published, self.m1, self.m2)

        # The same two clubs, the other way round: the base's own columns say it, no column of the file does.
        self.settled()
        self.db.execute("UPDATE core.shots SET team_id = %s WHERE team_id = %s AND match_id = %s", (self.team[A], self.team[H], self.m2))
        published = self.published()
        self.night()
        self.assertEqual({r[0] for r in self.db.execute("SELECT team_id FROM core.shots WHERE match_id = %s AND shot_no < 3", (self.m2,))}, {self.team[H]})
        self.assert_published(published, self.m2)

    def test_a_stop_in_the_middle(self):
        """N11: what was committed stands, published once; the next pass writes the rest."""
        from vega.panna import ingest

        self.settled()
        files = {"shots": [(*r[:2], r[2] + 1, *r[3:]) for r in SHOTS], "raw": [(*r[:4], r[4] + 1, *r[5:]) for r in RAW]}
        whole = ingest._publish_matches_tx
        for file, stop in (("shots", 1), ("raw", 1)):
            with self.subTest(file):
                published, calls = self.published(), []

                def publish(conn, matches, **options):
                    calls.append(set(matches))
                    if len(calls) > stop:
                        raise KeyboardInterrupt  # the task is stopped: nothing after this runs
                    return whole(conn, matches, **options)

                with mock.patch.object(ingest, "BATCH_SIZE", 4), mock.patch.object(ingest, "_publish_matches_tx", publish):
                    path = (self.dir / f"{file}.parquet")
                    loader = {"raw": ingest.load_match_actions, "shots": ingest.load_shot_events}[file]
                    from test_panna_halves_e2e import shots_file
                    {"raw": raw_file, "shots": shots_file}[file](path, files[file])
                    if file == "raw":
                        with self.assertRaises(KeyboardInterrupt):
                            loader(self.db, path)
                        self.assertEqual({i for k, i in self.published() - published if k == "match"}, {self.m1})
                loader(self.db, path)
                self.assertEqual({(k, i): n for (k, i), n in (self.published() - published).items() if k == "match"},
                                 {("match", self.m1): 1, ("match", self.m2): 1})
                again = self.published()
                loader(self.db, path)
                self.assertEqual(self.published(), again)

    def test_a_deadlock_plays_the_batch_again(self):
        """N14: the live worker held the same rows. The end is the one of a night without it, and nothing is written twice."""
        from vega.panna import ingest

        whole = ingest._publish_matches_tx
        base = [(m, n, CARD, 1 + (n > 4), n, 0, H, "h1") for m in TWO for n in range(1, 9)]
        path = raw_file(self.dir / "deadlock.parquet", base)
        for fail in (1, 3, 6):
            with self.subTest(batch=fail):
                self.db.execute("DELETE FROM core.match_actions")
                self.db.execute("DELETE FROM ops.resource_versions")
                calls = []

                def publish(conn, matches, **options):
                    calls.append(1)
                    whole(conn, matches, **options)
                    if len(calls) == fail:
                        raise psycopg.errors.DeadlockDetected("deadlock detected")

                with mock.patch.object(ingest, "BATCH_SIZE", 3), mock.patch.object(ingest, "_publish_matches_tx", publish):
                    self.assertEqual(ingest.load_match_actions(self.db, path), (16, 16))
                self.assertEqual(self.db.execute("SELECT match_id, ordinal, event_id FROM core.match_actions ORDER BY 1, 2").fetchall(),
                                 [(mid, n - 1, n) for mid in (self.m1, self.m2) for n in range(1, 9)])
                # Batches of 3 rows: the first match is in three of them, the second in four.
                self.assertEqual({i: n for (k, i), n in self.published().items() if k == "match"}, {self.m1: 3, self.m2: 4})

    def test_a_deadlock_in_any_loader_does_not_stop_the_night(self):
        """N14: every loader that publishes, its first and its second publication, the wait left out."""
        from vega.panna import ingest

        self.night()
        self.night()
        facts = self.facts(self.m1, self.m2)
        whole = ingest._publish_matches_tx
        for table in ("match_events", "shots", "match_actions", "opta_player_xmetrics", "lineup_players", "player_match_stats"):
            with self.subTest(table):
                self.db.execute(f"DELETE FROM core.{table} WHERE match_id = %s", (self.m1,))
                calls = []

                def publish(conn, matches, **options):
                    whole(conn, matches, **options)
                    calls.append(matches)
                    if len(calls) == 1:
                        raise psycopg.errors.DeadlockDetected("deadlock detected")

                with mock.patch.object(ingest, "_publish_matches_tx", publish), mock.patch.object(ingest.time, "sleep"):
                    self.night()  # `sync` asserts that no file failed
                self.assertGreater(len(calls), 1)
                self.night()
                self.assertEqual(self.facts(self.m1, self.m2), facts)

    def test_what_a_loader_corrects_beside_its_table_is_published(self):
        """N4, N13: the coverage of a family, the minutes of a line-up, the eleven starters, a stale row of a line-up."""
        self.settled()
        with self.subTest("coverage"):
            self.db.execute("UPDATE core.match_coverage SET player_stats = 'pending' WHERE match_id = %s", (self.m1,))
            published = self.published()
            self.night()
            self.assertEqual(self.db.execute("SELECT player_stats::text FROM core.match_coverage WHERE match_id = %s", (self.m1,)).fetchone(), ("ok",))
            self.assert_published(published, self.m1)
        with self.subTest("minutes"):
            self.db.execute("DELETE FROM ops.dirty_scopes")
            self.db.execute("UPDATE core.opta_lineup_details SET minutes_played = 0 WHERE match_id = %s AND player_id = %s", (self.m1, self.player["h1"]))
            published = self.published()
            self.night(("lineups",))
            self.assertEqual(self.db.execute("SELECT minutes_played FROM core.opta_lineup_details WHERE match_id = %s AND player_id = %s",
                                             (self.m1, self.player["h1"])).fetchone(), (90,))
            self.assert_published(published, self.m1)

    def eleven(self, match, starters):
        """A line-up of `starters` more home players; the places of the eleven are known when they are eleven."""
        keys = [f"x{n}" for n in range(1, starters + 1)]
        for k in keys:
            if k not in self.player:
                self.player[k] = self.db.execute("INSERT INTO core.players(name, country_code) VALUES (%s, 'FRA') RETURNING id", (k,)).fetchone()[0]
                self.key("player", k, self.player[k])
        return [(match, H, k, True, n if starters == 11 else None, 90) for n, k in enumerate(keys, start=1)]

    def _contradictory_lineup(self):
        from test_panna_halves_e2e import figures_file, lineups_file

        players = self.eleven("m1", 11) + [("m1", H, "h1", False, 4, 20)]
        lineup = lineups_file(self.dir / "lineup.parquet", players)
        table = pq.read_table(lineup).append_column("sub_on_minute", pa.array([60] * 4 + [None] * 7 + [70]))
        pq.write_table(table, lineup)
        stats = figures_file(self.dir / "stats.parquet", [(m, t, p, 0, 0) for m, t, p, *_ in players])
        pq.write_table(pq.read_table(stats).append_column("gameStarted", pa.array([1] * 11 + [0])), stats)
        return lineup, stats

    def _assert_starters(self, *keys):
        self.assertEqual(self.db.execute(
            """WITH expected AS (SELECT unnest(%s::integer[]) AS player_id),
                    actual AS (SELECT player_id FROM core.lineup_players
                               WHERE season_id=2026 AND match_id=%s AND team_id=%s AND is_starter)
               (TABLE expected EXCEPT ALL TABLE actual) UNION ALL (TABLE actual EXCEPT ALL TABLE expected)""",
            ([self.player[k] for k in keys], self.m1, self.team[H])).fetchall(), [])

    def test_only_a_complete_stats_eleven_confirms_the_disputed_starts_in_either_order(self):
        from vega.panna import ingest
        lineup, stats = self._contradictory_lineup()
        xi = [f"x{n}" for n in range(1, 12)]
        for stats_first in (True, False):
            with self.subTest(stats_first=stats_first), self.db.transaction(force_rollback=True), mock.patch.object(ingest, "BATCH_SIZE", 6):
                if stats_first:
                    ingest.load_player_stats(self.db, stats, {}, set())
                ingest.load_lineups(self.db, lineup, {}, set())
                if not stats_first:
                    self.assertEqual(self.db.execute(
                        "SELECT count(is_starter) FROM core.lineup_players WHERE season_id=2026 AND match_id=%s",
                        (self.m1,)).fetchone(), (12,))
                    self._assert_starters(*xi[4:])
                    ingest.load_player_stats(self.db, stats, {}, set())
                self._assert_starters(*xi)
                before = self.rows(self.m1), self.published()
                self.assertEqual(ingest.load_lineups(self.db, lineup, {}, set()), (12, 0))
                self.assertEqual(ingest.load_player_stats(self.db, stats, {}, set()), (12, 0))
                self.assertEqual((self.rows(self.m1), self.published()), before)

    def test_changed_evidence_withdraws_only_the_disputed_starts(self):
        from vega.panna import ingest
        lineup, stats = self._contradictory_lineup()
        xi = [f"x{n}" for n in range(1, 12)]
        table = pq.read_table(lineup)
        figures = pq.read_table(stats)
        for column, index, value in (("gameStarted", 0, 0), ("gameStarted", 11, 1),
                                     ("position", 0, "Substitute"), ("is_starter", 0, False),
                                     ("formation_place", 0, 2)):
            with self.subTest(correction=column, index=index), self.db.transaction(force_rollback=True):
                ingest.load_lineups(self.db, lineup, {}, set())
                ingest.load_player_stats(self.db, stats, {}, set())
                self._assert_starters(*xi)
                rows, reader = (figures, ingest.load_player_stats) if column == "gameStarted" else (table, ingest.load_lineups)
                data = rows.to_pylist()
                data[index][column] = value
                path = self.dir / "correction.parquet"
                pq.write_table(pa.Table.from_pylist(data, schema=rows.schema), path)
                self.db.execute("DELETE FROM ops.dirty_scopes")
                before = self.published()
                reader(self.db, path, {}, set())
                self._assert_starters(*xi[4:])
                self.assert_published(before, self.m1)
                stable = self.rows(self.m1), self.published()
                self.assertEqual(reader(self.db, path, {}, set()), (12, 0))
                self.assertEqual((self.rows(self.m1), self.published()), stable)

    def test_a_split_sheet_does_not_promote_a_reserve_to_fill_a_slot(self):
        from test_panna_halves_e2e import lineups_file
        from vega.panna import ingest
        players = self.eleven("m1", 11) + [("m1", H, key, True, None, 45) for key in ("h1", "h2")]
        lineup = lineups_file(self.dir / "lineup.parquet", players)
        table = pq.read_table(lineup)
        rows = table.to_pylist()
        rows[10]["is_starter"] = False  # A reserve still listed as a defender in slot 11.
        pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), lineup)
        with mock.patch.object(ingest, "BATCH_SIZE", 6):
            ingest.load_lineups(self.db, lineup, {}, set())
            self._assert_starters(*(f"x{n}" for n in range(1, 11)), "h1", "h2")
            before = self.rows(self.m1), self.published()
            self.assertEqual(ingest.load_lineups(self.db, lineup, {}, set()), (13, 0))
            self.assertEqual((self.rows(self.m1), self.published()), before)

    def test_an_unchanged_dispute_needs_current_unheld_players(self):
        from vega.panna import ingest
        lineup, stats = self._contradictory_lineup()
        xi = [f"x{n}" for n in range(1, 12)]
        ingest.load_lineups(self.db, lineup, {}, set())
        ingest.load_player_stats(self.db, stats, {}, set())
        self._assert_starters(*xi)
        for query in (
            "UPDATE core.provider_ids SET is_current=false WHERE entity_type='player' AND provider='opta' AND entity_id=%s",
            """INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
               VALUES ('player','opta','x11',%s,'club_name_birth',now())""",
        ):
            with self.subTest(query=query), self.db.transaction(force_rollback=True):
                self.db.execute(query, (self.player["x11"],))
                self.db.execute("DELETE FROM ops.dirty_scopes")
                before = self.published()
                ingest.load_lineups(self.db, lineup, {}, set())
                self._assert_starters(*xi[4:])
                self.assert_published(before, self.m1)

    def test_disputed_starts_stay_local_to_the_opta_sheet_without_spills(self):
        from vega.panna import ingest
        lineup, stats = self._contradictory_lineup()
        self.db.execute("SET ROLE vega_collect")
        self.addCleanup(self.db.execute, "RESET ROLE")
        ingest.load_lineups(self.db, lineup, {}, set())
        ingest.load_player_stats(self.db, stats, {}, set())
        self._assert_starters(*(f"x{n}" for n in range(1, 12)))
        self.db.execute("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'lineups','pitchapi')", (self.m2,))
        for mid in (self.m1, self.m2):
            plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + ingest._DISPUTED_STARTERS,
                                   {"sid": 2026, "mids": [mid], "held_teams": [], "held_players": []}).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Actual Rows"], 0)
            stack, tables = [plan], set()
            while stack:
                node = stack.pop()
                self.assertEqual(node["Temp Written Blocks"], 0)
                table = node.get("Relation Name", "")
                if node["Actual Loops"] and table.startswith(("lineup_players_", "opta_lineup_details_", "opta_player_match_extra_")):
                    self.assertTrue(table.endswith("s2026"), table)
                    self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 22, table)
                    tables.add(table)
                stack.extend(node.get("Plans", []))
            self.assertEqual("opta_lineup_details_s2026" in tables, mid == self.m1)

    def test_only_the_match_whose_starters_changed_is_published(self):
        from test_panna_halves_e2e import events_file, lineups_file
        from vega.panna import ingest
        path = self.dir / "lineups.parquet"
        unchanged = self.eleven("m2", 12)
        for own in ("forecast", "substitute", "events"):
            with self.subTest(loader=own), self.db.transaction(force_rollback=True):
                rows = self.eleven("m1", 12 if own == "events" else 11) + unchanged
                lineups_file(path, rows)
                ingest.load_lineups(self.db, path, {}, set())
                if own != "events":
                    self.db.execute("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                                       VALUES (2026, %s, %s, %s, true)""", (self.m1, self.team[H], self.player["h1"]))
                    if own == "substitute":
                        self.db.execute("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, sub_on_minute)
                                           VALUES (2026, %s, %s, %s, 60)""", (self.m1, self.team[H], self.player["h1"]))

                    def read():
                        return ingest.load_lineups(self.db, path, {}, set())
                else:
                    events_file(path, [("m1", "substitution", 60, 0, H, "x1", "x12"),
                                       ("m2", "yellow_card", 56, 0, H, "x1", None)])

                    def read():
                        return ingest.load_events(self.db, path)

                    read()
                    self.db.execute("UPDATE core.lineup_players SET is_starter=true WHERE match_id=%s", (self.m1,))
                untouched = self.rows(self.m2)
                for changed in ((self.m1,), ()):
                    self.db.execute("DELETE FROM ops.dirty_scopes")
                    before = self.published()
                    read()
                    self.assertEqual(self.db.execute("""SELECT match_id,count(*) FROM core.lineup_players
                                                       WHERE season_id=2026 AND is_starter GROUP BY match_id ORDER BY 1""").fetchall(),
                                     [(self.m1, 11), (self.m2, 12)])
                    self.assertEqual(self.rows(self.m2), untouched)
                    self.assert_published(before, *changed)

    def test_substitute_corrections_use_the_lineup_provider_on_mixed_fixtures(self):
        from test_panna_halves_e2e import events_file, lineups_file
        from vega.panna import ingest
        path = self.dir / "appearances.parquet"
        lineups_file(path, self.eleven("m1", 12) + self.eleven("m2", 12))
        ingest.load_lineups(self.db, path, {}, set())
        self.db.execute("UPDATE core.matches SET source='pitchapi' WHERE id=ANY(%s)", ([self.m1, self.m2],))
        self.key("match", "m_mixed_2026", self.m1, provider="pitchapi")
        self.db.execute("DELETE FROM ops.family_provenance WHERE family='lineups' AND match_id=%s", (self.m2,))
        for key in ("m1", "m2"):
            events_file(path, [(key, "substitution", 60, 0, H, "x1", "x12")])
            ingest.load_events(self.db, path)
            self.db.execute("DELETE FROM ops.dirty_scopes")
            before = self.published()
            ingest.load_events(self.db, path)
            self.assert_published(before)
        self.assertEqual(self.db.execute("""SELECT match_id,count(*) FROM core.lineup_players
                                           WHERE season_id=2026 AND is_starter GROUP BY match_id ORDER BY 1""").fetchall(),
                         [(self.m1, 11), (self.m2, 12)])

    def test_a_stale_row_of_a_line_up_goes_and_says_so(self):
        """N4: a forecast eleven held one more starter; Opta's eleven is the file's."""
        rows = self.eleven("m1", 11)
        self.night(but=tuple(k for k in FILES if k != "lineups"), lineups=rows)
        stale = self.db.execute("INSERT INTO core.players(name) VALUES ('forecast') RETURNING id").fetchone()[0]
        self.db.execute("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (2026, %s, %s, %s, true)",
                        (self.m1, self.team[H], stale))
        self.db.execute("DELETE FROM ops.dirty_scopes")
        published = self.published()
        self.night(but=tuple(k for k in FILES if k != "lineups"), lineups=rows)
        self.assertEqual(self.db.execute("SELECT count(*), count(*) FILTER (WHERE player_id = %s) FROM core.lineup_players WHERE match_id = %s",
                                         (stale, self.m1)).fetchone(), (11, 0))
        self.assert_published(published, self.m1)

    def test_substitutions_leave_eleven_starters_even_when_an_entrant_repeats(self):
        from test_panna_halves_e2e import events_file, lineups_file
        from vega.panna import ingest
        path = self.dir / "appearances.parquet"
        lineups_file(path, self.eleven("m1", 12) + self.eleven("m2", 13))
        ingest.load_lineups(self.db, path, {}, set())
        events_file(path, [(key, "substitution", minute, 0, H, off, on)
                           for key in ("m1", "m2")
                           for minute, off, on in ((60, "x1", "x11"), (75, "x2", "x12"), (80, "x3", "x12"))])
        for _ in range(2):
            ingest.load_events(self.db, path)
            self.assertEqual(self.db.execute("""SELECT match_id,count(*) FROM core.lineup_players
                                               WHERE season_id=2026 AND is_starter GROUP BY match_id ORDER BY 1""").fetchall(),
                             [(self.m1, 12), (self.m2, 11)])

    def test_a_twelfth_starter_corrected_by_the_events_says_so(self):
        """N13: the events say that he came on: he is no starter."""
        rows = self.eleven("m1", 12)
        self.night(but=tuple(k for k in FILES if k != "lineups"), lineups=rows)
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.lineup_players WHERE match_id = %s AND is_starter", (self.m1,)).fetchone(), (12,))
        events = [("m1", "substitution", 60, 0, H, "x1", "x12")]
        self.night(but=tuple(k for k in FILES if k != "events"), events=events)
        self.db.execute("UPDATE core.lineup_players SET is_starter = true WHERE match_id = %s", (self.m1,))
        self.db.execute("DELETE FROM ops.dirty_scopes")
        published = self.published()
        self.night(but=tuple(k for k in FILES if k != "events"), events=events)  # the events themselves are the same
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.lineup_players WHERE match_id = %s AND is_starter", (self.m1,)).fetchone(), (11,))
        self.assert_published(published, self.m1)

    def test_only_a_complete_opta_team_can_report_a_sparse_zero(self):
        from vega.panna import ingest
        self.eleven("m1", 11)
        games = {"m1": self.m1, "m2": self.m2, "short": self.match("short"), "missing": self.match("missing"),
                 "unmeasured": self.match("unmeasured"), "fresh": self.match("fresh"),
                 "extra": self.match("extra", home_score_90=1, away_score_90=1, home_score_et=1, away_score_et=1)}
        self.key("match", "m_mixed_2026", self.m2, provider="pitchapi")
        path = self.dir / "stats.parquet"

        def totals():
            return {mid: (shots, tackles, passes) for mid, shots, tackles, passes in self.db.execute(
                """SELECT match_id,total_shots,tackles,passes FROM core.team_match_stats
                   WHERE season_id=2026 AND team_id=%s AND period='all'""", (self.team[H],))}

        def write(correction):
            rows = []
            for match in games:
                if not correction and match == "fresh":
                    continue
                for n in range(1, 12):
                    if correction and match == "missing" and n == 11:
                        continue
                    value = 1 if not correction and n == 1 else None
                    rows.append(dict(match_id=match, team_id=H, player_id=f"x{n}",
                                     minsPlayed=25 if correction and match == "short" and n == 11 else 90,
                                     touches=None if correction and match == "unmeasured" and n == 11 else 1,
                                     totalScoringAtt=value, totalTackle=value, totalPass=None))
            pq.write_table(pa.Table.from_pylist(rows), path)
            self.db.execute("SET ROLE vega_collect")
            try:
                with mock.patch.object(ingest, "BATCH_SIZE", 9):
                    ingest.load_player_stats(self.db, path, {}, set())
            finally:
                self.db.execute("RESET ROLE")

        write(False)
        initial = {mid: (1, 1, None) for key, mid in games.items() if key != "fresh"}
        self.assertEqual(totals(), initial)
        expected = {**initial, self.m1: (0, 0, None), games["fresh"]: (0, 0, None)}
        for attempt in range(2):
            self.db.execute("DELETE FROM ops.dirty_scopes")
            before = self.published()
            write(True)
            with self.subTest(attempt=attempt):
                self.assertEqual(self.db.execute(
                    """SELECT sum(total_shots),sum(tackles) FROM core.player_match_stats
                       WHERE season_id=2026 AND match_id=%s""", (self.m1,)).fetchone(), (0, 0))
                self.assertEqual(totals(), expected)
                if attempt:
                    self.assert_published(before)

    def test_a_changed_figure_says_when(self):
        """R2: arrival_grades and probable read player_match_stats.updated_at: an upsert that changes a row must date it."""
        self.night(("xmetrics",))
        self.db.execute("UPDATE core.player_match_stats SET updated_at = '2026-12-01'")
        self.night(("xmetrics",), figures=changed(FIGURES, ("m1", H, "h2"), ("m1", H, "h2", 0, 1)))
        self.assertEqual(self.db.execute(
            "SELECT match_id, player_id FROM core.player_match_stats WHERE updated_at > '2026-12-01'").fetchall(), [(self.m1, self.player["h2"])])

    def test_the_teams_are_queued_once_the_change_is_there(self):
        """R1: the calculation reads the figures and the actions; it must be queued by the file that brings them, after them."""
        self.settled()
        for file, rows in (("figures", changed(FIGURES, ("m1", H, "h2"), ("m1", H, "h2", 0, 1))),
                           ("raw", changed(RAW, ("m1", 9), ("m1", 9, CARD, 1, 31, 0, A, "a1")))):
            with self.subTest(file), self.db.transaction(force_rollback=True):
                self.night(but=tuple(k for k in FILES if k != file), **{file: rows})
                self.assertEqual(self.queued(), set(self.team.values()))

    def test_coach_names_survive_case_and_non_latin_letters_across_batches(self):
        import json
        from test_panna_halves_e2e import lineups_file
        from vega.panna import ingest
        path = self.dir / "lineups.parquet"
        for size in (1, 4):
            for home, away in (("田中健", "山田和"), ("Álvaro", "Alvaro")):
                with (self.subTest(size=size, home=home), self.db.transaction(force_rollback=True),
                      mock.patch.object(ingest, "BATCH_SIZE", size)):
                    lineups_file(path, LINEUPS[:4])
                    officials = [json.dumps({"name": home})] * 2 + [json.dumps([{"type": "manager", "name": away}])] * 2
                    pq.write_table(pq.read_table(path).append_column("team_official_json", pa.array(officials)), path)
                    for _ in range(2):
                        ingest.load_lineups(self.db, path, {}, set())
                        self.assertEqual(dict(self.db.execute(
                            """SELECT l.side::text,c.name FROM core.lineups l JOIN core.coaches c ON c.id=l.coach_id
                               WHERE l.season_id=2026 AND l.match_id=%s""", (self.m1,)).fetchall()),
                            {"home": home, "away": away})
                    self.assertEqual(self.db.execute("SELECT count(*) FROM core.coaches").fetchone()[0], 2)

    def test_an_ambiguous_official_does_not_replace_a_confirmed_coach(self):
        from test_panna_halves_e2e import lineups_file
        from vega.panna import ingest
        path = lineups_file(self.dir / "lineups.parquet", LINEUPS[:2])
        players = pq.read_table(path)
        self.db.execute("INSERT INTO core.coaches(name) VALUES ('Alex Lee'),('ALEX LEE')")
        for coach in ("Confirmed", "Alex Lee", "Alex Lee"):
            pq.write_table(players.append_column("team_official_json", pa.array([coach, coach])), path)
            ingest.load_lineups(self.db, path, {}, set())
            self.assertEqual(self.db.execute(
                """SELECT c.name FROM core.lineups l JOIN core.coaches c ON c.id=l.coach_id
                   WHERE l.season_id=2026 AND l.match_id=%s""", (self.m1,)).fetchall(), [("Confirmed",)])

    def test_action_ids_keep_bigint_precision_in_text_columns(self):
        from vega.panna import catalog, ingest
        path = raw_file(self.dir / "actions.parquet", [("m1", i, CARD, 1, i, 0, H, "h1") for i in (1, 2, 3)])
        rows = pq.read_table(path)
        keys = [2**53, 2**53 + 1, 2**63 - 1]
        pq.write_table(rows.set_column(rows.schema.get_field_index("event_id"), "event_id", pa.array(list(map(str, keys)))), path)
        for expected in (3, 0):
            self.assertEqual(ingest.load_match_actions(self.db, path), (3, expected))
            self.assertEqual([k for k, in self.db.execute(
                "SELECT event_id FROM core.match_actions WHERE season_id=2026 AND match_id=%s ORDER BY ordinal",
                (self.m1,))], keys)
        for raw, exact in (("-9223372036854775808", -(2**63)), ("9223372036854775808", None),
                           ("9.007199254740993e15", 2**53 + 1), ("123.0", 123), ("nan", None)):
            self.assertEqual(catalog.safe_bigint(raw, strict_exact=True), exact)
        with self.assertRaisesRegex(ValueError, "LOSSY_INT_CONVERSION"):
            catalog.safe_bigint("123.000000000000001", strict_exact=True)

    def test_a_pass_replacing_the_only_shot_invalidates_its_period_on_import(self):
        shots = [("m1", 1, 47, 2, H, "h1", MISS), ("m2", 1, 49, 1, H, "h1", MISS),
                 ("m2", 2, 46, 2, A, "a1", MISS), ("m2", 3, 108, 30, A, "a2", MISS)]
        self.sync(shots=shots, raw=[("m1", 1, MISS, 1, 47, 2, H, "h1")])
        self.assertEqual(self.shots(self.m1)[1][1], "first_half")
        # A pass unrelated to m2's shots says nothing about the order at the break or about extra time.
        other = self.shots(self.m2)
        self.assertEqual({k: p for k, (_, p) in other.items()}, {1: "first_half", 2: "second_half", 3: None})
        passes = [("m1", 1, 1, 1, 47, 2, H, "h1"), ("m2", 4, 1, 1, 18, 0, A, "a1")]
        self.sync(raw=passes)
        self.assertEqual(self.db.execute("SELECT event_id, type_code FROM core.match_actions WHERE match_id=%s",
                                         (self.m1,)).fetchall(), [(1, 1)])
        self.assertIsNone(self.shots(self.m1)[1][1])
        self.assertEqual(self.shots(self.m2), other)
        settled = self.state(self.m1, self.m2)
        self.sync(raw=passes)
        self.assertEqual(self.state(self.m1, self.m2), settled)

    def test_raw_actions_cut_between_two_batches(self):
        """N12: a match is compared batch by batch: whatever moves, the base ends with the file's rows and nothing else."""
        from vega.panna import ingest

        base = [(m, n, CARD, 1 + (n > 4), n, 0, H, "h1") for m in TWO for n in range(1, 9)]

        def change(rows, at, minute):
            return [(*r[:4], minute, *r[5:]) if i == at else r for i, r in enumerate(rows)]

        files = {"first": change(base, 0, 44), "middle": change(base, 4, 44), "last": change(base, 7, 44), "second match": change(base, 12, 44),
                 "longer": base[:8] + [("m1", 99, CARD, 2, 80, 0, H, "h1")] + base[8:], "shorter": base[:5] + base[8:], "same": base,
                 "one left": base[:1] + base[8:], "mixed": [r for pair in zip(base[:8], base[8:]) for r in pair], "again": base}
        with mock.patch.object(ingest, "BATCH_SIZE", 3):
            for name, rows in files.items():
                with self.subTest(name):
                    path = raw_file(self.dir / f"{name}.parquet", rows)
                    before = self.rows(self.m2)["match_actions"]
                    ingest.load_match_actions(self.db, path)
                    stored = self.db.execute(
                        "SELECT match_id, ordinal, event_id, minute FROM core.match_actions WHERE season_id = 2026 ORDER BY 1, 2").fetchall()
                    expected = [(mid, i, r[1], r[4]) for key, mid in (("m1", self.m1), ("m2", self.m2)) for i, r in enumerate(x for x in rows if x[0] == key)]
                    self.assertEqual(stored, expected)
                    if name in ("middle", "last", "shorter", "same", "one left", "again") and before:
                        published = self.published()
                        self.assertEqual(ingest.load_match_actions(self.db, path), (len(rows), 0))
                        self.assertEqual(self.published(), published)

    def test_two_keys_feed_one_match(self):
        """N16: the rows of a former key are left out beside those of the current one, wherever the batches cut them."""
        from vega.panna import ingest

        self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match', 'opta', 'old', %s, false)",
                        (self.m1,))
        now = [("m1", n, CARD, 1 + (n > 4), n, 0, H, "h1") for n in range(1, 9)]
        old = [("old", 90 + n, CARD, 1, 40 + n, 0, H, "h2") for n in range(4)]
        orders = {"before": old + now, "between": now[:3] + old + now[3:], "after": now + old,
                  "in turn": [r for pair in zip(now, [*old, *old]) for r in pair], "none": now}
        for size in (2, 3, 5, 100):
            for name, rows in orders.items():
                with self.subTest(name, batch=size), mock.patch.object(ingest, "BATCH_SIZE", size):
                    path = raw_file(self.dir / f"{name}{size}.parquet", rows)
                    for _ in range(2):
                        ingest.load_match_actions(self.db, path)
                        self.assertEqual([r[0] for r in self.db.execute("SELECT event_id FROM core.match_actions WHERE match_id = %s ORDER BY ordinal", (self.m1,))],
                                         list(range(1, 9)))

    def test_an_old_match_that_gains_a_file_reads_the_others_again(self):
        """N17: a match out of the window whose figures arrive last takes its expected goals the same night."""
        old = self.match("old", days=100)
        rows = {k: [("old", *r[1:]) for r in v if r[0] == "m1"] for k, v in FILES.items()}
        for _ in range(2):  # the first pass of a file is always whole
            self.night(("figures",), **{k: v for k, v in rows.items() if k != "figures"})
            self.sync(figures=[])
        self.night(**rows)
        self.assertAlmostEqual(self.db.execute("SELECT xg FROM core.player_match_stats WHERE match_id = %s AND player_id = %s",
                                               (old, self.player["h1"])).fetchone()[0], 0.123456789, places=6)
        self.db.execute("DELETE FROM ops.dirty_scopes")
        published = self.published()
        self.night(**rows)
        self.assertEqual(self.published(), published)


    # The clock of the file steps back once, from 49 to 45: two shots before the break, two after it (PN-182).
    BY_ORDER = [("m1", 1, 47, 10, H, "h1", MISS), ("m1", 2, 49, 0, A, "a1", SAVED), ("m1", 3, 45, 30, H, "h2", MISS), ("m1", 4, 47, 0, A, "a2", MISS),
                ("m1", 5, 70, 0, H, "h1", MISS)]
    HALVES = {1: "first_half", 2: "first_half", 3: "second_half", 4: "second_half", 5: "second_half"}

    def test_the_halves_told_by_the_order_of_the_file(self):
        """N18: without a raw file they were lost and found again, and the match published twice, every night."""
        bare = tuple(k for k in FILES if k != "shots")
        self.night(bare, shots=[r for r in self.BY_ORDER if r[1] > 4])
        published = self.published()
        self.night(bare, shots=self.BY_ORDER)
        self.assertEqual({k: half for k, (_no, half) in self.shots(self.m1).items()}, self.HALVES)
        self.assertEqual((self.published() - published)[("match", self.m1)], 1)
        self.db.execute("DELETE FROM ops.dirty_scopes")
        rows, published = self.rows(self.m1), self.published()
        self.night(bare, shots=self.BY_ORDER)
        self.assertEqual(self.rows(self.m1), rows)
        self.assertEqual(self.published(), published)
        self.assertEqual(self.queued(), set())

    def test_the_loader_and_the_whole_file_tell_the_same_halves(self):
        """N18: the loader against `settle_shots_by_order` alone, which stays the rule for the older matches."""
        from vega.panna import ingest
        from vega.panna.halves import settle_shots_by_order
        from test_panna_halves_e2e import shots_file

        def swap(rows, i, j):
            rows = list(rows)
            rows[i], rows[j] = rows[j], rows[i]
            return rows

        first = self.BY_ORDER
        cases = {"one step": first, "two steps": [*first, ("m1", 6, 46, 0, H, "h1", MISS)], "no step": sorted(first, key=lambda r: r[2:4]),
                 "one id twice": [*first, ("m1", 3, 48, 0, H, "h2", MISS)], "no id": [(*r[:1], None, *r[2:]) if r[1] in (2, 3) else r for r in first],
                 "a goal": swap([(*r[:6], GOAL) if r[1] == 4 else r for r in first], 0, 1), "at the edges": [("m1", 7, 57, 59, H, "h1", MISS), *first, ("m1", 8, 58, 0, H, "h1", MISS)]}
        self.night(("raw", "shots"))
        for attested in (False, True):
            if attested:  # the archive says what it says: the rule leaves such a match alone
                self.db.execute("SET session_replication_role = replica")  # its own checks are another suite's
                self.db.execute("""INSERT INTO core.archive_match_attestations(season_id, match_id, canonical_key, canonical_date, authority_key, proof_sha256, proof)
                                   VALUES (2026, %s, 'r:x', current_date, 'x', repeat('0', 64), '{}')""", (self.m1,))
                self.db.execute("SET session_replication_role = DEFAULT")
            for name, rows in cases.items():
                with self.subTest(name, attested=attested):
                    path, told = shots_file(self.dir / "order.parquet", rows), []
                    for alone in (True, False):
                        self.db.execute("DELETE FROM core.shots")
                        with mock.patch.object(ingest, "order_halves", (lambda clocks: {}) if alone else ingest.order_halves):
                            ingest.load_shot_events(self.db, path)
                        found = settle_shots_by_order(self.db, path)
                        told.append(self.facts(self.m1)["shots"])
                    self.assertEqual(told[0], told[1])
                    self.assertEqual(found, {"matches": 0, "shots": 0})

    def extra_time(self):
        """m1 goes to extra time, which its goals say; m2 is another match of the edition, between two other clubs."""
        for k in ("ot_c", "ot_d"):
            self.team[k] = self.db.execute("INSERT INTO core.teams(name, country_code) VALUES (%s, 'FRA') RETURNING id", (k,)).fetchone()[0]
            self.key("team", k, self.team[k])
        self.db.execute("UPDATE core.matches SET home_team_id = %s, away_team_id = %s WHERE id = %s", (self.team["ot_c"], self.team["ot_d"], self.m2))
        self.db.execute("UPDATE core.competitions SET kind = 'cup'")
        goals = [("m1", 20, H, "h1"), ("m1", 80, A, "a1"), ("m1", 105, H, "h2")]
        return {"events": [*((m, "goal", at, 0, t, p, None) for m, at, t, p in goals), ("m1", "yellow_card", 118, 0, H, "h3", None),
                           ("m2", "goal", 20, 0, "ot_c", "h1", None), ("m2", "goal", 30, 0, "ot_c", "h2", None)],
                "shots": [*((m, n, at, 0, t, p, GOAL) for n, (m, at, t, p) in enumerate(goals, 1)), ("m2", 1, 20, 0, "ot_c", "h1", GOAL)],
                "figures": [("m1", H, "h1", 1, 0), ("m1", H, "h2", 1, 0), ("m1", A, "a1", 1, 0), ("m2", "ot_d", "a2", 0, 0)]}

    def test_the_calculator_and_a_loader_never_block_each_other(self):
        """N19: the calculator clears its queue, then publishes; a loader that published between two queues held what it waits for."""
        from vega import calculator, models
        from vega.panna import ingest
        from vega.panna.extra_time import settle_scores
        from test_panna_halves_e2e import events_file, shots_file

        files = self.extra_time()
        teams = (self.team["ot_c"], self.team["ot_d"])
        loaders = {
            "events": lambda db: ingest.load_events(db, events_file(self.dir / "events.parquet", files["events"])),
            "shots": lambda db: ingest.load_shot_events(db, shots_file(self.dir / "shots.parquet", files["shots"])),
            "scores": lambda db: settle_scores(db, {(2026, self.m1), (2026, self.m2)}),
        }
        for name, load in loaders.items():
            with self.subTest(name):
                self.night(but=tuple(k for k in FILES if k != "events"), events=files["events"])
                self.night(but=tuple(k for k in FILES if k != "shots"), shots=files["shots"])
                # What is left to say: the score after extra time, and something of m2.
                self.db.execute("""UPDATE core.matches SET home_score = 1, away_score = 1, home_score_90 = NULL, away_score_90 = NULL, home_score_et = NULL,
                                   away_score_et = NULL WHERE id = %s""", (self.m1,))
                self.db.execute("UPDATE core.shots SET xg = 0.9, is_own_goal = %s WHERE match_id = %s", (name == "scores", self.m2))
                if name == "events":
                    self.db.execute("DELETE FROM core.match_events WHERE match_id = %s AND minute = 30", (self.m2,))
                self.db.execute("DELETE FROM ops.dirty_scopes")
                self.db.execute("INSERT INTO ops.dirty_scopes(scope_kind, team_id, competition_season_id) SELECT 'team_season', t, %s FROM unnest(%s::integer[]) t",
                                (self.ed, list(teams)))
                other = psycopg.connect(DSN, autocommit=True)
                self.addCleanup(other.close)
                other.execute("SET deadlock_timeout = '50ms'")  # it looks once, too early: the calculator would be the victim
                raised = []

                def work():
                    try:
                        load(other)
                    except Exception as error:  # noqa: BLE001 - said by the test itself
                        raised.append(error)

                night = threading.Thread(target=work)

                def cleared(conn, cs):  # the calculator has cleared its queue and has not published yet
                    night.start()
                    for _ in range(200):
                        time.sleep(0.05)
                        if self.db.execute("SELECT cardinality(pg_blocking_pids(%s)) > 0", (other.info.backend_pid,)).fetchone()[0]:
                            return time.sleep(0.2)
                    self.fail("the loader did not wait for the queue")

                published = self.published()
                try:
                    with mock.patch.object(calculator, "refresh_competition_season"), mock.patch.object(models, "mark_cohorts", cleared), \
                            mock.patch.object(calculator.dated_players, "drain"), mock.patch.object(calculator.opta_pass_links, "drain"):
                        self.assertEqual(calculator.process_dirty(self.db), 2)
                finally:
                    if night.ident is not None:
                        night.join(30)
                self.assertIsNotNone(night.ident, "the calculator did not start the loader")
                self.assertFalse(night.is_alive(), "the loader did not finish within 30 seconds")
                self.assertEqual(raised, [])
                self.assertEqual(self.db.execute("SELECT home_score_et, away_score_et FROM core.matches WHERE id = %s", (self.m1,)).fetchone(), (2, 1))
                moved = self.published() - published
                self.assertEqual({k: moved[k] for k in (("match", self.m1), ("match", self.m2), ("home", 1))},
                                 {("match", self.m1): 1, ("match", self.m2): 1, ("home", 1): 1})
                self.assertEqual(self.queued(), set(self.team.values()))

    def test_a_transaction_publishes_once(self):
        """N19, for every loader: a second publication in one transaction asks for the queue with the versions in hand."""
        from vega.panna import ingest

        files, whole, seen = self.extra_time(), ingest._bump_matches_tx, []

        def bump(conn, *a, **how):
            seen.append(conn.execute("SELECT txid_current()").fetchone()[0])
            return whole(conn, *a, **how)

        with mock.patch.object(ingest, "_bump_matches_tx", bump):
            self.night(but=("events", "raw", "lineups", "xmetrics"), **{k: v for k, v in files.items() if k != "events"})
            self.night(**files)
            self.night(**{**files, "shots": [(*r, "OpenPlay", True) if r[2] == 105 else r for r in files["shots"]]})
        self.assertGreater(len(seen), 5)
        self.assertEqual([tx for tx, n in Counter(seen).items() if n > 1], [])

    def test_a_settled_match_costs_its_key_not_its_rows(self):
        """N20: hundreds of rows of a settled match before those of the recent ones, one of which moved."""
        from vega.panna import ingest

        old, whole, read = self.match("old", days=100), ingest.safe_str, Counter()
        theirs = {k: [("old", *r[1:]) for r in v if r[0] == "m1"] for k, v in FILES.items()}
        for _ in range(2):  # the first pass of a file is always whole
            self.night(**{k: theirs[k] + v for k, v in FILES.items()})
        moved = {**FILES, "raw": changed(RAW, ("m2", 9), ("m2", 9, CARD, 1, 31, 0, A, "a1")),
                 "xmetrics": changed(XMETRICS, ("m2", H, "h2"), ("m2", H, "h2", 0.75, None))}
        rows = self.rows(old, but=("player_match_stats",))

        def count(value):
            read[value] += 1
            return whole(value)

        with mock.patch.object(ingest, "safe_str", count):
            self.night(**{k: theirs[k] * 100 + v for k, v in moved.items()})
        self.assertEqual(self.rows(old, but=("player_match_stats",)), rows)
        self.assertEqual(self.db.execute(
            """SELECT (SELECT minute FROM core.match_actions WHERE season_id = 2026 AND match_id = %(m)s AND event_id = 9),
                      (SELECT xg::text FROM core.opta_player_xmetrics WHERE season_id = 2026 AND match_id = %(m)s AND player_id = %(p)s)""",
            {"m": self.m2, "p": self.player["h2"]}).fetchone(), (31, "0.75"))
        self.assertLess(read["old"], 40)

    def test_the_unknown_players_of_the_figures(self):
        """N20: those of the matches to load, at a club of ours, and no other."""
        from vega.panna import ingest

        lines = [("old", H, "seen"), ("old", H, "new0")] * 100 + [("m1", H, "new1"), ("m1", "?", "new2"), ("m2", A, "new3"), ("m1", H, "seen"), (None, H, "new4")]
        path, whole, read = self.dir / "figures.parquet", ingest.safe_str, Counter()
        pq.write_table(pa.table({k: pa.array(v, pa.string()) for k, v in zip(("match_id", "team_id", "player_id"), zip(*lines))}), path)

        def count(value):
            read[value] += 1
            return whole(value)

        self.db.execute("SELECT set_config('vega.native_identity_batch', gen_random_uuid()::text, false)")
        with mock.patch.object(ingest, "safe_str", count):
            ingest._record_stats_candidates(self.db, pq.ParquetFile(path), {"m1": (1, 2026), "m2": (2, 2026)}, {H: 1, A: 2}, {"seen": 1})
        self.assertEqual(self.db.execute("SELECT provider_key, reason FROM ops.native_identity_candidates ORDER BY 1").fetchall(),
                         [("new1", "unconfirmed_lineup"), ("new3", "unconfirmed_lineup")])
        self.assertLess(sum(read.values()), 40)


@unittest.skipUnless(pq, "pyarrow not installed")
class FilterBeforeConversionTest(unittest.TestCase):
    def test_the_same_rows_in_the_same_order(self):
        """N15."""
        from vega.panna.ingest import _match_keys, _only_matches, safe_str

        keys = ["m2", None, "m1", " m1 ", "", "other", "m2", "nan"]
        wanted = {"m1", "m2"}
        for kind in (pa.string(), pa.large_string(), pa.dictionary(pa.int32(), pa.string())):
            with self.subTest(str(kind)):
                batch = pa.record_batch({"match_id": pa.array(keys, pa.string()).cast(kind), "n": pa.array(range(len(keys)))})
                kept = _only_matches(batch, wanted.__contains__)
                self.assertEqual(kept.column("n").to_pylist(), [i for i, k in enumerate(keys) if safe_str(k) in wanted])
                self.assertEqual(kept.schema, batch.schema)
                self.assertEqual(_only_matches(batch, lambda key: False).num_rows, 0)
                self.assertEqual({safe_str(key) for key in _match_keys(batch)}, {safe_str(key) for key in keys})
                self.assertLess(len(_match_keys(batch)), len(keys))


if __name__ == "__main__":
    unittest.main()
