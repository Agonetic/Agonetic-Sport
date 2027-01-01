"""The finished matches' pages kept ready (vega/match_pages.py, migration 302; docs/audits/2026-12-29/FAILURE_MODES_MATCH_PAGE.md,
section E): when the calculator asks the read API, for which match, and what a failure costs. What the API answers, and what
these statements do on a base, is backend/api/test/match-pages.test.mjs's."""
import gzip
import io
import os
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vega import match_pages, worker
from vega.sources import SourceError

ROUTE = (ROOT / "api/src/routes/match-page.mjs").read_text()


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Base:
    """The base as the keeper's statements see it: each match's marks, the pages held."""

    def __init__(self, matches):
        self.marks = {ident: (f"m_v{ident:07d}", 1, 1, "a" * 32) for ident in matches}
        self.pages = {}  # match: (its marks when read, its form)
        self.changed = []
        self.looks = self.pruned = 0

    def patched(self):
        def due(conn, form, aside=(), limit=match_pages.DUE):
            self.looks += 1
            late = [i for i in sorted(self.marks, reverse=True) if i not in aside and self.pages.get(i) != (self.marks[i], form)]
            return late[:limit]

        def moved(conn, after=0, limit=match_pages.STAMPED):
            return [i for i in self.changed], 0

        def write(conn, ident, mark, answer):
            self.pages[ident] = (mark, answer["form"])
            if ident in self.changed:
                self.changed.remove(ident)
            return True

        def prune(conn):
            self.pruned += 1

        return patch.multiple(match_pages, due=due, moved=moved, write=write, prune=prune,
                              stamps=lambda conn, ids: {i: self.marks[i] for i in ids if i in self.marks})

    def execute(self, sql, args=None):
        aside = args[0] if args else ()
        last = [(i, page) for i, page in self.pages.items() if i not in aside][-1:]
        return type("Cursor", (), {"fetchone": lambda _: (last[0][0], last[0][1][1]) if last else None})()


