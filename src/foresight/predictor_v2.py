"""Version 2 of the predictor: it decides how many jobs to run.

The design is in docs/predictor-v2.md. Jobs are run in growing steps. After each
step the cost of the other jobs is predicted with a "90% range": the true cost
should fall inside it about 9 times in 10. Running stops when the range is
narrow enough compared with the cost of the whole list, or at a limit. This
file only calculates: real runs happen in a function that the caller provides.
All costs are in nanodollars.
"""

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np

from foresight.predictor import JobEstimate, Key, _by_type, _places, size_groups

STEPS = (30, 50, 75, 100, 150, 200, 300, 400, 500)  # Jobs run after each step.
TARGET = 0.10  # How far the range may reach, as a share of the whole list's cost.
MIN_JOBS = 100  # Fewer jobs never reach the target, except half of a short list.
DEFAULT_MAX_JOBS = 500

_EQUAL = 1e-9  # A relative difference this small is only rounding.


@dataclass(frozen=True)
class Estimate:
    remaining: float  # Predicted cost of the jobs that were not measured.
    low: float | None  # The 90% range of that cost, or None if it is not known.
    high: float | None


@dataclass(frozen=True)
class StepRun:
    """What running the jobs of one step gave."""

    costs: dict[Key, int]  # The cost of each job that finished.
    unfinished_cost: int = 0  # Money spent on jobs that started but did not finish.


@dataclass(frozen=True)
class Result:
    # The first three are None if no step was completed. The expected total for
    # the whole list is measured_total + remaining (not spent + remaining).
    remaining: float | None
    low: float | None
    high: float | None
    measured_total: int  # Cost of the jobs used in the prediction.
    spent: int  # All money spent, including incomplete steps and unfinished jobs.
    jobs_run: int  # Jobs used in the prediction.
    extra_jobs_run: int  # Jobs from an incomplete step, not used.
    reached: bool  # The target was reached, or nothing is uncertain.
    stop_reason: str  # "target reached", "job limit", "end of the list",
    # "money limit", "incomplete step", "all jobs run" or "unchanged". "end of the
    # list" means that no further step would leave a job to predict.
    hidden_share: float  # Share of the jobs left to predict that an unseen kind could be.
    list_size: int
    unfinished_jobs: int  # Jobs asked for that did not finish.


def sampling_order(jobs: Iterable[JobEstimate], rng: np.random.Generator) -> list[list[Key]]:
    """Put each size group in a random order, once.

    A sample is the first jobs of each group, so it is chosen at random and a
    larger sample always contains the smaller one.
    """
    return [
        [group[index].key for index in rng.permutation(len(group))]
        for group in size_groups(_checked(jobs)).values()
    ]


def sample_at(order: list[list[Key]], count: int) -> list[Key]:
    """Return the sample of this many jobs, shared across groups by their sizes."""
    sizes = [len(group) for group in order]
    if count >= sum(sizes):
        return [key for group in order for key in group]
    places = _places(sizes, count)
    for step in STEPS:
        if len(sizes) <= step < count:
            if any(before > now for before, now in zip(_places(sizes, step), places)):
                raise ValueError(f"A sample of {count} would drop jobs from one of {step}.")
    return [key for group, number in zip(order, places) for key in group[:number]]


