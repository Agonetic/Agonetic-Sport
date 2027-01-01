"""The players' pages kept ready (vega/player_pages.py, migration 316; docs/audits/2026-12-30/FAILURE_MODES_PLAYER_PAGE.md): when the
calculator asks the read API, for whom, and what a failure costs. What the API answers, and what these statements do on a base, is
backend/api/test/player-pages.test.mjs's."""
import gzip
import io
import os
import re
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vega import player_pages, worker
from vega.sources import SourceError

ROUTE = (ROOT / "api/src/routes/player-page.mjs").read_text()


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Base:
    """The base as the keeper's statements see it: the players by rank, their marks, the pages held."""

    def __init__(self, count):
        self.order = list(range(1, count + 1))
        self.marks = {ident: "a" * 32 for ident in self.order}
        self.started = {2025, 2026}  # the seasons whose competitions have players
        self.pages = {}  # (season, player): (his marks when read, its form)
        self.moved, self.turns = set(), []  # the pages known to have moved; the turns of comparisons, by the second they began
        self.compared = self.pruned = 0

    def night(self):
        self.marks = {ident: f"{hash(mark) & 0xFFFFFFFF:032x}" for ident, mark in self.marks.items()}

    def ready(self, season=2026):
        return sum(self.pages.get((season, ident), ("",))[0] == mark for ident, mark in self.marks.items())

    def patched(self):
        def compare(conn, season, ids):
            self.compared += len(ids)
            self.moved |= {(season, i) for i in ids if (season, i) in self.pages and self.pages[season, i][0] != self.marks[i]}
            return self.compared

        def due(conn, season, form, ids):
            return [i for i in ids if self.pages.get((season, i), ("", ""))[1] != form or (season, i) in self.moved]

        def write(conn, season, ident, marked, answer):
            self.pages[season, ident] = (marked[1], answer["form"])
            self.moved.discard((season, ident))

        def prune(conn, season, ids):
            self.pruned += 1

        return patch.multiple(player_pages, compare=compare, turned=lambda conn, began: self.turns.append(began), due=due, write=write, prune=prune, players=lambda conn, season: list(self.order) if season in self.started else [],
                              mark=lambda conn, season, ident: (f"p_v{ident:07d}", self.marks[ident]) if ident in self.marks else None)


