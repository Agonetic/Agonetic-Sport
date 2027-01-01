"""The clubs' seasons and the players' comparison groups kept ready (vega/kept_reads.py, migration 372;
docs/audits/2027-01-01/FAILURE_MODES_KEPT_READS.md): when the calculator asks the read API, for what, and what a failure costs. What the
API answers, and what these statements do on a base, is backend/api/test/kept-reads.test.mjs's."""
import gzip
import io
import os
import re
import sys
import unittest
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vega import kept_reads, player_pages, worker
from vega.sources import SourceError

ROUTE = (ROOT / "api/src/routes/kept-reads.mjs").read_text()
HOURS = {"club": 6 * 3600, "peers": 3 * 3600}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Api:
    """The read API: what there is to keep, the clubs first, and each answer."""

    def __init__(self, clubs, lists):
        self.form, self.asked = "1", []
        self.reads = [{"key": f"c{n}", "kind": "club", "club": f"t_{n}"} for n in range(clubs)] + [{"key": f"l{n}", "kind": "peers", "club": f"t_{n}"} for n in range(lists)]
        self.fails = lambda key: None

    def get(self, url, headers, max_bytes):
        assert headers == {"X-Vega-Ops-Key": "k"}
        found = re.fullmatch(r"https://api\.test/api/ops/kept-reads(?:/(\w+))?\?season=(\d{4})%2F(\d{4})", url)
        assert int(found[3]) == int(found[2]) + 1
        self.asked.append((self.clock.now, found[1], int(found[2])))
        code = self.fails(found[1])
        if code:
            raise SourceError(code)
        if not found[1]:
            return {"form": self.form, "reads": self.reads}
        read = next((read for read in self.reads if read["key"] == found[1]), None)
        if read is None:
            raise SourceError("HTTP_404")
        return {"key": read["key"], "kind": read["kind"], "form": self.form, "at": "2027-01-01T20:00:00.000Z", "digest": "d" * 64, "body": "{}"}


class Base:
    """The base as the keeper's statements see it: what the clubs are made from, the answers held, the clubs compared."""

    def __init__(self, clock):
        self.clock, self.marks, self.rows, self.moved = clock, {}, {}, set()
        self.compared, self.pruned, self.started = [], [], {2025, 2026}

    def patched(self):
        now = lambda: self.clock.now

        def compare(conn, season, reads):
            self.compared.append(now())
            self.moved |= {key for key, _ in kept_reads.clubs_of(reads) if key in self.rows and self.rows[key]["marks"] != self.marks.get(key, "")}

        def due(conn, form, keys):
            held = self.rows
            late = [key for key in keys if key not in held or held[key]["form"] != form or key in self.moved or now() - held[key]["at"] > HOURS[held[key]["kind"]]]
            return sorted(late, key=lambda key: (key not in self.moved, key in held))

        def write(conn, marks, answer):
            self.rows[answer["key"]] = {"marks": marks, "form": answer["form"], "kind": answer["kind"], "at": now()}
            self.moved.discard(answer["key"])
            return True

        return patch.multiple(kept_reads, compare=compare, due=due, write=write, prune=lambda conn, keys: self.pruned.append(now()),
                              mark=lambda conn, season, read: self.marks.get(read["key"], "") if read["kind"] == "club" else "")


@contextmanager
def _both(first, second):
    with first, second:
        yield


