"""Red-first tests for Lot 5: covariance fallback and the goalkeeper's four blocks."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from vega import level, unified_engine as ue  # noqa: E402


class Lot5QuantUpgradesUnitTest(unittest.TestCase):
    """L5-2: the blend of correlated blocks."""

    def test_l5_2_inter_block_covariance_normalization_unit_variance_parity(self):
        weights = [0.55, 0.25, 0.10, 0.10]  # AM role
        # Fallback when cov is None uses Euclidean norm sqrt(sum w_i^2)
        val_none = ue.covariance_normalized_blend([1.0, 1.0, 1.0, 1.0], weights, None)
        expected = sum(weights) / math.sqrt(sum(w * w for w in weights))
        self.assertAlmostEqual(val_none, expected, places=9)

    def test_a_positive_projection_does_not_make_an_indefinite_matrix_a_covariance(self):
        matrix = [[1, .9, .9], [.9, 1, -.9], [.9, -.9, 1]]
        weights = [1, 1, 1]
        self.assertAlmostEqual(ue.covariance_normalized_blend(weights, weights, matrix), math.sqrt(3))
        # A rank-one covariance is valid even with two zero eigenvalues.
        self.assertAlmostEqual(ue.covariance_normalized_blend(weights, weights, [[1] * 3] * 3), 1.0)

    def test_an_indefinite_correlation_cannot_adjust_the_score_even_past_the_clamp(self):
        matrix = [[1, .9, .9], [.9, 1, -.9], [.9, -.9, 1]]
        self.assertAlmostEqual(level._apply_block_covariance([1, 1, 1], [.1, 1, 1], matrix), 2.1)


class Lot5CompleteLiveWiringTest(unittest.TestCase):
    """L5-7 live wiring of the goalkeeper's four blocks."""

    def test_l5_7b_level_gk_4block(self):
        # GK 4-block in level._value(): 60% Fisher ledger + 20% distribution + 10% aerial + 10% depth
        mine = {level.GOALKEEPER: [1800.0, 1800.0, level.empty_cell()]}
        comp_only_ledger = {
            level.GOALKEEPER: {"keeper_exposure": [6.0, 0.0, 0.0, 1800.0, 20.0]}
        }
        comp_with_sec = {
            level.GOALKEEPER: {
                "keeper_exposure": [6.0, 0.0, 0.0, 1800.0, 20.0],
                "gk_secondary": {"distribution": 2.0, "aerial": 1.0, "depth": 1.5},
            }
        }
        _, pos_base, _ = level._value(mine, {}, comp_mine=comp_only_ledger)
        _, pos_full, _ = level._value(mine, {}, comp_mine=comp_with_sec)
        self.assertGreater(pos_full[level.GOALKEEPER][0], pos_base[level.GOALKEEPER][0])


if __name__ == "__main__":
    unittest.main()
