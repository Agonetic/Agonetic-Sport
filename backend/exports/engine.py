"""Execute in an empty temporary directory with only the pinned dependency set."""

import json
from pathlib import Path
import sys


def run(method, model, rows):
    sys.path.insert(0, str(Path(__file__).parent / "backend"))
    if method == "forecast":
        from vega.forecast import forecast_with

        for x in rows:
            result = forecast_with(model, **x)
            yield [result[k] for k in ("home", "draw", "away")]
    elif method == "inplay":
        from vega.inplay import ctmc_outcome

        for x in rows:
            yield ctmc_outcome(*x["rates"], min(90, x["minute"]), *x["state"], model, added=max(0, x["minute"] - 90))
    elif method == "xg":
        from vega.xg import TERMS, features, probability, violations

        coefficients = model["coefficients"]
        if len(coefficients) != len(TERMS) or violations(coefficients):
            raise ValueError("invalid shot model")
        for x in rows:
            if x["penalty"]:
                yield model["penalty"]
            else:
                yield probability(coefficients, features(x["situation"], x["body"], x["distance"], x["angle"]))
    else:
        raise ValueError("unsupported method")


if __name__ == "__main__":
    print(json.dumps(list(run(*json.load(sys.stdin))), allow_nan=False))
