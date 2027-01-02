"""Independent expected points reference for the aggregate and calculator tests."""

import math


def law(a, b, n=200):
    """Independent reference of the expected-points law (FAILURE_MODES §7.4): floor 0.01,
    log-space Poisson probabilities, 200 goals a side, every outcome summed."""
    a, b = max(a, 0.01), max(b, 0.01)
    pmf = lambda l: [math.exp(-l + k * math.log(l) - math.lgamma(k + 1)) for k in range(n)]
    pa, pb = pmf(a), pmf(b)
    win = math.fsum(pa[i] * pb[j] for i in range(n) for j in range(i))
    draw = math.fsum(pa[i] * pb[i] for i in range(n))
    loss = math.fsum(pa[i] * pb[j] for i in range(n) for j in range(i + 1, n))
    return win, draw, loss, 3 * win + draw
