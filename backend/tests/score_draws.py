"""Poisson scores for the synthetic seasons built by model tests."""
from math import exp


def poisson_draw(rng, mean):
    limit, k, p = exp(-mean), 0, rng.random()
    while p > limit:
        k += 1
        p *= rng.random()
    return k
