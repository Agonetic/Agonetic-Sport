"""Evaluate forecasts saved before kick-off separately from reconstructed probabilities."""

from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
import json
import unittest

from tools import evaluate_forecast as ev


KICK = datetime(2026, 12, 10, 20, tzinfo=timezone.utc)


def logged(key, version="forecast-v4", country="GER", lead=timedelta(hours=1)):
    return dict(match=key, kickoff=KICK, computed_at=KICK - lead, competition="Bundesliga", country=country,
                home="A", away="B", home_goals=2, away_goals=1, home_win=.7, draw=.2, away_win=.1,
                expected_home=2, expected_away=1, rho=-.03, model_version=version)


class PublishedForecasts(unittest.TestCase):
    def test_compare_like_for_like_in_each_model_and_competition(self):
        rows = [logged("first", "forecast-v3"), logged("second"), logged("third", country="AUT"),
                logged("fourth"), logged("late", lead=timedelta(0)), logged("stale", lead=timedelta(days=16))]
        data = ev.from_log(rows)
        self.assertEqual(data["provenance"]["log"], {"rows": 6, "judged": 4, "stale": 2})
        data["matches"][1]["market"] = dict(home=.7, draw=.2, away=.1)
        data["matches"][3]["forecast"] = dict(home=.1, draw=.2, away=.7)
        report = ev.report(data)
        self.assertTrue(report["real_performance"])
        self.assertEqual(report["matches"], 4)
        self.assertEqual(report["market"]["matches"], 1)
        self.assertEqual(report["market"]["difference"]["log_loss"], 0)
        older, newer = report["by_model"]
        self.assertEqual((older["model_version"], older["matches"]), ("forecast-v3", 1))
        self.assertNotIn("market", older)
        self.assertEqual((newer["model_version"], newer["matches"]), ("forecast-v4", 3))
        self.assertEqual(newer["market"]["matches"], 1)
        comps = {part["country"]: part for part in newer["by_competition"]}
        self.assertEqual(set(comps), {"AUT", "GER"})
        self.assertNotIn("market", comps["AUT"])
        self.assertEqual(comps["GER"]["matches"], 2)
        pair = comps["GER"]["market"]
        self.assertEqual(pair["forecast"], pair["market"])
        self.assertNotEqual(pair["forecast"], comps["GER"]["forecast"])
        self.assertEqual(report, ev.report(data))

    def test_reconstructions_and_undated_legacy_files_cannot_establish_publication(self):
        data = ev.from_log([logged("one")])
        for kind in ("synthetic", "backtest", "kickoff-point"):
            data["provenance"]["kind"] = kind
            self.assertFalse(ev.report(data)["real_performance"], kind)
        data["provenance"]["kind"] = "log"
        data["matches"][0].pop("kickoff")
        self.assertFalse(ev.report(data)["real_performance"])

    def test_dated_snapshot_uses_only_pre_match_data_and_never_guesses_a_model(self):
        data = ev.from_log([logged("one")])
        data["provenance"] = {"kind": "snapshot", "description": "saved API response"}
        match = data["matches"][0]
        match.pop("model_version")
        report = ev.report(data)
        self.assertTrue(report["real_performance"])
        self.assertIsNone(report["by_model"][0]["model_version"])
        match["date"] = "2026-12-09"
        with self.assertRaises(ev.Rejected):
            ev.report(data)
        match["date"] = "2026-12-10"
        for stamp in (None, "invalid", "2026-12-10T18:00:00", "2026-12-10T21:00:00+01:00",
                      "2026-12-10T20:01:00Z", "2025-01-01T10:00:00Z"):
            match["computed_at"] = stamp
            with self.assertRaises(ev.Rejected, msg=str(stamp)):
                ev.report(data)

    def test_api_rounding_tolerance_includes_both_endpoints(self):
        for away in (.29, .31):
            data = ev.synthetic(1, count=1)
            data["matches"][0]["forecast"] = {"home": .4, "draw": .3, "away": away}
            with self.subTest(away=away):
                p = ev.validate(data)[0]["p"]
                self.assertAlmostEqual(sum(p), 1)
                self.assertAlmostEqual(p[2], away / (.7 + away))
        tiny = ev._chances({"home": .01, "draw": .29, "away": .69}, "fixture")
        self.assertAlmostEqual(tiny[0], .01 / .99)
        for away in (.2899999, .3100001):
            with self.assertRaisesRegex(ev.Rejected, "probability"):
                ev._chances({"home": .4, "draw": .3, "away": away}, "fixture")

    def test_bad_snapshot_flags_and_labels_never_write_a_report(self):
        with TemporaryDirectory() as root:
            data = ev.from_log([logged("sample")])
            data["provenance"]["kind"] = "snapshot"
            source, out = Path(root) / "input.json", Path(root) / "report.json"
            match = data["matches"][0]
            args = ["report", "--input", str(source), "--output", str(out)]
            for field in ("competition", "partial_rate"):
                edited = dict(match, competition=[]) if field == "competition" else dict(
                    match, forecast=dict(match["forecast"], home_goals=True, rho=None))
                source.write_text(json.dumps(dict(data, matches=[edited])))
                with self.subTest(field=field), redirect_stderr(StringIO()):
                    self.assertEqual(ev.main(args), 2)
                    self.assertFalse(out.exists())

    def test_competitions_are_named_and_rates_are_numbers(self):
        for key in ("home_goals", "away_goals", "rho"):
            data = ev.from_log([logged("1")])
            data["matches"][0]["forecast"][key] = True
            with self.subTest(key=key), self.assertRaisesRegex(ev.Rejected, "probability"):
                ev.report(data)
        for label in (None, 42, False, [], "   "):
            data = ev.from_log([logged("1")])
            data["matches"][0]["competition"] = label
            with self.subTest(label=label), self.assertRaisesRegex(ev.Rejected, "schema"):
                ev.report(data)