class KeeperTest(unittest.TestCase):
    day = datetime(2026, 12, 30, tzinfo=timezone.utc)

    def run_for(self, base, get, seconds, on=False):
        """Every second, what the keeper did: [(second, outcome)]; `get(player)` answers for the API; `on`: the same keeper goes on."""
        if not on:
            self.clock = Clock()
            self.keeper = player_pages.Keeper(None, "https://api.test", "k", clock=self.clock, today=lambda: self.day)
        clock, asked, seen = self.clock, [], []
        began = clock.now

        def fetch(url, headers, max_bytes):
            self.assertEqual(headers, {"X-Vega-Ops-Key": "k"})
            found = re.fullmatch(r"https://api\.test/api/ops/player-pages/p_v(\d{7})\?season=(\d{4})%2F(\d{4})", url)
            self.assertEqual(int(found[3]), int(found[2]) + 1)
            asked.append((clock.now - began, int(found[1])))
            return get(int(found[1]))

        self.keeper.get = fetch
        with base.patched():
            while clock.now - began < seconds:
                try:
                    done = self.keeper.step(None)
                except SourceError as error:
                    done = str(error)
                if done:
                    seen.append((clock.now - began, done))
                clock.now += 1
        return seen, asked

    @staticmethod
    def page(ident=0, form="1"):
        return {"form": form, "at": "2026-12-30T02:00:00.000Z", "digest": "d" * 64, "body": "{}"}

    def test_PK_E1_every_missing_page_is_made_one_every_two_seconds_the_best_ranked_first(self):
        base = Base(1000)
        seen, asked = self.run_for(base, self.page, 2100)
        self.assertEqual({done for _, done in seen}, {"written"})
        self.assertEqual(list(dict.fromkeys(ident for _, ident in asked)), base.order)
        self.assertLessEqual(len(asked), 1001, "the first one twice at most: he told the API's shape")
        self.assertGreaterEqual(min(b[0] - a[0] for a, b in zip(asked, asked[1:])), player_pages.NEXT_SECONDS)
        self.assertEqual(base.ready(), 1000)

    def test_PK_E2_the_night_s_levels_move_everyone_in_the_middle_of_a_turn_the_best_ranked_come_first_again(self):
        base = Base(3000)
        self.run_for(base, self.page, 3000)
        base.night()
        _, asked = self.run_for(base, self.page, 1300, on=True)
        first = next(at for at, ident in asked if ident == 1)
        self.assertLessEqual(first, 90)
        self.run_for(base, self.page, 6000, on=True)
        self.assertEqual(base.ready(), 3000)

    def test_PK_E3_a_player_whose_match_is_over_is_ready_again_within_some_minutes_and_nobody_else_is_asked(self):
        base = Base(3000)
        self.run_for(base, self.page, 6500)
        self.assertEqual(base.ready(), 3000)
        self.keeper.listed = self.clock.now
        for ident in (5, 1500, 2999):
            base.marks[ident] = "b" * 32
        _, asked = self.run_for(base, self.page, 400, on=True)
        self.assertEqual(sorted({ident for _, ident in asked} - {1}), [5, 1500, 2999])
        self.assertEqual(base.ready(), 3000)

    def test_PK_E4_with_nothing_due_the_marks_are_compared_in_turns_and_the_api_is_asked_once_an_hour(self):
        base = Base(6000)
        self.run_for(base, self.page, 13_000)
        self.assertEqual(base.ready(), 6000)
        before, pruned = base.compared, base.pruned
        _, asked = self.run_for(base, self.page, 7200, on=True)
        self.assertLessEqual(len(asked), 3)
        # Half a millisecond each: under one hundredth of a processor.
        self.assertLessEqual((base.compared - before) / 7200, 20)
        self.assertGreater(base.pruned, pruned)
        # And learns there that the API's shape is another: every page is made again, from the first.
        _, asked = self.run_for(base, lambda ident: self.page(form="2"), 3600 + 13_000, on=True)
        self.assertEqual({form for _, form in base.pages.values()}, {"2"})

    def test_PK_E5_an_api_that_fails_is_asked_less_and_less_far_from_the_alarm(self):
        def down(ident):
            raise SourceError("HTTP_503")

        base = Base(200)
        _, asked = self.run_for(base, down, 20_000)
        times = [at for at, _ in asked]
        # Each 503 is one of the 25 that raise the alarm on the read API over 15 minutes (alerts.yaml).
        self.assertLessEqual(max(sum(start <= at < start + 900 for at in times) for start in range(0, 19_000, 10)), 4)
        self.assertEqual(max(b - a for a, b in zip(times, times[1:])), player_pages.MAX_PAUSE_SECONDS)
        # It answers again: within half an hour every page is on its way, the first ones refused included.
        self.run_for(base, self.page, 1800 + 600 + 3 * 200, on=True)
        self.assertEqual(base.ready(), 200)

    def test_PK_E6_a_player_who_cannot_be_kept_takes_nothing_from_the_others(self):
        def get(ident):
            if ident == 1:
                raise SourceError("HTTP_404")
            if ident == 2:
                return {name: value for name, value in self.page().items() if name not in ("digest", "body")}
            if ident == 3:
                raise SourceError("HTTP_503")
            return self.page()

        base = Base(50)
        seen, asked = self.run_for(base, get, 3500)
        self.assertEqual(base.ready(), 47)
        # The first one twice: until the API has answered once, its 404 says nothing about him (PK-E14).
        self.assertEqual({who: sum(ident == who for _, ident in asked) for who in (1, 2)}, {1: 2, 2: 1})
        self.assertLessEqual(sum(ident == 3 for _, ident in asked), 6)
        self.assertEqual({done for _, done in seen}, {"written", "aside", "HTTP_404", "HTTP_503"})

    def test_PK_E7_an_answer_that_cannot_be_written_is_left_aside_too(self):
        base, clock, asked = Base(2), Clock(), []
        with base.patched():
            write = player_pages.write

        def refuse(conn, season, ident, marked, answer):
            if ident == 2:
                raise SourceError("base")
            write(conn, season, ident, marked, answer)

        keeper = player_pages.Keeper(lambda url, **kw: asked.append(url.partition("?")[0][-1]) or self.page(), "https://api.test", "k", clock=clock, today=lambda: self.day)
        with base.patched(), patch.object(player_pages, "write", refuse):
            for _ in range(550):
                try:
                    keeper.step(None)
                except SourceError:
                    pass
                clock.now += 1
        self.assertEqual((asked.count("2"), list(base.pages)), (1, [(2026, 1)]))

    def test_PK_E8_in_july_the_season_that_starts_is_the_one_kept(self):
        base = Base(3)
        self.run_for(base, self.page, 60)
        self.assertEqual({season for season, _ in base.pages}, {2026})
        self.day = datetime(2027, 7, 1, tzinfo=timezone.utc)
        self.run_for(base, self.page, 4000, on=True)
        self.assertEqual({season for season, _ in base.pages}, {2026}, "none of its competitions has started: the site shows the one before")
        base.started.add(2027)
        self.run_for(base, self.page, 4000, on=True)
        self.assertEqual(base.ready(2027), 3)

    def test_PK_E14_a_worker_ahead_of_the_api_sets_nobody_aside_for_an_hour(self):
        base, seconds = Base(100), 400

        def get(ident):
            if self.clock.now - 1000 < seconds:
                raise SourceError("HTTP_404")
            return self.page()

        _, asked = self.run_for(base, get, 1800)
        self.assertLessEqual(sum(at < seconds for at, _ in asked), 3)
        self.assertEqual(base.ready(), 100)

    def test_PK_E15_a_match_day_the_best_ranked_are_ready_again_within_some_minutes(self):
        base = Base(3000)
        self.run_for(base, self.page, 6500)
        self.keeper.listed = self.clock.now
        # Forty matches change together, then a best ranked player's: his turn of comparison, then the end of a short queue.
        for ident in range(301, 1501):
            base.marks[ident] = "b" * 32
        self.run_for(base, self.page, 700, on=True)
        base.marks[7] = "c" * 32
        _, asked = self.run_for(base, self.page, 300, on=True)
        self.assertIn(7, [ident for _, ident in asked])
        self.run_for(base, self.page, 2400, on=True)
        self.assertEqual(base.ready(), 3000)


