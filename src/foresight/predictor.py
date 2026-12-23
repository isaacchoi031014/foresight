"""Predicts the cost of a changed version from a small sample of its jobs.

Every job has a simple estimate. A sample of jobs is really run, and the
"correction" says how much more or less they cost than estimated. The estimates
of the other jobs are multiplied by it. This file only calculates: it reads no
files and makes no calls. All costs are in nanodollars.
"""

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

SIZE_NAMES = ("small", "medium", "large")
RANGE_PERCENTILES = (5, 95)  # The ends of a 90% range.
DEFAULT_DRAWS = 2_000

# A job is identified by its application type and id.
Key = tuple[str, str]


@dataclass(frozen=True)
class JobEstimate:
    """What is known about a job before it is run on the changed version."""

    app_type: str
    job_id: str
    original_cost: int
    simple_estimate: int
    unchanged: bool  # The changed version sends exactly the original's requests.

    @property
    def key(self) -> Key:
        return (self.app_type, self.job_id)


@dataclass(frozen=True)
class Prediction:
    remaining: float  # Predicted cost of the jobs that were not measured.
    low: float | None  # The 90% range of that cost, or None if it is not known.
    high: float | None
    by_type: dict[str, float]  # The remaining cost of each application type.
    corrections: dict[str, float]  # Only for types with jobs left to predict.


def size_groups(jobs: Iterable[JobEstimate]) -> dict[str, list[JobEstimate]]:
    """Split one application type's jobs by original cost: 60% small, 25% medium, rest large.

    Empty groups are left out. There are none with three or more jobs.
    """
    ordered = sorted(jobs, key=lambda job: (job.original_cost, job.job_id))
    if len({job.app_type for job in ordered}) > 1:
        raise ValueError("Size groups are for one application type at a time.")
    count = len(ordered)
    # The cut points round halves up. Whole numbers avoid rounding errors.
    first = (60 * count + 50) // 100
    second = (85 * count + 50) // 100
    if count >= 3:
        first = min(max(first, 1), count - 2)
        second = min(max(second, first + 1), count - 1)
    parts = (ordered[:first], ordered[first:second], ordered[second:])
    return {name: part for name, part in zip(SIZE_NAMES, parts) if part}


def choose_sample(
    jobs: Iterable[JobEstimate], per_type: int, rng: np.random.Generator
) -> set[Key]:
    """Choose at random which jobs to run: per_type of each application type.

    Each size group gets places in proportion to its size, and at least one. A
    type whose jobs are all unchanged needs no sample.
    """
    chosen = set()
    for app_type, typed in _by_type(jobs).items():
        groups = list(size_groups(typed).values())
        needed = not all(job.unchanged for job in typed)
        if per_type < len(groups):
            if needed:
                raise ValueError(
                    f"{app_type}: {per_type} job(s) cannot cover {len(groups)} size groups."
                )
            continue
        places = _places([len(group) for group in groups], min(per_type, len(typed)))
        for group, number in zip(groups, places):
            # Drawn even if not needed, so the other types get the same jobs on every version.
            picked = rng.choice(len(group), size=number, replace=False)
            if needed:
                chosen |= {group[index].key for index in picked}
    return chosen


