"""What a cost prediction says, in one of a few fixed results.

The rule is in docs/predictor/v2/quick-mode.md. A change is "large" from 10% of
the whole list's original cost. It is "clear" only if the range of the prediction
and the measured jobs both show its direction.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import stdev

from foresight.predictor_v2 import TARGET, _t_95

CLEAR_INCREASE, CLEAR_DECREASE = "clear increase", "clear decrease"
POSSIBLE_INCREASE, POSSIBLE_DECREASE = "possible increase", "possible decrease"
NO_CLEAR_CHANGE, NO_RESULT = "no clear change", "no result"
# Why a large change is only possible: the first condition that failed.
RANGE, JOBS = "range", "jobs"

_EQUAL = 1e-9  # A relative difference this small is only rounding.


@dataclass(frozen=True)
class Verdict:
    result: str
    failed: str | None = None  # RANGE or JOBS, for a possible change.


def judge(
    original_total: float,
    predicted_total: float | None,
    low: float | None,
    high: float | None,
    pairs: Sequence[tuple[float, float]],
) -> Verdict:
    """Judge a prediction. pairs are (recorded cost, new cost) of the measured jobs."""
    if predicted_total is None or low is None or high is None:
        return Verdict(NO_RESULT)
    change = predicted_total - original_total
    if not is_large(change, original_total):
        return Verdict(NO_CLEAR_CHANGE)
    up = change > 0
    margin = _EQUAL * original_total
    if not (low > original_total + margin if up else high < original_total - margin):
        failed = RANGE
    elif not _jobs_show(pairs, up):
        failed = JOBS
    else:
        return Verdict(CLEAR_INCREASE if up else CLEAR_DECREASE)
    return Verdict(POSSIBLE_INCREASE if up else POSSIBLE_DECREASE, failed)


def is_large(change: float, original_total: float) -> bool:
    return abs(change) >= (TARGET - _EQUAL) * original_total


def _jobs_show(pairs: Sequence[tuple[float, float]], up: bool) -> bool:
    """The paired test: do the measured jobs themselves show this direction?"""
    differences = [new - old for old, new in pairs]
    count = len(differences)
    if count < 2:
        return False
    total = sum(differences) if up else -sum(differences)
    return total > _t_95(count - 1) * math.sqrt(count) * stdev(differences)
