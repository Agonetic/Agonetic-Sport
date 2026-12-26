"""Players' profile vectors: the pure steps, on tables built here."""

import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vega import embedding


def squad(count=300, seed=1):
    """Three kinds of players (keeper, defender, forward) on twelve statistics, with noise."""
    rng = random.Random(seed)
    centres = {
        "keeper": [0, 0, 0, 20, 1, 0, 0, 4, 0, 1, 0, 25],
        "defender": [0.5, 0.1, 1, 60, 5, 3, 4, 0, 2, 6, 1, 55],
        "forward": [3, 0.6, 5, 25, 1, 0.5, 0.5, 0, 6, 3, 4, 20],
    }
    kinds, rows = [], []
    for i in range(count):
        kind = ("keeper", "defender", "forward")[i % 3]
        kinds.append(kind)
        rows.append([max(0.0, centre + rng.gauss(0, 0.15 * (centre + 1))) for centre in centres[kind]])
    return kinds, rows


def by_loops(rows, dimensions):
    """embed() as it was before the columns, one value at a time: the reference of its digits."""
    known = lambda v: v is not None and math.isfinite(v)

    def scale(values):
        measured = [v for v in values if known(v)]
        if len(measured) < embedding.MIN_COVERAGE * len(values) or len(measured) < 2:
            return None
        mean = sum(measured) / len(measured)
        spread = math.sqrt(sum((v - mean) * (v - mean) for v in measured) / len(measured)) if math.isfinite(mean) else mean
        return (mean, spread) if math.isfinite(mean) and math.isfinite(spread) and spread > 1e-12 else None

    members, (need, of) = list(range(len(rows))), embedding.MIN_KNOWN
    while True:
        kept = [j for j in range(len(rows[0])) if scale([rows[i][j] for i in members]) is not None]
        left = [i for i in members if of * sum(known(rows[i][j]) for j in kept) >= need * len(kept)]
        if len(left) == len(members):
            break
        members = left
    if len(members) < embedding.MIN_PLAYERS or len(kept) < dimensions:
        return None
    columns = []
    for j in kept:
        mean, spread = scale([rows[i][j] for i in members])
        columns.append([max(-embedding.CLIP, min(embedding.CLIP, (rows[i][j] - mean) / spread)) if known(rows[i][j]) else 0.0 for i in members])
    means = [sum(column) / len(members) for column in columns]
    centred = [[v - mean for v in column] for column, mean in zip(columns, means)]
    size = len(kept)
    matrix = [[sum(a * b for a, b in zip(centred[min(i, j)], centred[max(i, j)])) / len(members) for j in range(size)] for i in range(size)]
    a, v = [row[:] for row in matrix], [[1.0 if i == j else 0.0 for j in range(size)] for i in range(size)]
    while sum(a[i][j] ** 2 for i in range(size) for j in range(i + 1, size)) >= 1e-18:
        for p in range(size):
            for q in range(p + 1, size):
                if abs(a[p][q]) < 1e-15:
                    continue
                theta = (a[q][q] - a[p][p]) / (2 * a[p][q])
                t = (1 if theta >= 0 else -1) / (abs(theta) + math.sqrt(theta * theta + 1))
                c = 1 / math.sqrt(t * t + 1)
                s = t * c
                for k in range(size):
                    a[k][p], a[k][q] = c * a[k][p] - s * a[k][q], s * a[k][p] + c * a[k][q]
                for k in range(size):
                    a[p][k], a[q][k] = c * a[p][k] - s * a[q][k], s * a[p][k] + c * a[q][k]
                for k in range(size):
                    v[k][p], v[k][q] = c * v[k][p] - s * v[k][q], s * v[k][p] + c * v[k][q]
    order = sorted(range(size), key=lambda i: -a[i][i])[:dimensions]
    axes = embedding.orthonormalise([[v[k][i] for k in range(size)] for i in order])
    vectors = [None] * len(rows)
    for i, row in zip(members, zip(*columns)):
        vectors[i] = [sum((value - mean) * weight for value, mean, weight in zip(row, means, axis)) for axis in axes]
    return vectors, sum(a[i][i] for i in order) / sum(matrix[i][i] for i in range(size)), kept