class KeeperTest(unittest.TestCase):
    day = datetime(2027, 1, 1, tzinfo=timezone.utc)

    def setUp(self):
        self.clock = Clock()
        self.base = Base(self.clock)
        self.keeper = None

    def run_for(self, api, seconds):
        """The keeper asked every second; what it did, by the second."""
        api.clock, seen = self.clock, []
        if self.keeper is None:
            self.keeper = kept_reads.Keeper(None, "https://api.test", "k", clock=self.clock, today=lambda: self.day)
        self.keeper.get = api.get
        end = self.clock.now + seconds
        with self.base.patched(), patch.object(player_pages, "players", lambda conn, season: [1] if season in self.base.started else []):
            while self.clock.now < end:
                try:
                    done = self.keeper.step(None)
                except SourceError as error:
                    done = str(error)
                if done:
                    seen.append((self.clock.now, done))
                self.clock.now += 1
        return seen

    def test_KR_E1_everything_is_ready_within_half_an_hour_the_clubs_in_the_first_five_minutes(self):
        api = Api(132, 528)
        self.run_for(api, 300)
        self.assertEqual(sum(key in self.base.rows for key in (f"c{n}" for n in range(132))), 132)
        self.run_for(api, 1500)
        self.assertEqual(len(self.base.rows), 660)
        asked = [(at, key) for at, key, _ in api.asked if key]
        self.assertEqual([key for _, key in asked], [read["key"] for read in api.reads], "each once, in the API's order")
        self.assertGreaterEqual(min(b[0] - a[0] for a, b in zip(asked, asked[1:])), kept_reads.NEXT_SECONDS)

    def test_KR_E2_a_goal_is_in_the_season_of_both_clubs_a_minute_later_even_while_the_lists_are_read(self):
        api = Api(132, 528)
        self.run_for(api, 400)
        self.assertLess(len(self.base.rows), 660, "the lists are still being read")
        for key in ("c40", "c90"):
            self.base.marks[key] = "goal"
        began = self.clock.now
        self.run_for(api, 60)
        self.assertEqual([self.base.rows[key]["marks"] for key in ("c40", "c90")], ["goal", "goal"])
        self.assertLess(max(self.base.rows[key]["at"] for key in ("c40", "c90")) - began, 60)

    def test_KR_E3_a_match_day_forty_clubs_that_move_together_are_ready_again_in_two_minutes(self):
        api = Api(132, 528)
        self.run_for(api, 1900)
        for n in range(40):
            self.base.marks[f"c{n}"] = "goal"
        self.run_for(api, 120)
        self.assertEqual(sum(self.base.rows[f"c{n}"]["marks"] == "goal" for n in range(40)), 40)

    def test_KR_E4_with_nothing_due_only_the_list_is_asked_and_each_answer_is_read_again_in_its_time(self):
        api = Api(132, 528)
        self.run_for(api, 1900)
        api.asked.clear()
        self.run_for(api, 7200)
        self.assertEqual({key for _, key, _ in api.asked}, {None})
        self.assertLessEqual(len(api.asked), 13)
        self.assertLessEqual(len(self.base.compared), (1900 + 7200) / kept_reads.COMPARE_SECONDS + 1)
        api.asked.clear()
        self.run_for(api, 5400)
        lists = [key for _, key, _ in api.asked if key and key[0] == "l"]
        self.assertEqual((len(lists), len(set(lists))), (528, 528))

    def test_KR_E5_an_api_that_fails_is_asked_less_and_less_far_from_the_alarm(self):
        api = Api(20, 80)
        api.fails = lambda key: "HTTP_503"
        self.run_for(api, 20_000)
        times = [at for at, _, _ in api.asked]
        self.assertLessEqual(max(sum(start <= at < start + 900 for at in times) for start in range(1000, 20_000, 10)), 4)
        self.assertEqual(max(b - a for a, b in zip(times, times[1:])), kept_reads.MAX_PAUSE_SECONDS)
        api.fails = lambda key: None
        self.run_for(api, 1800 + 300)
        self.assertEqual(len(self.base.rows), 100)

    def test_KR_E6_an_answer_that_fails_or_cannot_be_kept_takes_nothing_from_the_others(self):
        api = Api(20, 30)
        api.fails = lambda key: "HTTP_503" if key == "c3" else None
        plain = api.get
        api.get = lambda url, **kw: {name: value for name, value in plain(url, **kw).items() if "/c5?" not in url or name not in ("digest", "body")}
        seen = self.run_for(api, 1700)
        self.assertEqual(sorted(set(f"c{n}" for n in range(20)) - set(self.base.rows)), ["c3", "c5"])
        self.assertEqual(sum(key == "c3" for _, key, _ in api.asked), 1)
        self.assertEqual(len(self.base.rows), 48)
        self.assertEqual({done for _, done in seen}, {"written", "aside", "listed", "HTTP_503"})

    def test_KR_E15_an_answer_the_base_refuses_is_set_aside(self):
        api, tried = Api(3, 0), []

        def refuse(conn, marks, answer):
            tried.append(answer["key"])
            raise SourceError("refused")

        with patch.object(self.base, "patched", lambda patched=self.base.patched: _both(patched(), patch.object(kept_reads, "write", refuse))):
            self.run_for(api, 900)
        self.assertEqual(tried, ["c0", "c1", "c2"])

    def test_KR_E7_the_night_s_levels_change_the_lists_what_to_keep_is_asked_again_at_once(self):
        api = Api(20, 30)
        self.run_for(api, 50)
        api.reads = api.reads[:20] + [{"key": f"n{n}", "kind": "peers", "club": f"t_{n}"} for n in range(30)]
        seen = self.run_for(api, 120)
        self.assertEqual([done for _, done in seen if done != "written"], ["aside", "listed"], "one 404, not one a list, and no pause")
        self.assertTrue({f"n{n}" for n in range(30)} <= set(self.base.rows))

    def test_KR_E8_another_shape_of_the_answers_makes_all_of_them_again(self):
        api = Api(20, 30)
        self.run_for(api, 200)
        api.form = "2"
        self.run_for(api, kept_reads.LIST_SECONDS + 200)
        self.assertEqual({row["form"] for row in self.base.rows.values()}, {"2"})
        # Seen in an answer, without waiting for the list: a Deploy while they are being read.
        self.base.marks["c7"], api.form = "goal", "3"
        self.run_for(api, 150)
        self.assertEqual({row["form"] for row in self.base.rows.values()}, {"3"})

    def test_KR_E9_in_july_the_season_that_starts_is_the_one_kept_once_a_competition_has(self):
        self.day = datetime(2027, 7, 1, tzinfo=timezone.utc)
        api = Api(2, 2)
        self.run_for(api, 60)
        self.assertEqual({season for *_, season in api.asked}, {2026})
        self.base.started.add(2027)
        api.asked.clear()
        self.run_for(api, 1300)
        self.assertEqual(api.asked[-1][2], 2027)


