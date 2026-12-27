"""What club-elo-v2 and Score Agonetic v11 run: the goal-margin multiplier, a league's home edge and its translation curve.

- docs/calculs/08-modeles-agonetic/05-elo-clubs-et-selections.md (§2.B.1, §2.B.3, §4)
- docs/calculs/08-modeles-agonetic/06-elo-championnats.md (§4)

`league_translation` is locked for Score Agonetic v11 and Ballon d'Or v3. The candidates that production never ran (hybrid
xG, attack and defence, League Levels v5, Davidson, Glicko) are in Agonetic-Research, with the study that measured them.
"""

from __future__ import annotations

from math import exp, log2

ELO_INITIAL = 1500.0
ELO_K = 20.0
ELO_HOME = 60.0

# RDS-calibrated Club Elo v2 (E8) production defaults:
# Warmup 2021-2022 MLE for margin normalizer; verified OOS on 79,974 club matches 2023-2026
# (-0.001690 RPS, -0.004646 1X2 Log-Loss, cal_75 = 1.0099).
CLUB_MARGIN_LAM = 0.5
CLUB_MARGIN_A = -1.7686
CLUB_MARGIN_B = 0.6031
POOLED_HOME_PRIOR = 250.0
POOLED_HOME_MIN_MATCHES = 10
POOLED_HOME_BOUNDS = (15.0, 115.0)
POOLED_HOME_BASE_EDGE = 0.085
POOLED_HOME_SLOPE = 680.0

# Locked translation curve constants (01 §2.D, 02 §2.B, 05 §4, 06 §4.B)
TRANSLATION_ANCHOR = 1780.0
TRANSLATION_SCALE = 340.0
TRANSLATION_FLOOR = 0.35


# ---------------------------------------------------------------------------
# 1. Normalized Bounded Goal-Margin Multiplier (05 §2.B.1)
# ---------------------------------------------------------------------------


def goal_margin_raw(margin: int | float, lam: float = 0.5) -> float:
    """Bounded goal-margin factor G_lam(dg) = [log2(1 + min(|dg|, 5))]^lam (>= 1 for decisive)."""
    dg = min(abs(float(margin)), 5.0)
    if dg <= 0.0 or lam == 0.0:
        return 1.0
    return log2(1.0 + dg) ** lam


def margin_normalizer(x_winner: float, *, a: float = -1.55, b: float = 0.55) -> float:
    """Conditional expectation E[G_lam | decisive, x] = 1 + exp(a + b * clip(x, -800, 800) / 400) > 1."""
    xc = max(-800.0, min(800.0, float(x_winner))) / 400.0
    return 1.0 + exp(a + b * xc)


def normalized_margin_multiplier(
    margin: int | float,
    x_winner: float,
    *,
    lam: float = 0.5,
    a: float = -1.55,
    b: float = 0.55,
    extra_time: bool = False,
    penalties: bool = False,
) -> float:
    """Zero-bias goal-margin multiplier W_m (1.0 on draws/ET/penalties, else G_lam / gbar_lam(x))."""
    if extra_time or penalties or abs(float(margin)) <= 0.0 or lam == 0.0:
        return 1.0
    return goal_margin_raw(margin, lam) / margin_normalizer(x_winner, a=a, b=b)


# ---------------------------------------------------------------------------
# 2. Pooled Home Advantage (05 §2.B.3)
# ---------------------------------------------------------------------------


def pooled_home_advantage(
    group_mean: float,
    group_n: int | float,
    *,
    global_mean: float = ELO_HOME,
    prior_matches: float = 1500.0,
) -> float:
    """Partially pooled home advantage H_g = (n_g * H_tilde_g + 1500 * H_bar) / (n_g + 1500) (05 §2.B.3)."""
    n = max(0.0, float(group_n))
    return (n * float(group_mean) + float(prior_matches) * float(global_mean)) / (n + float(prior_matches))


def online_league_home_advantage(
    sum_edge: float,
    count: int | float,
    *,
    global_mean: float = ELO_HOME,
    prior_matches: float = POOLED_HOME_PRIOR,
    min_matches: int = POOLED_HOME_MIN_MATCHES,
    bounds: tuple[float, float] = POOLED_HOME_BOUNDS,
) -> float:
    """Strictly causal per-league shrunk home advantage from accumulated neutral-baseline home edges
    `sum(result - expected_neutral)` over `count` non-neutral matches."""
    n = float(count)
    if n < float(min_matches):
        return float(global_mean)
    raw = float(global_mean) + POOLED_HOME_SLOPE * ((float(sum_edge) / n) - POOLED_HOME_BASE_EDGE)
    h_est = max(float(bounds[0]), min(float(bounds[1]), raw))
    return pooled_home_advantage(h_est, n, global_mean=global_mean, prior_matches=prior_matches)


# ---------------------------------------------------------------------------
# 3. Locked League Translation Curve (05 §4, 06 §4)
# ---------------------------------------------------------------------------


def league_translation(elo: float) -> float:
    """Asymmetric positive-excess translation curve tau(elo) (anchor 1780, scale 340, floor 0.35)."""
    gap = max(0.0, TRANSLATION_ANCHOR - float(elo))
    return max(TRANSLATION_FLOOR, exp(-((gap / TRANSLATION_SCALE) ** 2)))
