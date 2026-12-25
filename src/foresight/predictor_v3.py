"""Version 3 of the predictor: it corrects the simple estimate only as far as the evidence goes.

The design is in docs/predictor/v3/method.md. Version 2 chooses and measures the jobs
and makes its prediction. Version 3 then moves from the simple estimate towards
that prediction, further if the difference is large compared with its
uncertainty ("shrinkage"). Both versions run the same jobs. This file only
calculates. All costs are in nanodollars.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

import numpy as np

from foresight import predictor_v2
from foresight.predictor import JobEstimate, Key
from foresight.predictor_v2 import DEFAULT_MAX_JOBS, TARGET, StepRun, hidden_risk_text

__all__ = ["Estimate", "Result", "StepRun", "estimate", "hidden_risk_text", "run_adaptively"]


@dataclass(frozen=True)
class Estimate:
    remaining: float  # Predicted cost of the jobs that were not measured.
    low: float | None  # The 90% range of that cost, or None if it is not known.
    high: float | None
    by_sample: float  # What the sample alone suggests: the prediction of version 2.
    weight: float  # 0: the simple estimate is used. 1: the prediction of version 2 is used.
    extended: bool = False  # The range was made wider to include the prediction.


@dataclass(frozen=True)
class Result:
    """The run of version 2, with the prediction of version 3."""

    run: predictor_v2.Result  # What was run and spent, why it stopped, and version 2's prediction.
    estimate: Estimate | None  # None if no step was completed.

    @property
    def furthest(self) -> float | None:
        """From the prediction to the further end of the range, as a share of the whole list."""
        one = self.estimate
        if one is None or one.low is None:
            return None
        total = self.run.measured_total + one.remaining
        gap = max(one.high - one.remaining, one.remaining - one.low)
        return gap / total if total else 0.0

    @property
    def reached(self) -> bool:
        """The target was reached for this prediction, not only for that of version 2."""
        # The margin ignores rounding, as in version 2.
        return self.run.reached and self.furthest is not None and self.furthest <= TARGET + 1e-9


def estimate(jobs: Iterable[JobEstimate], measured: dict[Key, int]) -> Estimate:
    """Predict the cost of the jobs that were not measured, with a 90% range."""
    jobs = list(jobs)
    second = predictor_v2.estimate(jobs, measured)
    simple = float(sum(job.simple_estimate for job in jobs if job.key not in measured))
    unseen = any(job.key not in measured for job in jobs)
    if not unseen or all(job.unchanged for job in jobs):
        return Estimate(second.remaining, second.low, second.high, second.remaining, 1.0)
    if second.low is None:  # The evidence cannot be judged.
        return Estimate(second.remaining, None, None, second.remaining, 1.0)

    difference = second.remaining - simple
    weight = shrink(difference, correction_variance(jobs, measured))
    remaining = simple + weight * difference
    low, high = min(second.low, remaining), max(second.high, remaining)
    extended = low < second.low * (1 - 1e-9) or high > second.high * (1 + 1e-9)
    return Estimate(remaining, low, high, second.remaining, weight, extended)


def shrink(difference: float, variance: float) -> float:
    """How far to move from the simple estimate towards version 2, from 0 to 1."""
    if difference == 0:
        return 0.0
    return difference**2 / (difference**2 + variance)


def correction_variance(jobs: Iterable[JobEstimate], measured: dict[Key, int]) -> float:
    """How uncertain version 2's correction is, because only some jobs were measured.

    predictor_v2 does not return this part of its variance, and that file must not
    change, so its steps are repeated in fit().
    """
    return fit(jobs, measured)["correction"]


def fit(jobs: Iterable[JobEstimate], measured: dict[Key, int]) -> dict:
    """Repeat the calculation of version 2. A test compares the results with version 2.

    Needs unseen jobs, and two measured jobs in every size group that has any.
    """
    jobs = predictor_v2._checked(jobs)
    groups = predictor_v2._measured_groups(jobs, measured)
    s, y, w = predictor_v2._arrays(groups, measured)
    unseen = [job.simple_estimate for job in jobs if job.key not in measured]
    count, total = len(unseen), float(sum(unseen))
    s_mean, y_mean = (w * s).sum() / w.sum(), (w * y).sum() / w.sum()
    used = s[w > 0]
    spread = slope = 0.0
    if np.ptp(used) > predictor_v2._EQUAL * used.max():
        spread = (w * (s - s_mean) ** 2).sum()
        slope = (w * (s - s_mean) * (y - y_mean)).sum() / spread
    ratio = (w * y).sum() / (w * s).sum()
    by_ratio, by_average = ratio * total, count * y_mean
    prediction = count * y_mean + slope * (total - count * s_mean)
    residuals = y - y_mean - slope * (s - s_mean)
    scale = 1.0
    line = 0.5 * min(by_ratio, by_average) <= prediction <= 2 * max(by_ratio, by_average)
    if not line:
        prediction, residuals = by_ratio, y - ratio * s
        # An error in the ratio is multiplied by the total of the unseen jobs, not
        # by the total that the sample stands for.
        scale = (total / (w * s).sum()) ** 2
    influence = w / w.sum()
    if spread:
        influence = influence + w * (s - s_mean) ** 2 / spread
    residuals = residuals / (1 - np.minimum(influence, 0.9))

    correction = 0.0
    parts = []  # (variance, degrees of freedom) of each group, as in version 2.
    start = 0
    for ran, left in groups:
        errors = residuals[start : start + len(ran)]
        start += len(ran)
        if left:
            own = float(errors.var(ddof=1))
            correction += left**2 / len(ran) * own
            parts.append(((left**2 / len(ran) + left) * own, len(ran) - 1))
    return {
        "prediction": float(prediction),
        "correction": scale * correction,
        "parts": parts,  # Without the scale.
        "line": bool(line),  # False: version 2 used its single ratio.
    }


def run_adaptively(
    jobs: Iterable[JobEstimate],
    run_jobs: Callable[[list[Key]], StepRun],
    rng: np.random.Generator,
    max_jobs: int = DEFAULT_MAX_JOBS,
    max_cost: int | None = None,
) -> Result:
    """Run jobs as version 2 does, with the same arguments, and predict with version 3."""
    jobs = list(jobs)
    measured: dict[Key, int] = {}

    def run_and_keep(keys: list[Key]) -> StepRun:
        step = run_jobs(list(keys))
        # Version 2 does not use a step in which some jobs did not finish.
        if set(step.costs) == set(keys):
            measured.update(step.costs)
        return step

    run = predictor_v2.run_adaptively(jobs, run_and_keep, rng, max_jobs, max_cost)
    if run.remaining is None:
        return Result(run, None)
    if len(measured) != run.jobs_run or sum(measured.values()) != run.measured_total:
        raise RuntimeError("Versions 2 and 3 did not use the same jobs.")
    if not measured:  # Nothing changed, so nothing was run.
        return Result(run, Estimate(run.remaining, run.low, run.high, run.remaining, 1.0))
    return Result(run, estimate(jobs, measured))
