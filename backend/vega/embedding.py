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

from .metric_catalog import PLAYER_METRICS

MODEL_VERSION = "profile-embedding-v3"  # v3: orthonormal PCA axes + GK/outfield and H/F subspace separation
DIMENSIONS = 10
MIN_MINUTES = 450  # a season shorter than five matches says too little
MIN_PLAYERS = 200  # below, no axes are learnt
MIN_COVERAGE = 0.6  # a statistic measured for fewer of the players is left out
MIN_KNOWN = (9, 10)  # a player measured on fewer of the statistics kept than 9 in 10 is not placed
CLIP = 3.0  # standard deviations: one extreme statistic does not place a player alone
BLOCK = 256  # rows added up at a time (_sums): any number gives the same digits
# Not a way of playing: discipline, own goals, penalties and what only a few matches carry.
EXCLUDED = frozenset({
    "own_goals", "yellow_cards", "red_cards", "penalties_won", "penalties_missed", "penalties_scored",
    "penalties_conceded", "penalties_saved", "shootout_penalties_saved", "errors_led_to_goal", "errors_led_to_shot",
    "fantasy_points",
})
# A competition the source names as a women's one: its players are compared among themselves.
WOMEN = r"\mwomen"


def per90(total, minutes):
    """A season total per 90 minutes of the time it was measured on; None when unmeasured."""
    return 90.0 * total / minutes if total is not None and minutes else None


def _columns(rows):
    """The rows as a numpy table: (values, measured), a value not measured (None, NaN or an infinity) being 0 in the first."""
    import numpy as np

    values = np.array(rows, dtype=float).reshape(len(rows), len(rows[0]) if rows else 0)  # None becomes NaN
    measured = np.isfinite(values)
    return np.where(measured, values, 0.0), measured


def _sums(table, times=None):
    """The sum of each column of a numpy table (each row first multiplied by its number of `times`), to the last digit
    what Python's sum() gives of it from the first row down.

    sum() keeps, beside the running total, what each addition of two floats lost, and adds it back at the end (Neumaier,
    since Python 3.12). Here the same additions are made in the same order, on every column at once; numpy's own sum()
    adds in another order, and its last digits change with the processor. BLOCK rows at a time: they stay in the
    processor's memory."""
    import numpy as np

    total, lost = np.zeros((2, 1, table.shape[1]))
    for start in range(0, len(table), BLOCK):
        part = table[start:start + BLOCK]
        if times is not None:
            part = part * times[start:start + BLOCK, None]
        run = np.add.accumulate(np.concatenate((total, part)), axis=0)
        before, after = run[:-1], run[1:]
        added = after - before
        lost = np.add.accumulate(np.concatenate((lost, (before - (after - added)) + (part - added))), axis=0)[-1:]
        total = run[-1:]
    return np.where(np.isfinite(lost), total + lost, total)[0]


def _scales(values, measured):
    """The columns used, and each column's mean and spread over its known values. Left out: measured for fewer than
    MIN_COVERAGE of the rows (or two of them), not varying, or with moments that are not finite (a value so large that its
    square overflows)."""
    import numpy as np

    count = measured.sum(axis=0)
    with np.errstate(all="ignore"):  # a column left out may divide by zero or overflow
        mean = _sums(values) / count
        gap = np.where(measured, values - mean, 0.0)
        spread = np.sqrt(_sums(gap * gap) / count)
    used = (count >= MIN_COVERAGE * len(values)) & (count >= 2) & np.isfinite(mean) & np.isfinite(spread) & (spread > 1e-12)
    return np.flatnonzero(used), mean, spread


def _standardised(values, measured):
    import numpy as np

    kept, mean, spread = _scales(values, measured)
    scores = np.clip((values[:, kept] - mean[kept]) / spread[kept], -CLIP, CLIP)
    return np.where(measured[:, kept], scores, 0.0), kept


def standardise(rows):
    """Columns of `rows` (lists of numbers or None) as z-scores clipped to ±CLIP.

    Returns (table, kept): `kept` are the indexes of the columns used, those measured for
    at least MIN_COVERAGE of the rows and that vary. A value not measured (not a finite
    number) takes the column's mean (0 once standardised): it says nothing either way.
    """
    if not rows or not rows[0]:
        return [], []
    table, kept = _standardised(*_columns(rows))
    return table.tolist() if len(kept) else [], kept.tolist()


