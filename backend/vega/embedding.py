"""Players' whole statistical profile as a short vector, for "players like him".

Every additive statistic of a player's season, per 90 minutes, is standardised across
the season's players; the principal axes of that table (the directions along which
players differ the most) are learnt from the data, and each player is placed on the
first DIMENSIONS of them. Two players close in that space have the same kind of season
across every statistic at once, not on a hand-picked list of them
(docs/calculs/05-joueurs/04-similarite-radar-et-traits.md).

Nothing here knows a player's position: that neighbours share it is the check of the
method, not one of its inputs.

A player is placed only when the source measured at least MIN_KNOWN of the statistics kept
(VI-23 B8, calculation audit of 16 November 2026, finding 13d): a statistic not measured
takes the season's mean, and a profile mostly made of means would sit near the centre for no
reason of its own (two empty profiles were identical, at distance 0). The players placed
and the statistics kept are found together (eligible), the axes are learnt from the placed
players only, and any two of them share at least 80 % of the statistics as observations.
A value is known when it is a finite number: NaN and infinities are missing, like None
(coordinator's interim review, 17 Nov 2026), and a bad input never publishes a degenerate
geometry (the guards of embed).
"""

from math import isfinite, sqrt
from operator import mul

from .metric_catalog import PLAYER_METRICS

MODEL_VERSION = "profile-embedding-v3"  # v3: orthonormal PCA axes + GK/outfield and H/F subspace separation
DIMENSIONS = 10
MIN_MINUTES = 450  # a season shorter than five matches says too little
MIN_PLAYERS = 200  # below, no axes are learnt
MIN_COVERAGE = 0.6  # a statistic measured for fewer of the players is left out
MIN_KNOWN = (9, 10)  # a player measured on fewer of the statistics kept than 9 in 10 is not placed
CLIP = 3.0  # standard deviations: one extreme statistic does not place a player alone
_ARRAY_MIN_CELLS = 100_000  # small or sparse groups need not pay for loading NumPy
# Not a way of playing: discipline, own goals, penalties and what only a few matches carry.
EXCLUDED = frozenset({
    "own_goals", "yellow_cards", "red_cards", "penalties_won", "penalties_missed", "penalties_scored",
    "penalties_conceded", "penalties_saved", "shootout_penalties_saved", "errors_led_to_goal", "errors_led_to_shot",
    "fantasy_points",
})
# In a match it does not follow, the source gives a goal to its scorer, an assist to its passer, and nothing to the others:
# over all his minutes, as on the site (dashboard/shared/named-figures.js).
NAMED = frozenset({"goals", "assists"})
LONGEST_MATCH = 120  # minutes; where the source gives more on average, those of the matches that gave the number
# A competition the source names as a women's one: its players are compared among themselves.
WOMEN = r"\mwomen"