def predict(
    jobs: Iterable[JobEstimate],
    measured: dict[Key, float],
    rng: np.random.Generator,
    draws: int = DEFAULT_DRAWS,
) -> Prediction:
    """Predict what the jobs that were not measured cost on the changed version.

    measured holds the real changed cost of the sampled jobs only. No range is
    given (low and high are None) if a type with jobs left to predict has only
    one measured job, because one job says nothing about how jobs differ. With
    draws=0, no range is calculated.
    """
    jobs = list(jobs)
    unknown = set(measured) - {job.key for job in jobs}
    if unknown:
        raise ValueError(f"Measured jobs that are not in the job list: {sorted(unknown)}")
    if any(job.simple_estimate <= 0 for job in jobs):
        raise ValueError("Every simple estimate must be more than zero.")
    if any(cost < 0 for cost in measured.values()):
        raise ValueError("A measured cost cannot be negative.")

    by_type = {}
    corrections = {}
    # One possible total for each draw, added up over the application types.
    totals = np.zeros(draws)
    range_known = draws > 0
    for app_type, typed in _by_type(jobs).items():
        unseen = np.array(
            [job.simple_estimate for job in typed if job.key not in measured], dtype=float
        )
        if all(job.unchanged for job in typed):
            # Nothing changed, so there is nothing to correct and no doubt.
            corrections[app_type] = 1.0
            by_type[app_type] = float(unseen.sum())
            totals += unseen.sum()
            continue
        if not len(unseen):
            by_type[app_type] = 0.0
            continue

        sampled, weights = _sample_and_weights(app_type, typed, measured)
        s = np.array([job.simple_estimate for job in sampled], dtype=float)
        y = np.array([measured[job.key] for job in sampled], dtype=float)
        correction = float((weights * y).sum() / (weights * s).sum())
        corrections[app_type] = correction
        by_type[app_type] = correction * float(unseen.sum())
        if len(sampled) < 2:
            range_known = False
        elif range_known:
            totals += _possible_totals(s, y, weights, correction, unseen, rng, draws)

    low = high = None
    if range_known:
        low, high = (float(value) for value in np.percentile(totals, RANGE_PERCENTILES))
    return Prediction(sum(by_type.values()), low, high, by_type, corrections)


def _possible_totals(
    s: np.ndarray,
    y: np.ndarray,
    weights: np.ndarray,
    correction: float,
    unseen: np.ndarray,
    rng: np.random.Generator,
    draws: int,
) -> np.ndarray:
    """Return one possible cost of the unseen jobs for each draw (bootstrapping).

    The sampled jobs and their weights stay fixed. Only their differences from
    the correction are drawn again, to cover two doubts: the correction could be
    wrong, and each unseen job differs from it in its own way.
    """
    count = len(s)
    # How far each measured job was from the correction, as a share of its estimate.
    errors = (y - correction * s) / s
    # Centred, and widened a little because a small sample looks less varied than it is.
    errors = (errors - errors.mean()) * np.sqrt(count / (count - 1))
    # How much each measured job counts in the correction.
    shares = weights * s / (weights * s).sum()

    corrections = correction + errors[rng.integers(count, size=(draws, count))] @ shares
    job_errors = errors[rng.integers(count, size=(draws, len(unseen)))]
    return corrections * unseen.sum() + job_errors @ unseen


def _sample_and_weights(
    app_type: str, jobs: list[JobEstimate], measured: dict[Key, float]
) -> tuple[list[JobEstimate], np.ndarray]:
    """Return the measured jobs of a type, and how many unseen jobs each one stands for.

    A group that was measured completely has no unseen jobs, so its weight is 0.
    """
    sampled = []
    weights = []
    for name, group in size_groups(jobs).items():
        in_sample = [job for job in group if job.key in measured]
        if not in_sample:
            raise ValueError(f"{app_type}: no measured job among the {name} jobs.")
        sampled += in_sample
        weights += [(len(group) - len(in_sample)) / len(in_sample)] * len(in_sample)
    return sampled, np.array(weights)


def _by_type(jobs: Iterable[JobEstimate]) -> dict[str, list[JobEstimate]]:
    """Group the jobs by application type, in an order that ignores the input order."""
    grouped = {}
    seen = set()
    for job in sorted(jobs, key=lambda job: job.key):
        if job.key in seen:
            raise ValueError(f"Job listed twice: {job.key}")
        seen.add(job.key)
        grouped.setdefault(job.app_type, []).append(job)
    return grouped


def _places(sizes: list[int], total: int) -> list[int]:
    """Share the places among groups of these sizes (the largest remainder method).

    total must be at least the number of groups and at most the number of jobs.
    No group then gets more places than it has jobs.
    """
    count = sum(sizes)
    places = [total * size // count for size in sizes]
    remainders = [total * size % count for size in sizes]
    # Leftover places go to the largest remainders. Ties go to the smaller jobs.
    by_remainder = sorted(range(len(sizes)), key=lambda i: -remainders[i])
    for i in by_remainder[: total - sum(places)]:
        places[i] += 1
    # A group left empty takes a place from the group furthest above its fair share.
    for i in range(len(sizes)):
        if places[i] == 0:
            donors = [j for j in range(len(sizes)) if places[j] > 1]
            donor = max(donors, key=lambda j: places[j] * count - total * sizes[j])
            places[donor] -= 1
            places[i] = 1
    return places
