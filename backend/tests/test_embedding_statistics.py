"""Profile refresh must preserve the scalar calculation, including every rounded product."""

import json
import math
from pathlib import Path
import random
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vega import embedding


def rows(count, width, seed=613):
    rng = random.Random(seed)
    return [[rng.gauss((i % 7) * (j + 1), 0.25 + j) for j in range(width)] for i in range(count)]


def scalar(data, dimensions):
    """The original steps, with Python's sum order for both covariance and projection."""
    members, kept = embedding.eligible(data)
    if len(members) < embedding.MIN_PLAYERS or len(kept) < dimensions:
        return None
    table, kept = embedding.standardise([data[i] for i in members])
    columns = list(zip(*table))
    means = [sum(column) / len(table) for column in columns]
    centred = [[v - m for v in column] for column, m in zip(columns, means)]
    matrix = [[sum(a * b for a, b in zip(x, y)) / len(table) for y in centred] for x in centred]
    axes = embedding.principal_axes(matrix, dimensions)
    total = sum(matrix[i][i] for i in range(len(kept)))
    vectors = [None] * len(data)
    for i, row in zip(members, table):
        vectors[i] = [sum((v - m) * w for v, m, w in zip(row, means, axis)) for _, axis in axes]
    return vectors, sum(value for value, _ in axes) / total if total else 0.0, kept


class EmbeddingStatisticsTest(unittest.TestCase):
    def assert_exact(self, data, dimensions=4):
        expected = scalar(data, dimensions)
        actual = embedding.embed(data, dimensions)
        self.assertEqual(actual, expected)
        # Equality alone does not distinguish signed zeros or integer vs float.
        self.assertEqual(json.dumps(actual, allow_nan=False), json.dumps(expected, allow_nan=False))
        return actual

    def test_large_float_table_does_not_scale_every_statistic_twice(self):
        data = [row + [0.0] * 40 + [None] * 60 for row in rows(2000, 12)]
        expected = scalar(data, 4)
        with patch.object(embedding, "_scale", wraps=embedding._scale) as scale:
            actual = embedding.embed(data, 4)
        self.assertLessEqual(scale.call_count, len(data[0]))
        self.assertEqual(actual, expected)

    def test_absent_statistics_do_not_pay_for_loading_numpy(self):
        data = [[None] * 112 for _ in range(1200)]
        with patch.object(embedding, "_array_fit", side_effect=AssertionError("loading NumPy for blanks")):
            self.assertIsNone(embedding.embed(data))

    def test_column_and_player_exclusions_repeat_before_scaling(self):
        data = rows(210, 11)
        for i in range(118, 200):
            data[i][10] = None
        for i in range(200, 210):
            data[i][0] = data[i][1] = None
        # The last column changes from 61% to 59% coverage after dropping ten players.
        with patch.object(embedding, "_ARRAY_MIN_CELLS", 1):
            vectors, _, kept = self.assert_exact(data)
            self.assertEqual(kept, list(range(10)))
            self.assertEqual(vectors[200:], [None] * 10)
            self.assertIsNone(self.assert_exact(data[1:]))
            self.assertIsNone(self.assert_exact([[None] * 10 for _ in data]))

    def test_clipping_nonfinite_moments_ties_and_subspaces(self):
        import numpy as np

        data = rows(450, 18)
        for i, row in enumerate(data):
            row[0] = [-0.0, 0.0, 1e-310, -1e-310][i % 4]
            row[1] = 1e308  # mean overflows
            row[2] = 1e308 if i < 2 else row[2]  # squared deviation overflows
            row[3] = 0.125
            row[4] = row[5]  # identical columns
            if i % 23 < 4:
                row[6] = [None, math.nan, math.inf, -math.inf][i % 23]
        data[8][9], data[9][9] = 1e30, -1e30
        data[-1] = data[-3].copy()  # tied neighbours
        spaces = [(bool(i % 2), "outfield") for i in range(len(data))]
        with np.errstate(all="raise"), patch.object(embedding, "_ARRAY_MIN_CELLS", 1):
            result = embedding.embed_by_subspace(data, spaces, 6)
            self.assertEqual(set(result), set(spaces))
            for subspace, (indices, *output) in result.items():
                self.assertEqual(indices, [i for i, s in enumerate(spaces) if s == subspace])
                reference = self.assert_exact([data[i] for i in indices], 6)
                self.assertEqual(tuple(output), reference)
                self.assertEqual(output[2], list(range(4, 18)))
            self.assertEqual(result[(True, "outfield")][1][-1], result[(True, "outfield")][1][-2])

    def test_partial_measurements_across_table_shapes(self):
        rng = random.Random(714)
        with patch.object(embedding, "_ARRAY_MIN_CELLS", 1):
            for count, width, missing in ((234, 10, 0.02), (323, 17, 0.07), (427, 26, 0.11), (310, 16, 0.20)):
                with self.subTest(count=count, width=width):
                    data = [[v if rng.random() >= missing else None for v in row] for row in rows(count, width)]
                    self.assert_exact(data)

    def test_only_the_workers_float_or_missing_cells_can_be_cast(self):
        data = rows(235, 13)
        with patch.object(embedding, "_ARRAY_MIN_CELLS", 1):
            for value in (True, False, "3.5", "bad", object(), 2 ** 60 + 1, 0):
                with self.subTest(value=value):
                    data[0][2] = value
                    self.assert_exact(data)
