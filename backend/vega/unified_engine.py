"""Pieces shared by Score Agonetic v11 (level.py) and Ballon d'Or v3 (award.py): the 9 positions and their
block weights, the award's stakes, the softcap, the keepers' defaults, the club prior and the covariance-normalised blend.

Specifications: docs/calculs/08-modeles-agonetic/01-score-agonetic.md and 02-ballon-dor.md.
"""

from __future__ import annotations

from functools import lru_cache
from math import sqrt, tanh
import re

import numpy as np

from .elo_v2 import league_translation  # noqa: F401 — re-exported for unified engine callers

# ---------------------------------------------------------------------------
# 1. Unified 9 Positions & Block Weight Grid (01 §3.B–C, 02 §2.E)
# ---------------------------------------------------------------------------

CENTRE_FORWARD = "centre_forward"
ATTACKING_MIDFIELDER = "attacking_midfielder"
WINGER = "winger"
WIDE_MIDFIELDER = "wide_midfielder"
CENTRAL_MIDFIELDER = "central_midfielder"
DEFENSIVE_MIDFIELDER = "defensive_midfielder"
FULL_BACK = "full_back"
CENTRE_BACK = "centre_back"
GOALKEEPER = "goalkeeper"

ROLE_BLOCK_WEIGHTS: dict[str, dict[str, float]] = {
    CENTRE_FORWARD:       {"ledger": 0.80, "progression": 0.10, "defence": 0.05,  "retention": 0.05},
    WINGER:               {"ledger": 0.80, "progression": 0.10, "defence": 0.05,  "retention": 0.05},
    ATTACKING_MIDFIELDER: {"ledger": 0.55, "progression": 0.25, "defence": 0.10,  "retention": 0.10},
    WIDE_MIDFIELDER:      {"ledger": 0.55, "progression": 0.20, "defence": 0.125, "retention": 0.125},
    FULL_BACK:            {"ledger": 0.35, "progression": 0.30, "defence": 0.25,  "retention": 0.10},
    CENTRAL_MIDFIELDER:   {"ledger": 0.35, "progression": 0.25, "defence": 0.20,  "retention": 0.20},
    DEFENSIVE_MIDFIELDER: {"ledger": 0.20, "progression": 0.20, "defence": 0.40,  "retention": 0.20},
    CENTRE_BACK:          {"ledger": 0.10, "progression": 0.15, "defence": 0.55,  "retention": 0.20},
    GOALKEEPER:           {"ledger": 0.60, "distribution": 0.20, "aerial": 0.10,  "depth": 0.10},
}


# ---------------------------------------------------------------------------
# 2. Match Stakes Table (Ballon d'Or) & KO Playoff Parsing
# ---------------------------------------------------------------------------

AWARD_STAKES: dict[str, dict[str, float]] = {
    "world_cup":            {"round_of_32": 1.15, "round_of_16": 1.40, "quarter_final": 1.75, "semi_final": 2.15, "final": 2.75},
    "champions_league":     {"round_of_32": 1.15, "round_of_16": 1.35, "quarter_final": 1.65, "semi_final": 2.00, "final": 2.50},
    "euro":                 {"round_of_16": 1.25, "quarter_final": 1.55, "semi_final": 1.85, "final": 2.30},
    "copa_america":         {"round_of_16": 1.25, "quarter_final": 1.55, "semi_final": 1.85, "final": 2.30},
    "europa_league":        {"round_of_32": 1.05, "round_of_16": 1.10, "quarter_final": 1.25, "semi_final": 1.45, "final": 1.75},
    "copa_libertadores":    {"round_of_32": 1.05, "round_of_16": 1.10, "quarter_final": 1.25, "semi_final": 1.45, "final": 1.75},
    "club_world_cup":       {"round_of_32": 1.05, "round_of_16": 1.10, "quarter_final": 1.25, "semi_final": 1.45, "final": 1.75},
    "conference_league":    {"round_of_16": 1.05, "quarter_final": 1.10, "semi_final": 1.25, "final": 1.45},
    "nations_league":       {"round_of_16": 1.05, "quarter_final": 1.10, "semi_final": 1.25, "final": 1.45},
    "afcon":                {"round_of_16": 1.05, "quarter_final": 1.10, "semi_final": 1.25, "final": 1.45},
    "asian_cup":            {"round_of_16": 1.05, "quarter_final": 1.10, "semi_final": 1.25, "final": 1.45},
    "gold_cup":             {"round_of_16": 1.05, "quarter_final": 1.10, "semi_final": 1.25, "final": 1.45},
    "national_cup":         {"semi_final": 1.05, "final": 1.15},
}

_QUAL_RE = re.compile(r"qualif|prelim|group|league\s+phase|(?:3rd|third)\s+place|petite\s+finale", re.I)
_FINAL_RE = re.compile(r"(?:^|[^a-z])final(?:e)?(?:$|[^a-z])", re.I)
_SEMI_RE = re.compile(r"semi|demi|1/2", re.I)
_QUARTER_RE = re.compile(r"quarter|quart|1/4", re.I)
_R16_RE = re.compile(r"round\s+of\s+16|last\s+16|huiti[eè]me|1/8", re.I)
_R32_RE = re.compile(r"round\s+of\s+32|last\s+32|seizi[eè]me|1/16|knockout\s+round\s+play[- ]?offs?|barrages?\s+ko", re.I)


