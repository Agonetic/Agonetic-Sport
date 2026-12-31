"""Cumulative match scores. A shoot-out has a separate tally, even in a return leg."""

SCORE_PHASES = ("score", "score_ht", "score_90", "score_et", "penalty_score")
SCORE_FIELDS = tuple(f"{side}_{phase}" for phase in SCORE_PHASES for side in ("home", "away"))


def consistent(scores):
    """Validate the known cells without deducing any phase from another."""
    final, half, ninety, extra, kicks = (scores[i:i + 2] for i in range(0, 10, 2))
    if None in final and any(v is not None for v in (*ninety, *extra, *kicks)):
        return False
    for i in (0, 1):
        if extra[i] is not None and final[i] is not None and extra[i] != final[i]:
            return False
        goals = [p[i] for p in (half, ninety, final) if p[i] is not None]
        if goals != sorted(goals):
            return False
    if None not in kicks:
        # If both aggregates required a tie-breaker, each side added the
        # same number in extra time. Neither leg alone has to be level.
        if kicks[0] == kicks[1]:
            return False
        if None not in (*ninety, *final) and ninety[0] - ninety[1] != final[0] - final[1]:
            return False
    elif not any(v is not None for v in (*extra, *kicks)) and None not in (*ninety, *final) and ninety != final:
        return False
    return True


def combine(left, right):
    """A missing pair can be supplied by the other sheet. Two fragments never form a pair."""
    for sheet in (left, right):
        if any((sheet[i] is None) != (sheet[i + 1] is None) for i in range(0, 10, 2)):
            return False
    if any(a is not None and b is not None and a != b for a, b in zip(left, right, strict=True)):
        return False
    return consistent(tuple(a if a is not None else b for a, b in zip(left, right, strict=True)))