def estimate(jobs: Iterable[JobEstimate], measured: dict[Key, int]) -> Estimate:
    """Predict the cost of the jobs that were not measured, with its 90% range.

    Each measured job gets a "weight": how many unseen jobs of its size group it
    stands for. A weighted straight line is fitted from the simple estimates to
    the measured costs. The "residuals", how far the measured jobs are from the
    line, show how uncertain the prediction is.
    """
    jobs = _checked(jobs)
    unknown = set(measured) - {job.key for job in jobs}
    if unknown:
        raise ValueError(f"Measured jobs that are not in the job list: {sorted(unknown)}")
    if any(cost < 0 for cost in measured.values()):
        raise ValueError("A measured cost cannot be negative.")
    unseen = [job.simple_estimate for job in jobs if job.key not in measured]
    if not unseen or all(job.unchanged for job in jobs):
        total = float(sum(unseen))
        return Estimate(total, total, total)

    groups = _measured_groups(jobs, measured)
    s, y, w = _arrays(groups, measured)
    count, total = len(unseen), float(sum(unseen))
    s_mean = (w * s).sum() / w.sum()
    y_mean = (w * y).sum() / w.sum()
    # A slope needs measured jobs with different simple estimates.
    used = s[w > 0]
    spread = slope = 0.0
    if np.ptp(used) > _EQUAL * used.max():
        spread = (w * (s - s_mean) ** 2).sum()
        slope = (w * (s - s_mean) * (y - y_mean)).sum() / spread

    # Two simpler predictions guard against an extreme line.
    ratio = (w * y).sum() / (w * s).sum()
    by_ratio = ratio * total
    by_average = count * y_mean
    prediction = count * y_mean + slope * (total - count * s_mean)
    if 0.5 * min(by_ratio, by_average) <= prediction <= 2 * max(by_ratio, by_average):
        residuals = y - y_mean - slope * (s - s_mean)
    else:
        prediction = by_ratio
        residuals = y - ratio * s
    prediction = float(prediction)

    # A job with much influence pulls the line towards itself, so its residual
    # looks too small. Dividing by 1 - influence corrects for that.
    influence = w / w.sum()
    if spread:
        influence = influence + w * (s - s_mean) ** 2 / spread
    residuals = residuals / (1 - np.minimum(influence, 0.9))

    if prediction <= 0:
        return Estimate(prediction, None, None)
    parts = []  # (variance, degrees of freedom) of each group with unseen jobs.
    start = 0
    for ran, unseen_count in groups:
        n = len(ran)
        errors = residuals[start : start + n]
        start += n
        if not unseen_count:
            continue
        if n < 2:  # One job says nothing about how jobs differ.
            return Estimate(prediction, None, None)
        # Doubt about the correction, plus how much the unseen jobs vary.
        factor = unseen_count**2 / n + unseen_count
        parts.append((factor * float(errors.var(ddof=1)), n - 1))

    variance = sum(part for part, _ in parts)
    if variance == 0:
        return Estimate(prediction, prediction, prediction)
    # "Degrees of freedom" say how much data stands behind the variance. With
    # little data, Student's t widens the range.
    freedom = variance**2 / sum(part**2 / own for part, own in parts)
    relative = math.sqrt(variance) / prediction
    # The range is a factor above and below, so it can never go below zero.
    factor = math.exp(_t_95(max(freedom, 2.5)) * math.sqrt(math.log1p(relative**2)))
    return Estimate(prediction, prediction / factor, prediction * factor)


def run_adaptively(
    jobs: Iterable[JobEstimate],
    run_jobs: Callable[[list[Key]], StepRun],
    rng: np.random.Generator,
    max_jobs: int = DEFAULT_MAX_JOBS,
    max_cost: int | None = None,
) -> Result:
    """Run jobs step by step until the prediction is close enough or a limit is met.

    "Close enough" is about the whole list: neither end of the range may be
    further from the prediction than 10% of the measured cost of the jobs run
    plus the predicted cost of the others.

    run_jobs really runs the given jobs and returns a StepRun. It must catch the
    errors that are expected to stop a run (such as BudgetExceeded in ledger.py,
    and UncertainCost and CostAboveReservation in recorder.py) and return what
    finished; any other error passes through. If not every job finished, that
    step is not used: the jobs that did finish would tend to be the cheap ones.
    max_cost is a planning limit based on expected costs.
    Real costs can exceed it, so it does not replace the spending guard.
    """
    jobs = _checked(jobs)
    if max_jobs < STEPS[0]:
        raise ValueError(f"max_jobs must be at least {STEPS[0]}.")
    size = len(jobs)
    if all(job.unchanged for job in jobs):
        total = float(sum(job.simple_estimate for job in jobs))
        return Result(total, total, total, 0, 0, 0, 0, True, "unchanged", 0.0, size, 0)

    order = sampling_order(jobs, rng)
    simple = {job.key: job.simple_estimate for job in jobs}
    if size <= STEPS[0]:
        steps = [size]
    else:
        # Every step leaves some jobs to predict.
        steps = [n for n in STEPS if n <= max_jobs and n < size]

    measured = {}
    best = None
    ratio = 1.0  # Measured cost for each unit of simple estimate, on average.
    spent = extra = unfinished = 0
    for count in steps:
        new = [key for key in sample_at(order, count) if key not in measured]
        if max_cost is not None and spent + ratio * sum(simple[key] for key in new) > max_cost:
            reason = "money limit"
            break
        step = run_jobs(list(new))
        costs = step.costs
        if set(costs) - set(new):
            raise ValueError(f"Jobs run that were not asked for: {sorted(set(costs) - set(new))}")
        if step.unfinished_cost < 0 or any(cost < 0 for cost in costs.values()):
            raise ValueError("A measured cost cannot be negative.")
        spent += sum(costs.values()) + step.unfinished_cost
        if len(costs) < len(new):
            reason, extra, unfinished = "incomplete step", len(costs), len(new) - len(costs)
            break
        measured |= costs
        best = estimate(jobs, measured)
        if count == size:
            reason = "all jobs run"
            break
        if _enough_jobs(count, size) and _close_enough(best, sum(measured.values())):
            reason = "target reached"
            break
        s, y, w = _arrays(_measured_groups(jobs, measured), measured)
        # A ratio of zero would make every later step look free, so it is not used.
        ratio = float((w * y).sum() / (w * s).sum()) or ratio
    else:
        later = [n for n in STEPS if n > steps[-1]]
        # With no later step at all, the last step of the design was the limit.
        reason = "end of the list" if later and later[0] >= size else "job limit"

    run = len(measured)
    if run == size:
        hidden = 0.0
    else:
        hidden = min(1.0, 3 * size / (run * (size - run))) if run else 1.0
    return Result(
        remaining=best.remaining if best else None,
        low=best.low if best else None,
        high=best.high if best else None,
        measured_total=sum(measured.values()),
        spent=spent,
        jobs_run=run,
        extra_jobs_run=extra,
        reached=reason in ("target reached", "all jobs run"),
        stop_reason=reason,
        hidden_share=hidden,
        list_size=size,
        unfinished_jobs=unfinished,
    )


