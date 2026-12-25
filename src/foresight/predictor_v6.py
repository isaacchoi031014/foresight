"""Version 6 of the predictor: most jobs that a change cannot affect are not run.

The design is in docs/predictor/v6/method.md. The caller says which jobs are affected.
A few of the others are run first, as a check. If they show no change, the others keep
their recorded cost, and version 2 predicts the affected jobs alone. If they do, or if
nearly every job is affected, version 2 predicts all jobs. This file only calculates.
All costs are in nanodollars.
"""

import math
from collections.abc import Callable, Iterable, Set
from dataclasses import dataclass, replace

import numpy as np

from foresight import predictor_v2
from foresight.predictor import JobEstimate, Key
from foresight.predictor_v2 import Estimate, _checked, _t_95, sample_at, sampling_order

MIN_CHECKS, MAX_CHECKS = 6, 10  # Unaffected jobs that are run: a third of the places.
MIN_UNAFFECTED = 12  # Fewer unaffected jobs than this...
MIN_SHARE = 0.10  # ...or than this share of all jobs are not worth separating.
MIN_PLACES = 12  # With fewer, a size group could receive a single job.
MIN_LEFT = 3  # One place for each size group if the checks fail.

SEPARATED = "separated"  # The affected jobs were predicted alone.
NOT_SEPARATED = "version 2"  # There was nothing to separate, or too few places.
NOT_TRUSTED = "checks failed"  # The check jobs changed, so version 2 was used.


@dataclass(frozen=True)
class Result:
    estimate: Estimate  # Of the jobs not run.
    measured: dict[Key, int]  # The jobs that were run, and their costs.
    way: str  # One of the three above.
    difference: float | None = None  # The check jobs' average relative difference...
    margin: float | None = None  # ...and how far its 90% range reaches on each side.


def checks_for(places: int) -> int:
    return min(max(places // 3, MIN_CHECKS), MAX_CHECKS)


def separable(jobs: Iterable[JobEstimate], affected: Set[Key], places: int) -> bool:
    """Say whether the affected jobs can be predicted alone."""
    jobs = list(jobs)
    high = sum(job.key in affected for job in jobs)
    low = len(jobs) - high
    left = places - checks_for(places)
    return (
        low >= max(MIN_UNAFFECTED, MIN_SHARE * len(jobs))
        and left >= MIN_LEFT
        and (high <= left or left >= MIN_PLACES)
    )


def run(
    jobs: Iterable[JobEstimate],
    affected: Set[Key],
    places: int,
    measure: Callable[[list[Key]], dict[Key, int]],
    rng: np.random.Generator,
) -> Result:
    """Run at most this many jobs and predict the cost of the others.

    measure really runs the given jobs and returns the cost of each.
    """
    jobs = _checked(jobs)
    if set(affected) - {job.key for job in jobs}:
        raise ValueError("An affected job is not in the list.")
    if not separable(jobs, affected, places):
        return _version_2(jobs, {}, places, measure, rng, NOT_SEPARATED)

    high = [job for job in jobs if job.key in affected]
    # Nothing changes for the others, so their recorded cost is the best estimate.
    low = [replace(j, simple_estimate=j.original_cost) for j in jobs if j.key not in affected]
    count = checks_for(places)
    checks = _measure(measure, sample_at(sampling_order(low, rng), count))
    recorded = {job.key: job.original_cost for job in low}
    s = np.array([recorded[key] for key in checks], dtype=float)
    y = np.array(list(checks.values()), dtype=float)
    # Symmetric around zero if both runs could have come in either order.
    e = 2 * (y - s) / (y + s)
    difference = float(e.mean())
    margin = _t_95(count - 1) * float(e.std(ddof=1)) / math.sqrt(count)
    if abs(difference) > margin:
        found = _version_2(jobs, checks, places - count, measure, rng, NOT_TRUSTED)
        return replace(found, difference=difference, margin=margin)

    own = {}
    if high:
        order = sampling_order(high, rng)
        own = _measure(measure, sample_at(order, min(places - count, len(high))))
        first = predictor_v2.estimate(high, own)
    else:
        first = Estimate(0.0, 0.0, 0.0)
    unseen = np.array([job.original_cost for job in low if job.key not in checks], dtype=float)
    second = _unchanged(unseen, float((e**2).mean()), count)
    return Result(add(first, second), checks | own, SEPARATED, difference, margin)


def _version_2(jobs, known: dict, places: int, measure, rng, way: str) -> Result:
    """Use version 2 for every job whose cost is not known yet."""
    rest = [job for job in jobs if job.key not in known]
    own = _measure(measure, sample_at(sampling_order(rest, rng), min(places, len(rest))))
    return Result(predictor_v2.estimate(rest, own), known | own, way)


def _measure(measure: Callable, keys: list[Key]) -> dict[Key, int]:
    costs = measure(list(keys))
    if set(costs) != set(keys):
        raise ValueError("Not every job of the sample has a cost.")
    if any(cost <= 0 for cost in costs.values()):
        raise ValueError("A measured cost must be more than zero.")
    return {key: costs[key] for key in keys}


def _unchanged(recorded: np.ndarray, variance: float, freedom: int) -> Estimate:
    """Predict jobs at their recorded cost. variance is of one job's relative difference."""
    total = float(recorded.sum())
    relative = math.sqrt(variance * float((recorded**2).sum())) / total
    factor = math.exp(_t_95(freedom) * math.sqrt(math.log1p(relative**2)))
    return Estimate(total, total / factor, total * factor)


def add(a: Estimate, b: Estimate) -> Estimate:
    """Add two independent predictions. The distances to the ends of the ranges are combined."""
    total = a.remaining + b.remaining
    if a.low is None or b.low is None:
        return Estimate(total, None, None)
    return Estimate(
        total,
        total - math.hypot(a.remaining - a.low, b.remaining - b.low),
        total + math.hypot(a.high - a.remaining, b.high - b.remaining),
    )