def known(value):
    """A measured value: a finite number (None, NaN and infinities are not)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def per90(total, minutes):
    """A season total per 90 minutes of the time it was measured on; None when unmeasured."""
    return 90.0 * total / minutes if total is not None and minutes else None


def standardise(rows):
    """Columns of `rows` (lists of numbers or None) as z-scores clipped to ±CLIP.

    Returns (table, kept): `kept` are the indexes of the columns used, those measured for
    at least MIN_COVERAGE of the rows and that vary. A value not measured (not a finite
    number) takes the column's mean (0 once standardised): it says nothing either way.
    """
    width = len(rows[0]) if rows else 0
    columns, kept = [], []
    for j in range(width):
        values = [row[j] for row in rows]
        scale = _scale(values)
        if scale is None:
            continue
        mean, spread = scale
        columns.append([max(-CLIP, min(CLIP, (v - mean) / spread)) if known(v) else 0.0 for v in values])
        kept.append(j)
    return [list(row) for row in zip(*columns)] if columns else [], kept


def _scale(values, *, finite=None):
    """A column's (mean, spread) over its known values, or None when it is measured for fewer
    than MIN_COVERAGE of the rows (or two of them), does not vary, or has moments that are not
    finite (a value so large that its square overflows)."""
    measured = [v for v in values if known(v)] if finite is None else values[finite]
    if len(measured) < MIN_COVERAGE * len(values) or len(measured) < 2:
        return None
    mean = sum(measured if finite is None else memoryview(measured)) / len(measured)
    if not isfinite(mean):
        return None
    if finite is None:
        squares = ((v - mean) * (v - mean) for v in measured)
    else:
        gap = measured - mean
        squares = memoryview(gap * gap)
    spread = sqrt(sum(squares) / len(measured))
    return (mean, spread) if isfinite(spread) and spread > 1e-12 else None


def eligible(rows):
    """The rows placed and the columns read, found together: (members, kept).

    The columns kept are those standardise keeps on the members (measured for MIN_COVERAGE of
    them, and varying); a member must know MIN_KNOWN of the columns kept. Leaving out the rows
    that do not can leave a column under MIN_COVERAGE, which changes what the others must
    know: the two steps are repeated until no row leaves. The rows only ever leave, so the
    result is reached in a few rounds and depends on the table alone. With 9 of 10 columns
    known each, two members share at least 8 of 10 as observations."""
    width = len(rows[0]) if rows else 0
    members = list(range(len(rows)))
    need, of = MIN_KNOWN
    while True:
        kept = [j for j in range(width) if _scale([rows[i][j] for i in members]) is not None]
        left = [i for i in members if of * sum(known(rows[i][j]) for j in kept) >= need * len(kept)]
        if len(left) == len(members):
            return members, kept
        members = left


def covariance(table):
    """The columns' covariance matrix (the columns are centred near 0 already)."""
    count = len(table)
    columns = list(zip(*table))
    means = [sum(column) / count for column in columns]
    centred = [[v - mean for v in column] for column, mean in zip(columns, means)]
    return _covariance(centred, count), means


def _covariance(centred, count, *, arrays=False):
    size = len(centred)
    matrix = [[0.0] * size for _ in range(size)]
    for i in range(size):
        for j in range(i, size):
            products = memoryview(centred[i] * centred[j]) if arrays else map(mul, centred[i], centred[j])
            matrix[i][j] = matrix[j][i] = sum(products) / count
    return matrix


def _use_arrays(rows):
    """Only per90's floats and None. Casting would accept booleans and text or round integers."""
    width = len(rows[0])
    if len(rows) * width < _ARRAY_MIN_CELLS or type(rows) not in (list, tuple):
        return False
    count = 0
    for row in rows:
        if type(row) not in (list, tuple) or len(row) != width:
            return False
        for value in row:
            if value is not None:
                if type(value) is not float:
                    return False
                count += 1
    return count >= _ARRAY_MIN_CELLS


def _array_fit(rows, dimensions):
    """Eligibility, standardisation and covariance for the worker's float/None table.

    Only elementwise float arithmetic runs in NumPy. A memoryview of doubles yields Python
    floats, so sum keeps exactly the scalar order and rounding (including covariance).
    A matrix product or a NumPy reduction can change even the signs of the axes.
    """
    import numpy as np

    values = np.asarray(rows, dtype=np.float64)  # None becomes NaN
    members = np.arange(len(rows))
    need, of = MIN_KNOWN
    # A squared deviation can overflow. _scale discards that statistic.
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        finite = np.isfinite(values)
        while len(members) >= MIN_PLAYERS:
            scales = {}
            for j, column in enumerate(values.T):
                scale = _scale(column, finite=finite[:, j])
                if scale is not None:
                    scales[j] = scale
            kept = list(scales)
            left = of * finite[:, kept].sum(axis=1) >= need * len(kept)
            if left.all():
                break
            values, finite, members = values[left], finite[left], members[left]
        else:
            return None
        if len(kept) < dimensions:
            return None

        # Reuse the scales of the final round. The mean after clipping can be nonzero.
        centred = np.zeros((len(kept), len(members)))
        for column, j in zip(centred, kept):
            mean, spread = scales[j]
            mask = finite[:, j]
            column[mask] = np.clip((values[mask, j] - mean) / spread, -CLIP, CLIP)
            column -= sum(memoryview(column)) / len(members)
        matrix = _covariance(centred, len(members), arrays=True)
    # Stream Python floats by player, without a second copy of the full table.
    return members.tolist(), kept, matrix, zip(*map(memoryview, centred))