def hidden_risk_text(result: Result) -> str:
    """Say what a kind of job that was never seen could still do to the prediction.

    If none of n random jobs is of some kind, then with 95% confidence that kind
    is at most about 3 / n of the list of N jobs. All of those jobs are among the
    N - n left to predict, so of these it is at most 3 * N / (n * (N - n)).
    Empty if there is no such risk, or no
    prediction.
    """
    if not result.jobs_run or not result.hidden_share:
        return ""
    percent = 100 * result.hidden_share
    return (
        f"We ran {result.jobs_run} of {result.list_size} jobs. A kind of job that we never "
        f"saw could still make up to about {_short(percent)}% of the jobs left to predict. If "
        "that many jobs of average size cost 10 times as much as predicted, the remaining cost "
        f"would be about {_short(9 * percent)}% higher."
    )


def _short(number: float) -> str:
    return f"{round(number, 1):g}" if number < 10 else f"{number:.0f}"


def _checked(jobs: Iterable[JobEstimate]) -> list[JobEstimate]:
    """Return the jobs in a fixed order, refusing lists this predictor cannot use."""
    jobs = list(jobs)
    if not jobs:
        raise ValueError("The job list is empty.")
    grouped = _by_type(jobs)  # Refuses a job listed twice.
    if len(grouped) > 1:
        raise ValueError("A prediction is for one application type at a time.")
    jobs = [job for typed in grouped.values() for job in typed]
    if any(job.simple_estimate <= 0 for job in jobs):
        raise ValueError("Every simple estimate must be more than zero.")
    return jobs


def _measured_groups(
    jobs: list[JobEstimate], measured: dict[Key, int]
) -> list[tuple[list[JobEstimate], int]]:
    """For each size group, return its measured jobs and its number of unseen jobs."""
    groups = []
    for name, group in size_groups(jobs).items():
        ran = [job for job in group if job.key in measured]
        if not ran:
            raise ValueError(f"No measured job among the {name} jobs.")
        groups.append((ran, len(group) - len(ran)))
    return groups


def _arrays(
    groups: list[tuple[list[JobEstimate], int]], measured: dict[Key, int]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return the simple estimate, measured cost and weight of each measured job."""
    s = np.array([job.simple_estimate for ran, _ in groups for job in ran], dtype=float)
    y = np.array([measured[job.key] for ran, _ in groups for job in ran], dtype=float)
    w = np.array([unseen / len(ran) for ran, unseen in groups for _ in ran], dtype=float)
    return s, y, w


def _enough_jobs(count: int, size: int) -> bool:
    return count >= MIN_JOBS or 2 * count >= size


def _close_enough(result: Estimate, measured_total: int) -> bool:
    if result.low is None:
        return False
    # The margin means that rounding does not turn exactly 10% into more.
    allowed = (TARGET + _EQUAL) * (measured_total + result.remaining)
    return max(result.high - result.remaining, result.remaining - result.low) <= allowed


def _t_95(freedom: float) -> float:
    """The 95% point of Student's t distribution (Cornish-Fisher approximation).

    It starts from the normal distribution's value and adds three corrections.
    """
    z = NormalDist().inv_cdf(0.95)
    return (
        z
        + (z**3 + z) / (4 * freedom)
        + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * freedom**2)
        + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * freedom**3)
    )