class StepsTest(unittest.TestCase):
    def test_a_total_per_ninety_minutes_of_the_time_measured(self):
        self.assertEqual(embedding.per90(10, 450), 2.0)
        self.assertIsNone(embedding.per90(10, 0))
        self.assertIsNone(embedding.per90(None, 450))

    def test_columns_are_standardised_and_the_unusable_ones_left_out(self):
        rows = [[1.0, 5.0, None, 7.0], [2.0, 5.0, None, None], [3.0, 5.0, 1.0, 9.0], [4.0, 5.0, None, 8.0], [50.0, 5.0, None, 8.0]]
        table, kept = embedding.standardise(rows)
        # The constant column and the one measured for one player in five are left out.
        self.assertEqual(kept, [0, 3])
        column = [row[0] for row in table]
        self.assertAlmostEqual(sum(column[:4]) + column[4], sum(column), places=9)
        self.assertLessEqual(max(column), embedding.CLIP)  # 50 is clipped, it does not stretch the scale alone
        self.assertEqual(table[1][1], 0.0)  # not measured: the column's mean
        self.assertEqual(embedding.standardise([]), ([], []))

    def test_the_leading_axes_of_a_known_matrix(self):
        (first, axis), (second, other) = embedding.principal_axes([[2.0, 1.0], [1.0, 2.0]], 2)
        self.assertAlmostEqual(first, 3.0, places=9)
        self.assertAlmostEqual(second, 1.0, places=9)
        self.assertAlmostEqual(axis[0], 2 ** -0.5, places=9)
        self.assertAlmostEqual(axis[1], 2 ** -0.5, places=9)
        self.assertAlmostEqual(abs(other[0]), 2 ** -0.5, places=9)
        self.assertAlmostEqual(other[0] + other[1], 0.0, places=9)
        self.assertGreater(max(other, key=abs), 0)  # the sign is fixed: the largest term is positive

    def test_players_of_one_kind_come_out_as_neighbours(self):
        kinds, rows = squad()
        vectors, kept_share, kept = embedding.embed(rows, dimensions=4)
        self.assertEqual(len(vectors), 300)
        self.assertEqual(len(kept), 12)
        self.assertGreater(kept_share, 0.8)
        same = total = 0
        for i, vector in enumerate(vectors):
            nearest = sorted((math.dist(vector, other), j) for j, other in enumerate(vectors) if j != i)[:10]
            same += sum(kinds[j] == kinds[i] for _, j in nearest)
            total += len(nearest)
        self.assertGreater(same / total, 0.99)
        # The same table gives the same vectors.
        again, _, _ = embedding.embed(rows, dimensions=4)
        self.assertEqual(vectors, again)

    def test_the_columns_give_the_digits_of_the_loops_they_replaced(self):
        rng = random.Random(5)
        for count, seed in ((embedding.MIN_PLAYERS, 2), (2 * embedding.BLOCK, 3), (2 * embedding.BLOCK + 1, 4)):
            _, rows = squad(count, seed)
            for i, row in enumerate(rows):
                row += [row[0], 7.0, rng.random() * 1e-9, rng.random() * 10 ** rng.uniform(0, 12)]  # twice the same, constant, tiny, far apart
                if i % 9 == 0:
                    row[rng.randrange(16)] = rng.choice((None, math.nan, math.inf, -math.inf))
                if i % 50 == 0:
                    row[:3] = [None] * 3  # not placed
            for scale in (1e308, 1.0):  # a spread that overflows, then none
                rows[1][5] *= scale
                self.assertEqual(repr(embedding.embed(rows, dimensions=5)), repr(by_loops(rows, 5)))
                rows[1][5] = 3.0

    def test_a_column_adds_up_as_python_adds_it(self):
        import numpy as np

        rng = random.Random(6)
        far = [[rng.gauss(0, 1) * 10 ** rng.uniform(-12, 12) for _ in range(7)] for _ in range(3 * embedding.BLOCK + 5)]
        times = [rng.gauss(0, 1) for _ in far]
        far[0][0], far[1][1], far[2][1] = -0.0, 1e308, 1e308  # an infinite total stays infinite, not NaN
        with np.errstate(over="ignore", invalid="ignore"):
            self.assertEqual(repr(embedding._sums(np.array(far)).tolist()), repr([sum(column) for column in zip(*far)]))
            self.assertEqual(repr(embedding._sums(np.array(far), np.array(times)).tolist()),
                             repr([sum(v * t for v, t in zip(column, times)) for column in zip(*far)]))
        self.assertNotEqual(np.array(far)[:, 2:].sum(axis=0).tolist(), [sum(column) for column in list(zip(*far))[2:]])  # numpy's own: other digits

    def test_too_few_players_or_statistics_give_no_vector(self):
        _, rows = squad(count=embedding.MIN_PLAYERS - 1)
        self.assertIsNone(embedding.embed(rows, dimensions=4))
        _, rows = squad()
        self.assertIsNone(embedding.embed([row[:3] for row in rows], dimensions=4))

    def test_the_statistics_read_add_up_and_leave_discipline_out(self):
        keys = embedding.statistics()
        self.assertIn("goals", keys)
        self.assertIn("accurate_passes", keys)
        self.assertFalse(set(keys) & embedding.EXCLUDED)
        self.assertNotIn("rating", keys)  # an average, not a total
        self.assertGreater(len(keys), 60)


if __name__ == "__main__":
    unittest.main()