def orthonormalise(axes, tol=1e-12):
    """Modified Gram-Schmidt orthonormalization guaranteeing |v_i · v_j - delta_ij| < 1e-9."""
    out = []
    for raw in axes:
        v = [float(x) for x in raw]
        for u in out:
            proj = sum(a * b for a, b in zip(v, u))
            v = [a - proj * b for a, b in zip(v, u)]
        norm = sqrt(sum(x * x for x in v))
        if norm <= tol:
            continue
        v = [x / norm for x in v]
        lead = max(range(len(v)), key=lambda k: abs(v[k]))
        if v[lead] < 0:
            v = [-x for x in v]
        out.append(v)
    return out


def principal_axes(matrix, dimensions):
    """The `dimensions` leading eigenvectors of a symmetric matrix (cyclic Jacobi +
    Modified Gram-Schmidt orthonormalization), each with its eigenvalue, the largest first."""
    size = len(matrix)
    a = [row[:] for row in matrix]
    v = [[1.0 if i == j else 0.0 for j in range(size)] for i in range(size)]
    for _ in range(100):
        off = sum(a[i][j] ** 2 for i in range(size) for j in range(i + 1, size))
        if off < 1e-18:
            break
        for p in range(size):
            for q in range(p + 1, size):
                if abs(a[p][q]) < 1e-15:
                    continue
                theta = (a[q][q] - a[p][p]) / (2 * a[p][q])
                t = (1 if theta >= 0 else -1) / (abs(theta) + sqrt(theta * theta + 1))
                c = 1 / sqrt(t * t + 1)
                s = t * c
                for k in range(size):
                    akp, akq = a[k][p], a[k][q]
                    a[k][p], a[k][q] = c * akp - s * akq, s * akp + c * akq
                for k in range(size):
                    apk, aqk = a[p][k], a[q][k]
                    a[p][k], a[q][k] = c * apk - s * aqk, s * apk + c * aqk
                for k in range(size):
                    vkp, vkq = v[k][p], v[k][q]
                    v[k][p], v[k][q] = c * vkp - s * vkq, s * vkp + c * vkq
    order = sorted(range(size), key=lambda i: -a[i][i])[:dimensions]
    raw = [[v[k][i] for k in range(size)] for i in order]
    ortho = orthonormalise(raw)
    return [(a[order[idx]][order[idx]], axis) for idx, axis in enumerate(ortho)]


def embed_by_subspace(rows, subspaces, dimensions=DIMENSIONS):
    """Embed players independently within each `(women, is_keeper)` subspace so goalkeepers
    and men/women cohorts never contaminate each other's principal axes.
    Returns {subspace: (indices, vectors, variance_kept, kept_columns)}."""
    buckets = {}
    for idx, sub in enumerate(subspaces):
        buckets.setdefault(sub, []).append(idx)
    out = {}
    for sub, idxs in buckets.items():
        res = embed([rows[i] for i in idxs], dimensions=dimensions)
        if res is not None:
            out[sub] = (idxs, *res)
    return out


def embed(rows, dimensions=DIMENSIONS):
    """Place each eligible row (a player's per-90 statistics, None where unmeasured) on the
    leading axes of the eligible rows. Returns (vectors, share of the variance the axes keep,
    columns used), a vector being None for a row not placed; or None below MIN_PLAYERS
    eligible rows or `dimensions` usable columns, and None rather than a vector or a share
    that is not finite."""
    if len(rows) < MIN_PLAYERS:
        return None
    if _use_arrays(rows):
        fit = _array_fit(rows, dimensions)
        if fit is None:
            return None
        members, kept, matrix, centred = fit
    else:
        members, kept = eligible(rows)
        if len(members) < MIN_PLAYERS or len(kept) < dimensions:
            return None
        table, kept = standardise([rows[i] for i in members])
        matrix, means = covariance(table)
        centred = ([v - m for v, m in zip(row, means)] for row in table)
    axes = principal_axes(matrix, dimensions)
    total = sum(matrix[i][i] for i in range(len(matrix)))
    vectors = [None] * len(rows)
    for i, row in zip(members, centred):
        vectors[i] = [sum(map(mul, row, axis)) for _, axis in axes]
    share = sum(value for value, _ in axes) / total if total else 0.0
    if not isfinite(share) or not all(isfinite(x) for i in members for x in vectors[i]):
        return None
    return vectors, share, kept


