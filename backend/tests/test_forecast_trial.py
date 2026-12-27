"""Failure modes. A pair from another match, issued late, with impossible chances or for a kickoff that
moved must not exist. An incomplete grid must not replace MatchNet's own chances. In added time a
forecast must neither stop nor give a certain result before the whistle.
"""

from datetime import datetime, timedelta
from math import log
import unittest

from vega import forecast_trial as t

MID = "m_0Jy20t"
K = datetime.fromisoformat("2026-12-19T20:30:00Z")
PRE = K - timedelta(minutes=40)
FIX = dict(
    id=MID,
    status="not_started",
    time_utc=K.isoformat(),
    home_team=dict(id="h", name="A"),
    away_team=dict(id="a", name="B"),
    league=dict(id="l_4WFCIZ", name="Premier League"),
    forecast=dict(home=0.5, draw=0.3, away=0.2),
    rates=dict(home=1.5, away=1),
)
ROW = dict(
    fixture_id=MID,
    home="h",
    away="a",
    kickoff=K.isoformat(),
    key="k",
    source="src",
    issued=(PRE - timedelta(minutes=3)).isoformat(),
    wdl=[0.6, 0.2, 0.2],
    release={"lem": "pin"},
)
MODEL = dict(
    version="inplay-v3", profile=[1 / 7] * 7, down=0.56, up=1.6, ahead=1, behind=1
)


class Pair(unittest.TestCase):
    def test_a_pair_is_the_same_match_seen_in_time(self):
        self.assertEqual(t.pair(FIX, ROW, PRE, K)["matchnet"], ROW["wdl"])
        for row in (
            dict(ROW, home="other"),
            dict(ROW, issued=K.isoformat()),
            dict(ROW, wdl=[0.3, 0.4, 0.4]),
            dict(ROW, kickoff=(K + timedelta(hours=1)).isoformat()),
        ):
            with self.subTest(row=row):
                self.assertIsNone(t.pair(FIX, row, PRE, K))

    def test_an_incomplete_grid_does_not_replace_the_anchor(self):
        for grid in ([[1.0]], [[0.0] * 17 for _ in range(17)], [[True] * 17] * 17):
            sample = t.pair(FIX, dict(ROW, grid=grid), PRE, K)
            self.assertIsNone(sample["matchnet_rates"])
            self.assertEqual(sample["matchnet"], ROW["wdl"])

    def test_an_excluded_result_has_a_finite_loss(self):
        self.assertEqual(t.loss([0, 0, 1], 0)["log"], -log(1e-15))


class Running(unittest.TestCase):
    def play(self, minute, added, phase="second_half", state=(1, 1, 0, 0), rates=(1.4, 0.4)):
        return t.running_projection(rates, phase, minute, added, state, MODEL)

    def test_added_time_closes_on_the_draw_without_reaching_it(self):
        # The public clock stops at 90+8, with a certain result.
        self.assertEqual(
            t.inplay.ctmc_outcome(1.4, 0.4, 90, 1, 1, 0, 0, MODEL, added=8),
            (0.0, 1.0, 0.0),
        )
        self.assertEqual(
            self.play(90, 7),
            list(t.inplay.ctmc_outcome(1.4, 0.4, 90, 1, 1, 0, 0, MODEL, added=7)),
        )
        draws = [self.play(90, added)[1] for added in (7, 8, 10, 12, 14, 20)]
        self.assertEqual(draws, sorted(set(draws)))
        self.assertLess(draws[-1], 1)
        self.assertGreater(self.play(90, 20, state=(1, 2, 0, 0))[2], 0.95)

    def test_the_first_half_runs_on_until_the_break(self):
        plain = t.inplay.ctmc_outcome(1.4, 0.4, 45, 1, 0, 0, 0, MODEL)
        gaps = [
            abs(self.play(45, added, "first_half", (1, 0, 0, 0))[0] - plain[0])
            for added in (0, 3, 5)
        ]
        self.assertGreater(gaps[-1], 0)
        self.assertEqual(gaps, sorted(set(gaps), reverse=True))

    def test_no_goal_means_no_projection(self):
        self.assertIsNone(self.play(60, 0, rates=None))
