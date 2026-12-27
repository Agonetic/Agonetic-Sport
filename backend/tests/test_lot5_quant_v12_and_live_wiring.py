"""Red-first tests for Lot 5: covariance parity of the blended blocks, and the live wiring of the award's J_p
and of the goalkeeper's four blocks."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from vega import award, level, unified_engine as ue  # noqa: E402


class Lot5QuantUpgradesUnitTest(unittest.TestCase):
    """L5-2: the blend of correlated blocks."""

    def test_l5_2_inter_block_covariance_normalization_unit_variance_parity(self):
        # Simulate correlated 4-block vectors (high correlation between block 0 & 1 like Ledger/Progression)
        rng = np.random.default_rng(123)
        cov = np.array([
            [1.00, 0.60, 0.10, 0.25],
            [0.60, 1.00, 0.15, 0.35],
            [0.10, 0.15, 1.00, 0.10],
            [0.25, 0.35, 0.10, 1.00],
        ])
        weights = [0.55, 0.25, 0.10, 0.10]  # AM role
        draws = rng.multivariate_normal(np.zeros(4), cov, size=4000)
        blended = [ue.covariance_normalized_blend(row, weights, cov) for row in draws]
        # Normalized blend MUST have unit variance (~1.0), whereas naive linear sum is ~0.71
        self.assertAlmostEqual(float(np.std(blended)), 1.0, delta=0.05)
        # Fallback when cov is None uses Euclidean norm sqrt(sum w_i^2)
        val_none = ue.covariance_normalized_blend([1.0, 1.0, 1.0, 1.0], weights, None)
        expected = sum(weights) / math.sqrt(sum(w * w for w in weights))
        self.assertAlmostEqual(val_none, expected, places=9)


class Lot5CompleteLiveWiringTest(unittest.TestCase):
    """L5-7 live wiring of award J_p and of the GK 4-block."""

    def test_l5_7a_award_individual_stationary_v3_mode_and_asymmetric_fair_play(self):
        # Two players at same position with V_pr == 0 (one played 900 min, one 3000 min) -> BOTH get exact J_p == 0!
        people = {
            1: {"position": level.WINGER, "universe": "men", "reference": True, "eligible": True, "linked": True, "top_division": True, "measured": True},
            2: {"position": level.WINGER, "universe": "men", "reference": True, "eligible": True, "linked": True, "top_division": True, "measured": True},
            3: {"position": level.WINGER, "universe": "men", "reference": True, "eligible": True, "linked": True, "top_division": True, "measured": True},
        }
        award_matches = [
            {"player_id": 1, "team_id": 10, "position": level.WINGER, "minutes": 900.0, "scores": [0.0, 0.0, 0.0, 0.0], "stakes": 1.0, "env_elo": 1780.0},
            {"player_id": 2, "team_id": 10, "position": level.WINGER, "minutes": 3000.0, "scores": [0.0, 0.0, 0.0, 0.0], "stakes": 1.0, "env_elo": 1780.0},
            {"player_id": 3, "team_id": 10, "position": level.WINGER, "minutes": 2400.0, "scores": [12.0, 6.0, 2.0, 2.0], "stakes": 1.5, "env_elo": 1780.0},
        ]
        refs = {
            "prices": {level.WINGER: [10.0, 4.0, 2.0, 2.0]},
            "sd": {(level.WINGER, b): 1.0 for b in range(4)},
        }
        res = award.individual(refs, people, award_matches)
        self.assertAlmostEqual(res[1]["individual"], 0.0, places=9)
        self.assertAlmostEqual(res[2]["individual"], 0.0, places=9)
        self.assertGreater(res[3]["individual"], 0.0)

        # Asymmetric Fair-Play curve compresses zero-card upside into [0.50, 0.58] while preserving full red-card penalty
        fp_clean = award.asymmetric_fair_play_score(2.0, covered=True)
        fp_neut = award.asymmetric_fair_play_score(0.0, covered=True)
        fp_red = award.asymmetric_fair_play_score(-2.5, covered=True)
        self.assertAlmostEqual(fp_neut, 0.50, places=6)
        self.assertTrue(0.50 < fp_clean <= 0.58)
        self.assertLess(fp_red, 0.25)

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