def _eligible(values, measured):
    import numpy as np

    members = np.arange(len(values))
    need, of = MIN_KNOWN
    while len(members):
        kept = _scales(values[members], measured[members])[0]
        left = members[of * measured[np.ix_(members, kept)].sum(axis=1) >= need * len(kept)]
        if len(left) == len(members):
            return members, kept
        members = left
    return members, members


def eligible(rows):
    """The rows placed and the columns read, found together: (members, kept).

    The columns kept are those standardise keeps on the members (measured for MIN_COVERAGE of
    them, and varying); a member must know MIN_KNOWN of the columns kept. Leaving out the rows
    that do not can leave a column under MIN_COVERAGE, which changes what the others must
    know: the two steps are repeated until no row leaves. The rows only ever leave, so the
    result is reached in a few rounds and depends on the table alone. With 9 of 10 columns
    known each, two members share at least 8 of 10 as observations."""
    members, kept = _eligible(*_columns(rows))
    return members.tolist(), kept.tolist()


def covariance(table):
    """The columns' covariance matrix (the columns are centred near 0 already), and their means."""
    import numpy as np

    table = np.asarray(table, dtype=float)
    count, size = table.shape
    means = _sums(table) / count
    centred = table - means
    matrix = np.empty((size, size))
    for i in range(size):
        matrix[i, i:] = matrix[i:, i] = _sums(centred[:, i:], centred[:, i]) / count
    return matrix, means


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
    import numpy as np

    size = len(matrix)
    # A row holds a column of the matrix, then the axis it is turning into.
    both = np.hstack((np.array(matrix, dtype=float).T, np.eye(size)))
    a = both[:, :size].T
    columns, rows = list(both), list(a)
    for _ in range(100):
        off = sum(x ** 2 for x in a[np.triu_indices(size, 1)].tolist())
        if off < 1e-18:
            break
        for p in range(size):
            for q in range(p + 1, size):
                apq = a.item(p, q)
                if abs(apq) < 1e-15:
                    continue
                theta = (a.item(q, q) - a.item(p, p)) / (2 * apq)
                t = (1 if theta >= 0 else -1) / (abs(theta) + sqrt(theta * theta + 1))
                c = 1 / sqrt(t * t + 1)
                s = t * c
                # The columns p and q turned, with their axes, then the rows.
                for x, y in ((columns[p], columns[q]), (rows[p], rows[q])):
                    x[:], y[:] = c * x - s * y, s * x + c * y
    order = sorted(range(size), key=lambda i: -a[i, i])[:dimensions]
    raw = [columns[i][size:].tolist() for i in order]
    ortho = orthonormalise(raw)
    return [(a.item(order[idx], order[idx]), axis) for idx, axis in enumerate(ortho)]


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
    values, measured = _columns(rows)
    members, kept = _eligible(values, measured)
    if len(members) < MIN_PLAYERS or len(kept) < dimensions:
        return None
    # The same columns as _eligible's: _standardised keeps them on the same rows.
    table, kept = _standardised(values[members], measured[members])
    matrix, means = covariance(table)
    axes = principal_axes(matrix, dimensions)
    total = sum(matrix.diagonal().tolist())
    places = [_sums(((table - means) * axis).T).tolist() for _, axis in axes]
    vectors = [None] * len(rows)
    for i, vector in zip(members.tolist(), zip(*places)):
        vectors[i] = list(vector)
    share = sum(value for value, _ in axes) / total if total else 0.0
    if not isfinite(share) or not all(isfinite(x) for place in places for x in place):
        return None
    return vectors, share, kept.tolist()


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
              coalesce(bool_or(p.position = 'goalkeeper'), false) AS is_gk, {columns}
            FROM agg.player_season_stats s
            JOIN core.competition_seasons cs ON cs.id = s.competition_season_id
            JOIN core.competitions c ON c.id = cs.competition_id
            LEFT JOIN agg.player_level p ON p.season_id = s.season_id AND p.player_id = s.player_id
            WHERE s.season_id = %(season)s GROUP BY s.player_id HAVING sum(s.minutes) >= %(minutes)s ORDER BY s.player_id""",
        {"season": season, "minutes": MIN_MINUTES, "women": WOMEN},
    ).fetchall()
    matrix = [[per90(row[4 + 2 * i], row[5 + 2 * i]) for i in range(len(keys))] for row in rows]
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