def statistics():
    """The season totals read: every statistic that adds up over matches, less EXCLUDED."""
    return [metric.key for metric in PLAYER_METRICS if metric.rule == "sum" and metric.key not in EXCLUDED]


def refresh(conn, season):
    """Place the season's eligible players (MIN_MINUTES or more, all competitions together,
    measured on MIN_KNOWN of the statistics kept) on subspace-separated principal axes
    (outfield vs goalkeeper, and men vs women whenever each gender cohort reaches MIN_PLAYERS);
    returns the number of players placed.

    Read, compute, write: no transaction is open while the axes are computed."""
    keys = statistics()
    columns = ", ".join(f"sum(s.{key}_sum), sum(s.{key}_min)" for key in keys)
    rows = conn.execute(
        f"""SELECT s.player_id, sum(s.minutes)::integer, bool_and(c.name ~* %(women)s),
              coalesce(bool_or(p.position = 'goalkeeper'), false) AS is_gk, {columns}, sum(s.appearances)::integer
            FROM agg.player_season_stats s
            JOIN core.competition_seasons cs ON cs.id = s.competition_season_id
            JOIN core.competitions c ON c.id = cs.competition_id
            LEFT JOIN agg.player_level p ON p.season_id = s.season_id AND p.player_id = s.player_id
            WHERE s.season_id = %(season)s GROUP BY s.player_id HAVING sum(s.minutes) >= %(minutes)s ORDER BY s.player_id""",
        {"season": season, "minutes": MIN_MINUTES, "women": WOMEN},
    ).fetchall()
    matrix = [[per90(row[4 + 2 * i], row[1] if key in NAMED and row[1] <= LONGEST_MATCH * row[-1] else row[5 + 2 * i])
               for i, key in enumerate(keys)] for row in rows]
    raw_sub = [(bool(row[2]), "goalkeeper" if row[3] else "outfield") for row in rows]
    counts = {}
    for key in raw_sub:
        counts[key] = counts.get(key, 0) + 1
    # Split (women, subspace) only when both gender cohorts in that subspace reach MIN_PLAYERS;
    # always keep goalkeeper strictly separate from outfield.
    sub_split_gender = {}
    for sub_name in ("outfield", "goalkeeper"):
        men_n = counts.get((False, sub_name), 0)
        women_n = counts.get((True, sub_name), 0)
        sub_split_gender[sub_name] = (men_n >= MIN_PLAYERS and women_n >= MIN_PLAYERS)
    subspace_keys = [
        k if sub_split_gender[k[1]] else (None, k[1])
        for k in raw_sub
    ]
    fitted = embed_by_subspace(matrix, subspace_keys)
    placed = []
    weighted_share = 0.0
    max_kept = 0
    for (_, sub_name), (idxs, vectors, kept_share, kept) in fitted.items():
        n_placed = 0
        for local_i, global_i in enumerate(idxs):
            vec = vectors[local_i]
            if vec is not None:
                row = rows[global_i]
                placed.append((row[0], row[1], bool(row[2]), sub_name, vec))
                n_placed += 1
        if n_placed > 0:
            weighted_share += n_placed * kept_share
            max_kept = max(max_kept, len(kept))
    with conn.transaction():
        conn.execute("DELETE FROM agg.player_embeddings WHERE season_id = %s", (season,))
        conn.execute("DELETE FROM agg.embedding_models WHERE season_id = %s", (season,))
        if not placed:
            return 0
        conn.execute(
            "INSERT INTO agg.embedding_models(season_id, version, players, statistics, variance_kept) VALUES (%s, %s, %s, %s, %s)",
            (season, MODEL_VERSION, len(placed), max_kept, weighted_share / len(placed)),
        )
        names = ", ".join(f"e{i + 1}" for i in range(DIMENSIONS))
        with conn.cursor().copy(f"COPY agg.player_embeddings(season_id, player_id, minutes, women, subspace, {names}) FROM STDIN") as copy:
            for player, minutes, women, sub_name, vector in placed:
                copy.write_row((season, player, minutes, women, sub_name, *vector))
    return len(placed)