class WriteTest(unittest.TestCase):
    def test_PK_E9_the_marks_are_those_read_before_the_page_and_the_body_is_the_api_s(self):
        rows = []

        class Conn:
            def transaction(self):
                return io.StringIO()

            def execute(self, sql, args=None):
                rows.append(args)
                return type("Cursor", (), {"rowcount": 1})()

        body = '{"data":{"parts":{"é":1}}}'
        self.assertTrue(player_pages.write(Conn(), 2026, 7, ("p_v0000007", "b" * 32), {**KeeperTest.page(), "body": body}))
        row = rows[-1]
        self.assertEqual((row["season"], row["ident"], row["key"], row["marks"]), (2026, 7, "p_v0000007", "b" * 32))
        self.assertEqual(gzip.decompress(row["body"]).decode(), body)

    def test_PK_E10_a_page_is_renewed_a_day_before_the_api_stops_serving_it(self):
        kept = int(re.search(r"KEPT_MAX_HOURS = (\d+)", ROUTE).group(1))
        renewed = int(re.fullmatch(r"(\d+) hours", player_pages.RENEW).group(1))
        self.assertGreaterEqual(kept, renewed + 24)


class WorkerTest(unittest.TestCase):
    def held(self):
        held = worker.Worker.__new__(worker.Worker)
        held._calc_conn, held._player_pages = None, None
        held._calc_conn = type("C", (), {"closed": False})()
        return held

    def test_PK_E11_off_without_its_settings(self):
        for origin, key in (("", ""), ("https://api.test", ""), ("", "k"), ("http://api.test", "k")):
            with self.subTest(origin=origin, key=key), patch.dict(os.environ, {"V2_READ_API_ORIGIN": origin, "V2_OPS_KEY": key}):
                held, out, base = self.held(), io.StringIO(), Base(1)
                with patch("vega.player_pages.json_getter", return_value=lambda *a, **kw: self.fail("asked")), base.patched(), redirect_stdout(out):
                    held.player_pages()
                self.assertEqual((base.compared, out.getvalue()), (0, ""))

    def test_PK_E12_a_failure_is_one_line_without_the_key(self):
        def get(url, headers, max_bytes):
            raise SourceError("HTTP_503")

        out, held = io.StringIO(), self.held()
        with patch.dict(os.environ, {"V2_READ_API_ORIGIN": "https://api.test", "V2_OPS_KEY": "secret-key"}), \
             patch("vega.player_pages.json_getter", return_value=get), Base(1).patched(), redirect_stdout(out):
            held.player_pages()
        self.assertIn("player pages error=HTTP_503", out.getvalue())
        self.assertNotIn("secret-key", out.getvalue())

    def test_PK_E13_the_calculator_asks_between_two_of_its_passes(self):
        now, order = [0.0], []
        fake = type("W", (), {
            "calc_conn": type("C", (), {"closed": False})(), "calculate": lambda self, **kw: order.append("calculate") or 0,
            "player_pages": lambda self: order.append("page"),
        })()
        worker.calc_loop(fake, stop=lambda: now[0] > 15, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
        self.assertEqual(order[:3], ["page", "calculate", "page"])


if __name__ == "__main__":
    unittest.main()