class KeeperTest(unittest.TestCase):
    def run_for(self, base, get, seconds, keeper=None, clock=None):
        """Every second, what the keeper did: [(second, outcome)]; `get(match)` answers for the API."""
        clock = clock or Clock()
        self.clock, asked = clock, []

        def fetch(url, headers, max_bytes):
            self.assertEqual(headers, {"X-Vega-Ops-Key": "k"})
            ident = int(url.removeprefix("https://api.test/api/ops/match-pages/m_v"))
            asked.append((clock.now - began, ident))
            return get(ident)

        began, seen = clock.now, []
        self.keeper = keeper or match_pages.Keeper(None, "https://api.test", "k", clock=clock)
        self.keeper.get = fetch
        with base.patched():
            while clock.now - began < seconds:
                try:
                    done = self.keeper.step(base)
                except SourceError as error:
                    done = str(error)
                if done:
                    seen.append((clock.now - began, done))
                clock.now += 1
        return seen, asked

    @staticmethod
    def page(ident=0, form="1"):
        return {"form": form, "at": "2026-12-29T02:00:00.000Z", "digest": "d" * 64, "body": "{}"}

    def test_MK_E1_every_missing_page_is_made_one_every_two_seconds_the_latest_match_first(self):
        base = Base(range(1, 101))
        seen, asked = self.run_for(base, self.page, 260)
        self.assertEqual({done for _, done in seen}, {"written"})
        self.assertEqual([ident for _, ident in asked], list(range(100, 0, -1)))
        self.assertGreaterEqual(min(b[0] - a[0] for a, b in zip(asked, asked[1:])), match_pages.NEXT_SECONDS)
        self.assertEqual(len(base.pages), 100)

    def test_MK_E2_a_match_that_ends_or_changes_comes_before_the_rest_of_a_long_queue(self):
        base = Base(range(1, 1001))
        self.run_for(base, self.page, 300)
        keeper, clock = self.keeper, self.clock
        base.marks[2000] = ("m_v0002000", 1, 1, "a" * 32)
        base.changed = [990]
        _, asked = self.run_for(base, self.page, 130, keeper, clock)
        self.assertLessEqual(next(at for at, ident in asked if ident == 2000), match_pages.LOOK_SECONDS + 2)
        self.assertLessEqual(next(at for at, ident in asked if ident == 990), match_pages.LOOK_SECONDS + 25)
        self.assertEqual(sum(ident == 990 for _, ident in asked), 1)

    def test_MK_E3_with_nothing_due_the_api_is_asked_once_in_ten_minutes(self):
        base = Base([1, 2])
        self.run_for(base, self.page, 60)
        looks = base.looks
        _, asked = self.run_for(base, self.page, 3600, self.keeper, self.clock)
        self.assertLessEqual(len(asked), 6)
        self.assertLessEqual(base.looks - looks, 61)
        # And learns there that the API's shape is another: every page is made again.
        _, asked = self.run_for(base, lambda ident: self.page(form="2"), 700, self.keeper, self.clock)
        self.assertEqual({form for _, form in base.pages.values()}, {"2"})

    def test_MK_E4_a_match_whose_data_arrive_is_asked_less_and_less_until_they_do(self):
        base = Base([1])
        waiting = {"form": "1", "at": "2026-12-29T02:00:00.000Z"}
        seen, asked = self.run_for(base, lambda ident: waiting, 7200)
        self.assertEqual({done for _, done in seen}, {"waiting"})
        self.assertLessEqual(len(asked), 4, "10, 20, 40, 80 minutes")
        base.marks[1] = ("m_v0000001", 2, 1, "a" * 32)
        seen, _ = self.run_for(base, self.page, 61, self.keeper, self.clock)
        self.assertEqual([done for _, done in seen], ["written"], "its data arrived: within a minute")

    def test_an_idle_probe_honours_the_retry_deadline_on_a_saved_page(self):
        base = Base([1])
        base.pages[1] = (base.marks[1], "1")
        _, asked = self.run_for(base, lambda ident: {"form": "1"}, 3600)
        self.assertEqual(len(asked), 3)
        self.assertGreaterEqual(asked[2][0] - asked[1][0], 2 * match_pages.ASIDE_SECONDS)

    def test_a_probe_can_use_another_page_while_the_latest_waits(self):
        base = Base([1, 2])
        base.pages = {i: (base.marks[i], "1") for i in (1, 2)}
        clock = Clock()
        keeper = match_pages.Keeper(None, "https://api.test", "k", clock=clock)
        keeper._leave(2, base.marks[2], clock())
        _, asked = self.run_for(base, self.page, 10, keeper, clock)
        self.assertEqual(asked, [(0, 1)])

    def test_a_write_superseded_in_flight_is_not_a_successful_refresh(self):
        base = Base([1])
        keeper = match_pages.Keeper(lambda *a, **k: self.page(), "https://api.test", "k")
        with base.patched(), patch.object(match_pages, "write", return_value=False) as save:
            outcome = keeper.step(base)
        save.assert_called_once()
        self.assertIsNone(outcome)
        self.assertFalse(keeper.aside)

    def test_MK_E5_an_api_that_fails_is_asked_less_and_less_far_from_the_alarm(self):
        def down(ident):
            raise SourceError("HTTP_503")

        base = Base(range(1, 200))
        seen, asked = self.run_for(base, down, 20_000)
        times = [at for at, _ in asked]
        # Each 503 is one of the 25 that raise the alarm on the read API over 15 minutes (alerts.yaml).
        self.assertLessEqual(max(sum(start <= at < start + 900 for at in times) for start in range(0, 19_000, 10)), 4)
        self.assertEqual(max(b - a for a, b in zip(times, times[1:])), match_pages.MAX_PAUSE_SECONDS)
        # It answers again: within half an hour every page is on its way, the first ones refused included.
        self.run_for(base, self.page, 1800 + 3 * 200, self.keeper, self.clock)
        self.assertEqual(len(base.pages), 199)

    def test_MK_E6_one_match_that_always_fails_takes_nothing_from_the_others(self):
        def get(ident):
            if ident == 50:
                raise SourceError("HTTP_503")
            return self.page()

        base = Base(range(1, 51))
        _, asked = self.run_for(base, get, 7200)
        self.assertEqual(len(base.pages), 49)
        self.assertLessEqual(sum(ident == 50 for _, ident in asked), 4)

    def test_MK_E7_an_answer_that_cannot_be_written_is_left_aside_too(self):
        base = Base([1, 2])
        with base.patched():
            write = match_pages.write

        def refuse(conn, ident, mark, answer):
            if ident == 2:
                raise SourceError("base")
            return write(conn, ident, mark, answer)

        clock, asked = Clock(), []
        keeper = match_pages.Keeper(lambda url, **kw: asked.append(url[-1]) or self.page(), "https://api.test", "k", clock=clock)
        with base.patched(), patch.object(match_pages, "write", refuse):
            for _ in range(500):
                try:
                    keeper.step(base)
                except SourceError:
                    pass
                clock.now += 1
        self.assertEqual((asked.count("2"), list(base.pages)), (1, [1]))


