"""Agonetic's own expected goals: the fit, on shots drawn from a known model."""

from math import atan2, hypot, log
from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import evaluate_xg as ev
from vega import xg

# The model the shots are drawn from, inside the model's constraints (VI-23 B9: distance,
# distance_sq and header_distance <= 0, angle >= 0, angle_distance = 0). It had distance_sq
# +0.15 and angle_distance 1.4. The audit test covers shots from a model that rises at long range.
TRUE = [-1.4, 1.0, -0.17, -0.02, 0.0, 0.1, -0.2, -0.7, -0.4, 0.5, 0.6, -0.5, -0.4, -1.3, -0.05]


def bins(shots_per_bin=40, scale=1.0):
    """Bins over the pitch, each holding exactly the goals the TRUE model expects."""
    out = []
    situations = ("regular_play", *xg.SITUATIONS)
    for i, situation in enumerate(situations):
        for j, body in enumerate(("right_foot", "left_foot", "header", "other")):
            for dx in (2, 5, 8, 11, 15, 20, 26, 33):
                for dy in (0, 4, 9, 15):
                    distance = hypot(dx, dy)
                    angle = max(0.0, atan2(xg.GOAL_WIDTH * dx, dx * dx + dy * dy - (xg.GOAL_WIDTH / 2) ** 2))
                    n = shots_per_bin + 3 * ((i + j + dx + dy) % 5)
                    p = xg.probability(TRUE, xg.features(situation, body, distance, angle)) * scale
                    out.append((situation, body, distance, angle, n, n * p))
    return out


class FitTest(unittest.TestCase):
    def test_the_terms_follow_the_table_columns(self):
        self.assertEqual(len(xg.TERMS), len(xg.features("regular_play", "right_foot", 10.0, 0.5)))
        self.assertEqual(xg.features("regular_play", "right_foot", 10.0, 0.5), [1.0, 0.5, 10.0, 1.0, 0.5, 0, 0, 0, 0, 0, 0, 0, 0, 0, log(11.0)])
        header = xg.features("from_corner", "header", 8.0, 0.4)
        self.assertEqual((header[5], header[7], header[13]), (1.0, 1.0, 0.8))
        self.assertEqual(xg.features("throw_in_set_piece", "other", 8.0, 0.4)[6], 1.0)

    def test_the_fit_finds_the_model_the_shots_were_drawn_from(self):
        data = bins()
        found = xg.fit(data)
        for term, want, got in zip(xg.TERMS, TRUE, found, strict=True):
            self.assertAlmostEqual(got, want, places=4, msg=term)
        # The model's goals add up to the goals scored, as a logistic fit with a constant must.
        expected = sum(n * xg.probability(found, xg.features(s, b, d, th)) for s, b, d, th, n, _ in data)
        self.assertAlmostEqual(expected, sum(goals for *_, goals in data), places=3)
        # A closer shot is worth more; a header from the same place is worth less than a foot.
        near, far = (xg.probability(found, xg.features("regular_play", "right_foot", d, 0.6)) for d in (6.0, 25.0))
        self.assertGreater(near, far)
        self.assertGreater(near, xg.probability(found, xg.features("regular_play", "header", 6.0, 0.6)))

    def test_too_few_shots_or_no_goal_give_no_model(self):
        self.assertIsNone(xg.fit(bins(shots_per_bin=1)[:200]))
        self.assertIsNone(xg.fit([(s, b, d, th, n, 0) for s, b, d, th, n, _ in bins()]))
        self.assertIsNone(xg.fit([]))

    def test_a_situation_the_base_never_saw_keeps_a_null_weight(self):
        seen = [row for row in bins() if row[0] != "fast_break"]
        found = xg.fit(seen)
        self.assertAlmostEqual(found[xg.TERMS.index("fast_break")], 0.0, places=6)
        self.assertAlmostEqual(found[xg.TERMS.index("from_corner")], TRUE[xg.TERMS.index("from_corner")], places=3)


class SnapshotEvaluation(unittest.TestCase):
    def setUp(self):
        self.shot = dict(match="m", shot="1", date="2024-12-30", x=93, y=32, body="right_foot",
                         situation="regular_play", outcome="saved", own_goal=False)
        self.data = dict(schema=ev.SCHEMA, shots=[self.shot], provenance=dict(kind="synthetic", observation_times=False))

    def test_calendar_dates_only_on_both_sides_of_the_cutoff(self):
        for day in ("2025-W01-1", "20241230", "2024-02-31"):
            with self.subTest(day=day), self.assertRaisesRegex(ev.Rejected, "date"):
                ev.validate(dict(self.data, shots=[dict(self.shot, date=day)]))
            with self.subTest(cutoff=day), self.assertRaisesRegex(ev.Rejected, "date"):
                ev.evaluate(b"", self.data, day)
        self.assertEqual(ev.validate(self.data), [self.shot])

    def test_free_and_constrained_fits_use_the_same_feature_set(self):
        self.data["shots"] = [dict(self.shot, shot=str(i), outcome="goal" if i % 4 == 0 else "miss",
                                   x=85 + i % 12) for i in range(xg.MIN_FIT)]
        self.data["shots"] += [dict(self.shot, match="next", date="2025-01-01", shot=str(i),
                                    outcome="goal" if i == 1 else "saved") for i in range(3)]

        def run():
            raw = json.dumps(self.data).encode()
            return json.loads(ev.evaluate(raw, self.data, "2025-01-01")[0])["models"]

        legacy = run()
        for name, result in legacy.items():
            with self.subTest(name=name):
                self.assertEqual(result["version"], xg.MODEL_VERSION)
                self.assertEqual(result["constrained"], name == "constrained")
                self.assertEqual(set(result["coefficients"]), set(xg.TERMS))
                self.assertNotIn("by_provider", result)
        self.data["schema"] = "vega-xg-evaluation-input/2"
        for i, s in enumerate(self.data["shots"]):
            s["provider"] = ("opta", "pitchapi", "unknown")[i % 3]
        for name, result in run().items():
            parts = result.pop("by_provider")
            self.assertEqual(result, legacy[name])
            self.assertEqual(set(parts), {"unknown", "opta", "pitchapi"})
            self.assertTrue(all(p["shots"] == 1 for p in parts.values()))
            goal = self.data["shots"][-2]["provider"]
            self.assertEqual(parts[goal]["goals"], 1)
            for metric in ("brier", "log_loss"):
                self.assertAlmostEqual(sum(p[metric] for p in parts.values()) / 3, result[metric])

    def test_schema_one_does_not_infer_a_provider_from_a_shot_key(self):
        self.shot["provider"] = "opta"
        with self.assertRaisesRegex(ev.Rejected, "schema"):
            ev.validate(self.data)
        self.data["schema"] = "vega-xg-evaluation-input/2"
        self.shot["provider"] = ""
        with self.assertRaisesRegex(ev.Rejected, "provider"):
            ev.validate(self.data)


if __name__ == "__main__":
    unittest.main()