class KickoffPoints(unittest.TestCase):
    def setUp(self):
        self.fixture = dict(id="m_x", date="2026-02-01", league={"name": "Cup"},
                            home_team={"name": "A"}, away_team={"name": "B"}, score_home=3, score_away=1)
        self.live = dict(points=[dict(minute=0, home=.4, draw=.3, away=.3, score=[0, 0])],
                         rates={"home": 1.3, "away": 1.1}, rho=-.05)
        self.page = {"data": {"matches": [self.fixture]}}

    def get(self, path):
        return 200, self.page if path.startswith("/api/fixtures?") else self.live

    def read(self):
        return ev.from_api(self.get, {"l_cup": "C"}, "2026-02-01", "2026-02-02", workers=2)

    def test_regulation_can_be_a_draw_or_the_score_of_a_second_leg(self):
        self.live["points"].append(dict(minute=90, score=[3, 1]))
        normal = ev.validate(self.read())[0]
        self.assertEqual((normal["actual"], normal["goals"]), (0, 4))
        self.live.update(extraTime=True, penalties=None)
        for regular, final, outcome in (([1, 1], [2, 1], 1), ([0, 1], [2, 1], 2)):
            with self.subTest(regular=regular):
                self.fixture["score_home"], self.fixture["score_away"] = final
                self.live["points"][1:] = [dict(minute=90, score=regular), dict(minute=120, score=final)]
                row, = ev.validate(self.read())
                self.assertEqual((row["actual"], row["goals"]), (outcome, sum(regular)))

    def test_lineups_missing_points_and_unscored_games_remain_separate(self):
        self.page["data"]["matches"] += [dict(self.fixture, id="absent"), dict(self.fixture, id="lineups"),
                                        dict(score_home=None, score_away=None)]

        def get(path):
            if path.endswith("absent"):
                return 404, None
            if path.endswith("lineups"):
                return 200, {"lineups": True}
            return self.get(path)

        result = ev.from_api(get, {"cup": "C"}, "2026-02-01", "2026-02-02")
        self.assertEqual(result["provenance"]["api"], {"played": 3, "missing": 1, "with_lineups": 1})
        self.assertEqual([m["match"] for m in result["matches"]], ["m_x"])

    def test_unknown_or_impossible_regulation_score_is_not_the_final_score(self):
        self.live["extraTime"] = True
        for score in (None, [1], [True, 1], [4, 1], [0, -1]):
            self.live["points"][1:] = [dict(minute=90, score=score)] if score else []
            with self.subTest(score=score), self.assertRaises(ev.ReadFailed):
                self.read()

    def test_bad_pages_stop_the_command_without_an_output_file(self):
        fixtures = [None, [], {}, dict(self.fixture, id=None), dict(self.fixture, score_home=True),
                    dict(self.fixture, league=None), dict(self.fixture, date="yesterday")]
        pages = [{"data": {"matches": [fixture]}} for fixture in fixtures]
        pages += [dict(self.page, pagination="next"), dict(self.page, pagination={"nextCursor": [1]}),
                  dict(self.page, pagination={"nextCursor": "again"})]
        with TemporaryDirectory() as root, patch.object(ev, "http_get", return_value=self.get):
            output = Path(root) / "forecast.json"
            for self.page in pages:
                err = StringIO()
                with self.subTest(page=self.page), redirect_stderr(err):
                    status = ev.main(["from-api", "--base", "offline", "--league", "l_cup=C", "--from", "2026-02-01",
                                      "--to", "2026-02-02", "--write-input", str(output)])
                    self.assertEqual(status, 4)
                    self.assertIn("read failed", err.getvalue())
                    self.assertFalse(output.exists())
