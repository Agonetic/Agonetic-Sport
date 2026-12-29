"""Pair two forecasts before kickoff, score them on the same matches, and run one during play.
No queries or writes to public forecasts."""

from datetime import datetime
from math import fsum, log
from random import Random
from statistics import mean

from . import inplay
from .ml_grid import GridValidationError, validate_score_grid

VOID = ("canceled", "postponed", "abandoned", "awarded")
LAST_STOP = max(stop for stop, _ in inplay.STOPPAGE_MIX)


def valid(values):
    return (
        isinstance(values, (list, tuple))
        and len(values) == 3
        and all(type(x) in (float, int) and 0 <= x <= 1 for x in values)
        and abs(sum(values) - 1) < 1e-3
    )


def loss(p, y):
    return dict(
        log=-log(max(1e-15, p[y])),
        brier=sum((v - int(i == y)) ** 2 for i, v in enumerate(p)),
        accuracy=int(p.index(max(p)) == y),
    )


def matchnet_rates(row):
    """Freeze the grid's goal means for a private in-play projection only."""
    try:
        grid = validate_score_grid(row.get("grid"), expected_size=17)
    except GridValidationError:
        return None
    # Confirm the grid is the source of the pre-match probabilities.
    outcome = [[], [], []]
    for home, cells in enumerate(grid):
        for away, p in enumerate(cells):
            outcome[1 + (away > home) - (home > away)].append(p)
    if any(abs(fsum(bucket) - v) > 1e-8 for bucket, v in zip(outcome, row["wdl"])):
        return None
    return [
        fsum(i * fsum(cells) for i, cells in enumerate(axis))
        for axis in (grid, zip(*grid))
    ]


def regulation_score(m):
    """The final score of a match settled in regulation, else None."""
    goals = [m.get(k) for k in ("score_home", "score_away")]
    if (
        m["status"] == "finished"
        and not m.get("has_playoff")
        and m.get("score_penalty_home") is None
        and m.get("score_penalty_away") is None
        and all(type(x) is int and 0 <= x < 100 for x in goals)
    ):
        return goals
    return None


def pair(m, row, now, kickoff):
    if (
        m["status"] != "not_started"
        or not row
        or not now < kickoff
        or (m["id"], m["home_team"]["id"], m["away_team"]["id"], kickoff)
        != (
            row["fixture_id"],
            row["home"],
            row["away"],
            datetime.fromisoformat(row["kickoff"]),
        )
        or datetime.fromisoformat(row["issued"]) > now
        or not valid(row["wdl"])
    ):
        return None
    values = [(m.get("forecast") or {}).get(k) for k in ("home", "draw", "away")]
    if not valid(values):
        return None
    rates = [(m.get("rates") or {}).get(k) for k in ("home", "away")]
    if not all(type(v) in (int, float) and 0 < v < 100 for v in rates):
        rates = None
    return dict(
        at=now.isoformat(),
        key=row["key"],
        issued=row["issued"],
        source=row["source"],
        release=row["release"],
        rates=rates,
        current=[x / sum(values) for x in values],
        matchnet=row["wdl"],
        matchnet_rates=matchnet_rates(row),
    )


def running_projection(rates, phase, minute, added, state, model):
    """Extend only a verified in-play observation, never a settled result."""
    if not rates:
        return None

    def project(at, extra=0, scale=1):
        return list(
            inplay.ctmc_outcome(
                rates[0] * scale, rates[1] * scale, at, *state, model, added=extra
            )
        )

    if minute == 90:
        # At +7 the conditional mixture has one minute left. Outside its
        # support keep a positive fraction of that minute while play continues.
        final_step = LAST_STOP - 1
        if added > final_step:
            return project(90, final_step, 1 / (1 + added - final_step))
        return project(90, added)
    if phase == "first_half" and minute == 45:
        # The second half remains in full. Retain a diminishing share of the
        # final first-half minute until an explicit half-time break arrives.
        share = 0.5 / (1 + added)
        return [p + share * (q - p) for p, q in zip(project(45), project(44))]
    return project(minute)


def winner(home, away):
    return 0 if home > away else 2 if home < away else 1


def summarize(rows, candidate, reference="current", outcome=winner):
    scores = []
    captured = 0
    for r in rows:
        obs = r["pre"]
        if not obs or not obs.get(candidate) or r.get("excluded") or r["absent"]:
            continue
        captured += 1
        if r["score"] is None:
            continue
        y = outcome(*r["score"])
        scores.append((loss(obs[reference], y), loss(obs[candidate], y)))
    result = dict(
        stage="pre",
        model=candidate,
        n=len(scores),
        captured=captured,
        current=None,
        candidate=None,
        delta=None,
        interval=None,
    )
    if scores:
        for i, k in enumerate(("current", "candidate")):
            result[k] = {
                metric: mean(pair[i][metric] for pair in scores)
                for metric in ("log", "brier", "accuracy")
            }
        result["delta"] = {
            k: result["candidate"][k] - result["current"][k] for k in result["current"]
        }
        if len(scores) >= 5:
            rng = Random(20261216)
            result["interval"] = {}
            for metric in ("log", "brier"):
                diff = [b[metric] - a[metric] for a, b in scores]
                draws = sorted(
                    sum(rng.choices(diff, k=len(diff))) / len(diff) for _ in range(2000)
                )
                result["interval"][metric] = [draws[49], draws[1949]]
    return result