class WriteTest(unittest.TestCase):
    def test_KR_E10_the_marks_are_those_read_before_the_answer_and_the_body_is_the_api_s(self):
        rows = []

        class Conn:
            def execute(self, sql, args=None):
                rows.append(args)
                return type("Cursor", (), {"rowcount": 1})()

        answer = {"key": "a" * 64, "kind": "club", "form": "1", "at": "2027-01-01T20:00:00Z", "digest": "d" * 64, "body": '{"data":{"é":1}}'}
        self.assertTrue(kept_reads.write(Conn(), "b" * 32, answer))
        self.assertEqual((rows[-1]["key"], rows[-1]["marks"], gzip.decompress(rows[-1]["body"]).decode()), ("a" * 64, "b" * 32, answer["body"]))

    def test_KR_E11_an_answer_is_renewed_hours_before_the_api_stops_giving_it(self):
        for kind, renewed in kept_reads.RENEW.items():
            given = int(re.search(rf"{kind}: {{ hours: (\d+)", ROUTE).group(1))
            self.assertGreaterEqual(given, int(renewed.split()[0]) + 6, kind)
        # A turn is never what the API stops believing (COMPARED_MINUTES), even with several missed.
        compared = int(re.search(r"COMPARED_MINUTES = (\d+)", (ROOT / "api/src/kept.mjs").read_text()).group(1))
        self.assertGreaterEqual(compared * 60, 10 * kept_reads.COMPARE_SECONDS)


class WorkerTest(unittest.TestCase):
    def held(self):
        held = worker.Worker.__new__(worker.Worker)
        held._kept_reads, held._calc_conn = None, type("C", (), {"closed": False})()
        return held

    def test_KR_E12_off_without_its_settings(self):
        for origin, key in (("", ""), ("https://api.test", ""), ("", "k"), ("http://api.test", "k")):
            with self.subTest(origin=origin, key=key), patch.dict(os.environ, {"V2_READ_API_ORIGIN": origin, "V2_OPS_KEY": key}):
                held, out, base = self.held(), io.StringIO(), Base(Clock())
                with patch("vega.kept_reads.json_getter", return_value=lambda *a, **kw: self.fail("asked")), base.patched(), redirect_stdout(out):
                    held.kept_reads()
                self.assertEqual((base.compared, out.getvalue()), ([], ""))

    def test_KR_E13_a_failure_is_one_line_without_the_key(self):
        def get(url, headers, max_bytes):
            raise SourceError("HTTP_503")

        out, held = io.StringIO(), self.held()
        with patch.dict(os.environ, {"V2_READ_API_ORIGIN": "https://api.test", "V2_OPS_KEY": "secret-key"}), \
             patch("vega.kept_reads.json_getter", return_value=get), patch.object(player_pages, "players", lambda conn, season: [1]), redirect_stdout(out):
            held.kept_reads()
        self.assertIn("kept reads error=HTTP_503", out.getvalue())
        self.assertNotIn("secret-key", out.getvalue())

    def test_KR_E16_what_is_ready_is_said_each_time_the_list_is_asked(self):
        out, held = io.StringIO(), self.held()
        held._kept_reads = type("K", (), {"season": 2026, "step": lambda self, conn: "listed"})()
        held._calc_conn = type("C", (), {"closed": False, "execute": lambda self, *a: type("R", (), {"fetchone": lambda self: (131, 528, 2950)})()})()
        with redirect_stdout(out):
            held.kept_reads()
        self.assertEqual(out.getvalue(), "kept reads ready clubs=131 lists=528 players=2950\n")

    def test_KR_E14_the_calculator_asks_between_two_of_its_passes(self):
        now, order = [0.0], []
        fake = type("W", (), {
            "calc_conn": type("C", (), {"closed": False})(), "calculate": lambda self, **kw: order.append("calculate") or 0,
            "kept_reads": lambda self: order.append("read"),
        })()
        worker.calc_loop(fake, stop=lambda: now[0] > 15, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
        self.assertEqual(order[:3], ["read", "calculate", "read"])


if __name__ == "__main__":
    unittest.main()
