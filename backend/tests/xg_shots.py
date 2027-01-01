"""Known-model shots for the fit and constraint tests."""

from math import atan2, hypot

from vega import xg

BODIES = ("right_foot", "left_foot", "header", "other")
SITUATIONS = ("regular_play", *xg.SITUATIONS)


def geometry(dx, dy):
    """Distance and angle as the SQL scores them, dx the metres to the goal line."""
    angle = max(0.0, atan2(xg.GOAL_WIDTH * max(dx, 0.01), dx * dx + dy * dy - (xg.GOAL_WIDTH / 2) ** 2))
    return hypot(dx, dy), angle


def shot_bins(coefficients, *, shots_per_bin=40, long_range=False):
    if len(coefficients) != len(xg.TERMS):
        raise ValueError("one coefficient per xG term required")
    reach = (2, 5, 8, 11, 15, 20, 26, 33)
    if long_range:
        reach += (45, 60, 75, 90)
    rows = []
    for i, situation in enumerate(SITUATIONS):
        for j, body in enumerate(BODIES):
            for dx in reach:
                for dy in (0, 4, 9, 15):
                    distance, angle = geometry(dx, dy)
                    n = shots_per_bin + 3 * ((i + j + dx + dy) % 5)
                    p = xg.probability(coefficients, xg.features(situation, body, distance, angle))
                    rows.append((situation, body, distance, angle, n, n * p))
    return rows