def stake_round_key(stage: str | None, round_name: str | None) -> str | None:
    """Map `(stage, round_name)` to canonical KO stake tier, recognizing KO round play-offs as `round_of_32`
    while strictly excluding preliminary qualifying rounds and 3rd-place matches (01 §2.B, 02 §2.A)."""
    st = (stage or "").strip().lower()
    nm = (round_name or "").strip()
    if st in ("qualifying", "group", "regular") or _QUAL_RE.search(re.sub(r"[_\u2010-\u2015-]", " ", nm)):
        return None
    if st in ("final", "semi_final", "quarter_final", "round_of_16", "round_of_32"):
        return st
    if nm:
        if _SEMI_RE.search(nm):
            return "semi_final"
        if _QUARTER_RE.search(nm):
            return "quarter_final"
        if _R16_RE.search(nm):
            return "round_of_16"
        if _R32_RE.search(nm):
            return "round_of_32"
        if _FINAL_RE.search(nm):
            return "final"
    if st in ("playoff", "playoffs", "knockout_playoff"):
        return "round_of_32"
    return None


def award_match_stake(family: str | None, stage: str | None, round_name: str | None) -> float:
    """Full Ballon d'Or KO stake multiplier a_m (02 §2.A)."""
    if not family or family not in AWARD_STAKES:
        return 1.0
    rk = stake_round_key(stage, round_name)
    return AWARD_STAKES[family].get(rk, 1.0) if rk else 1.0


# ---------------------------------------------------------------------------
# 3. Symmetric C1-Smooth Softcap (01 §3.B)
# ---------------------------------------------------------------------------

SOFTCAP_THRESHOLD = 2.5
SOFTCAP_LIMIT = 4.0


def softcap(x: float, *, t: float = SOFTCAP_THRESHOLD, limit: float = SOFTCAP_LIMIT) -> float:
    """Symmetric C1-smooth tail compression: 1:1 on [-t, +t], smooth tanh approach to +-limit beyond."""
    val = float(x)
    ax = abs(val)
    if ax <= t:
        return val
    span = limit - t
    comp = t + span * tanh((ax - t) / span)
    return comp if val >= 0.0 else -comp


# ---------------------------------------------------------------------------
# 4. Goalkeeper Defaults & Club Prior (01 §3.A, §4.2)
# ---------------------------------------------------------------------------

GK_DEFAULT_V90_REF = 0.56
GK_DEFAULT_V0 = 55.0


def club_prior_v11(
    league_c: float,
    dom_c: float,
    league_elo: float,
    club_minute_share: float = 1.0,
    *,
    psi: float = 5.0,
) -> float:
    """Score Agonetic v11 light club context prior (PSI = 5.0, league-gated positive dominance 0.25..0.85) (01 §4.2)."""
    if dom_c > 0.0:
        frac = max(0.0, min(1.0, (float(league_elo) - 1400.0) / 300.0))
        w_dom = 0.25 + 0.60 * frac
    else:
        w_dom = 0.85
    return float(club_minute_share) * float(psi) * (float(league_c) + w_dom * float(dom_c))


# ---------------------------------------------------------------------------
# 5. Covariance-Normalised Blend
# ---------------------------------------------------------------------------


@lru_cache(maxsize=32)
def _projected_variance(weights, rows):
    """A positive projection alone can hide a negative eigenvalue in another direction."""
    sigma = np.asarray(rows, dtype=float)
    if not np.isfinite(sigma).all() or not np.array_equal(sigma, sigma.T):
        return 0.0
    eigenvalues = np.linalg.eigvalsh(sigma)
    if eigenvalues[0] < -1e-12 * abs(eigenvalues[-1]):
        return 0.0
    w = np.asarray(weights, dtype=float)
    return float(w @ sigma @ w)


def projected_variance(weights, cov_matrix):
    """Cache the projection by the role's frozen prices and matrix, shared by every player."""
    sigma = np.asarray(cov_matrix, dtype=float)
    if sigma.shape != (len(weights), len(weights)):
        return 0.0
    return _projected_variance(tuple(weights), tuple(map(tuple, sigma)))


def covariance_normalized_blend(
    block_z,
    weights,
    cov_matrix=None,
) -> float:
    """Combine standardized block scores with exact inter-block variance normalization:
      score = (w^T z) / sqrt(w^T Sigma w)
    Eliminates variance inflation on correlated hybrid roles (AM/W/FB) vs orthogonal roles (CB).
    Falls back cleanly to Euclidean weight norm sqrt(sum w_i^2) when cov_matrix is None or non-PSD.
    """
    z = np.asarray(block_z, dtype=float)
    w = np.asarray(weights, dtype=float)
    if z.shape != w.shape or z.size == 0:
        return 0.0
    num = float(np.dot(w, z))
    denom_sq = float(np.dot(w, w))
    if cov_matrix is not None:
        quad = projected_variance(w, cov_matrix)
        if quad > 1e-12:
            denom_sq = quad
    return num / sqrt(max(1e-12, denom_sq))

