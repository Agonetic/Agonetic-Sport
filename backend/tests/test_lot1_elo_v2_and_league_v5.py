"""Red-first tests for Lot 1: the goal-margin multiplier and the home edge of club-elo-v2, and the league translation curve."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from vega import elo_v2  # noqa: E402


class Lot1EloV2Test(unittest.TestCase):
    """L1-1, L1-3 and L1-5 contracts for Elo v2 and the league translation curve."""

    def test_l1_1_normalized_margin_multiplier_bounded_positive_and_zero_bias(self):
        # Raw G_0.5 values capped at 5 goals: 1.00, 1.26, 1.41, 1.52, 1.61, and 10-0 == 5-0
        self.assertAlmostEqual(elo_v2.goal_margin_raw(1, 0.5), 1.0, places=6)
        self.assertAlmostEqual(elo_v2.goal_margin_raw(2, 0.5), math.log2(3) ** 0.5, places=6)
        self.assertAlmostEqual(elo_v2.goal_margin_raw(5, 0.5), math.log2(6) ** 0.5, places=6)
        self.assertAlmostEqual(elo_v2.goal_margin_raw(14, 0.5), elo_v2.goal_margin_raw(5, 0.5), places=12)

        # Normalizer gbar(x) = 1 + exp(a + b*clip(x,-800,800)/400) is strictly > 1 even on huge upsets
        for x in (-1200.0, -800.0, -400.0, 0.0, 400.0, 800.0, 1200.0):
            self.assertGreater(elo_v2.margin_normalizer(x, a=-1.55, b=0.55), 1.0)

        # Draws, extra-time wins, and penalty shootouts always get W_m = 1.0
        self.assertEqual(elo_v2.normalized_margin_multiplier(0, 200.0), 1.0)
        self.assertEqual(elo_v2.normalized_margin_multiplier(2, 200.0, extra_time=True), 1.0)
        self.assertEqual(elo_v2.normalized_margin_multiplier(1, 200.0, penalties=True), 1.0)

    def test_l1_3_pooled_home_advantage(self):
        h_small = elo_v2.pooled_home_advantage(group_mean=90.0, group_n=100, global_mean=60.0, prior_matches=1500.0)
        h_large = elo_v2.pooled_home_advantage(group_mean=90.0, group_n=1500, global_mean=60.0, prior_matches=1500.0)
        self.assertAlmostEqual(h_large, 75.0, places=6)
        self.assertLess(h_small, 63.0)

    def test_l1_5_league_translation_table(self):
        self.assertAlmostEqual(elo_v2.league_translation(1780.0), 1.0, places=6)
        self.assertAlmostEqual(elo_v2.league_translation(1710.0), 0.9585, places=4)
        self.assertAlmostEqual(elo_v2.league_translation(1400.0), 0.35, places=6)


if __name__ == "__main__":
    unittest.main()