class WriteTest(unittest.TestCase):
    def test_MK_E8_the_marks_are_those_read_before_the_page_and_the_body_is_the_api_s(self):
        rows = []

        class Conn:
            def transaction(self):
                return io.StringIO()

            def execute(self, sql, args=None):
                rows.append(args)
                return type("Cursor", (), {"rowcount": 1})()

        body = '{"data":{"parts":{"é":1}}}'
        self.assertTrue(match_pages.write(Conn(), 7, ("m_v0000007", 3, 9, "b" * 32), {**KeeperTest.page(), "body": body}))
        row = rows[-1]
        self.assertEqual((row["ident"], row["key"], row["revision"], row["version"], row["stamp"]), (7, "m_v0000007", 3, 9, "b" * 32))
        self.assertEqual(gzip.decompress(row["body"]).decode(), body)

    def test_MK_E9_a_page_is_renewed_before_the_api_stops_serving_it(self):
        kept = int(re.search(r"KEPT_MAX_DAYS = (\d+)", ROUTE).group(1))
        renewed = int(re.search(r"interval '(\d+) days'\)$", match_pages.RENEW).group(1))
        self.assertGreaterEqual(kept, renewed + 14, "two weeks of a calculator that does not run")


class WorkerTest(unittest.TestCase):
    def held(self):
        held = worker.Worker.__new__(worker.Worker)
        held._calc_conn, held._match_pages = Base([1]), None
        return held

    def test_MK_E10_off_without_its_settings(self):
        for origin, key in (("", ""), ("https://api.test", ""), ("", "k"), ("http://api.test", "k")):
            with self.subTest(origin=origin, key=key), patch.dict(os.environ, {"V2_READ_API_ORIGIN": origin, "V2_OPS_KEY": key}):
                held, out = self.held(), io.StringIO()
                with patch("vega.match_pages.json_getter", return_value=lambda *a, **kw: self.fail("asked")), redirect_stdout(out):
                    held.match_pages()
                self.assertEqual((held._calc_conn.looks, out.getvalue()), (0, ""))

    def test_MK_E11_a_failure_is_one_line_without_the_key(self):
        def get(url, headers, max_bytes):
            raise SourceError("HTTP_503")

        out, held = io.StringIO(), self.held()
        with patch.dict(os.environ, {"V2_READ_API_ORIGIN": "https://api.test", "V2_OPS_KEY": "secret-key"}), \
             patch("vega.match_pages.json_getter", return_value=get), held._calc_conn.patched(), redirect_stdout(out):
            held.match_pages()
        self.assertIn("match pages error=HTTP_503", out.getvalue())
        self.assertNotIn("secret-key", out.getvalue())

    def test_MK_E12_the_calculator_asks_between_two_of_its_passes(self):
        now, order = [0.0], []
        fake = type("W", (), {
            "calc_conn": type("C", (), {"closed": False})(), "calculate": lambda self, **kw: order.append("calculate") or 0,
            "match_pages": lambda self: order.append("page"),
        })()
        worker.calc_loop(fake, stop=lambda: now[0] > 15, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
        self.assertEqual(order[:3], ["page", "calculate", "page"])


if __name__ == "__main__":
    unittest.main()
