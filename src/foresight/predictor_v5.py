"""Version 5 of the predictor: AI-guided sampling. An experiment, not the current predictor.

The design is in docs/predictor/v5/method.md. The jobs that a change is likely to
affect are given by the caller. They only decide how the sample is balanced and
whether the line has one more term. Without them, everything equals version 2.
This file only calculates. All costs are in nanodollars.
"""

import math
from collections.abc import Iterable, Set
from dataclasses import dataclass

import numpy as np

from foresight.predictor import JobEstimate, Key, _places, size_groups
from foresight.predictor_v2 import _EQUAL, Estimate, _checked, _t_95

MIN_CLASS = 4  # A size group is divided if each class has this many jobs...
MIN_PLACES = 2  # ...and each class can have this many places.
POOL_BELOW = 4  # Cells with fewer measured jobs share their group's variance.


@dataclass(frozen=True)
class Candidate:
    """One way of using the classes."""

    balance: bool  # Divide size groups into cells.
    tilt: int = 1  # How much more often likely affected jobs are sampled.
    term: bool = False  # One more term in the line for likely affected jobs.


CANDIDATES = {
    "balanced": Candidate(True),
    "oversampled": Candidate(True, tilt=2),
    "term": Candidate(False, term=True),
    "balanced with term": Candidate(True, term=True),
}


@dataclass(frozen=True)
class Cell:
    """Jobs that are sampled together."""

    jobs: tuple[JobEstimate, ...]
    places: int
    group: int  # The number of its size group.


def cells(
    jobs: Iterable[JobEstimate], likely: Set[Key] | None, count: int, candidate: Candidate
) -> list[Cell]:
    """Divide the jobs into cells and share count places among them."""
    groups = list(size_groups(_checked(jobs)).values())
    found = []
    for number, (group, places) in enumerate(zip(groups, _places([len(g) for g in groups], count))):
        high = tuple(job for job in group if likely and job.key in likely)
        low = tuple(job for job in group if not likely or job.key not in likely)
        if (
            not candidate.balance
            or min(len(high), len(low)) < MIN_CLASS
            or places < 2 * MIN_PLACES
        ):
            found.append(Cell(tuple(group), places, number))
            continue
        wanted = candidate.tilt * len(high)
        parts = wanted + len(low)
        share = (2 * places * wanted + parts) // (2 * parts)  # Rounds halves up.
        least = max(MIN_PLACES, places - len(low))
        share = min(max(share, least), places - MIN_PLACES, len(high))
        found += [Cell(high, share, number), Cell(low, places - share, number)]
    return found


def choose(parts: list[Cell], order: list[list[Key]]) -> list[Key]:
    """Take each cell's places from version 2's random order of the size groups."""
    chosen = []
    for cell in parts:
        keys = {job.key for job in cell.jobs}
        chosen += [key for key in order[cell.group] if key in keys][: cell.places]
    return chosen


def estimate(
    parts: list[Cell], measured: dict[Key, int], likely: Set[Key] | None, *, term: bool = False
) -> Estimate:
    """Predict the cost of the jobs not measured, with its 90% range.

    The same calculation as version 2, with cells in place of size groups.
    """
    if set(measured) - {job.key for cell in parts for job in cell.jobs}:
        raise ValueError("A measured job is not in the list.")
    if any(cost < 0 for cost in measured.values()):
        raise ValueError("A measured cost cannot be negative.")
    ran = [[job for job in cell.jobs if job.key in measured] for cell in parts]
    if [len(r) for r in ran] != [cell.places for cell in parts]:
        raise ValueError("The measured jobs do not fill the places of the cells.")
    left = [[job for job in cell.jobs if job.key not in measured] for cell in parts]
    unseen = [job for jobs in left for job in jobs]
    everyone = [job for cell in parts for job in cell.jobs]
    if not unseen or all(job.unchanged for job in everyone):
        total = float(sum(job.simple_estimate for job in unseen))
        return Estimate(total, total, total)

    likely = likely or frozenset()
    done = [job for jobs in ran for job in jobs]
    s = np.array([job.simple_estimate for job in done], dtype=float)
    y = np.array([measured[job.key] for job in done], dtype=float)
    w = np.array([len(u) / len(r) for r, u in zip(ran, left) for _ in r], dtype=float)
    count, total = len(unseen), float(sum(job.simple_estimate for job in unseen))

    columns, targets = [], []
    used = s[w > 0]
    if np.ptp(used) > _EQUAL * used.max():
        columns, targets = [s], [total]
        z = np.array([job.key in likely for job in done])
        if term and min(z[w > 0].sum(), (~z[w > 0]).sum()) >= MIN_PLACES:
            columns.append(np.where(z, s, 0.0))
            targets.append(float(sum(j.simple_estimate for j in unseen if j.key in likely)))
    residuals, prediction, influence = _line(columns, targets, y, w, count)

    ratio = (w * y).sum() / (w * s).sum()
    by_ratio, by_average = ratio * total, count * (w * y).sum() / w.sum()
    if not 0.5 * min(by_ratio, by_average) <= prediction <= 2 * max(by_ratio, by_average):
        prediction = by_ratio
        residuals = y - ratio * s
    prediction = float(prediction)
    residuals = residuals / (1 - np.minimum(influence, 0.9))
    if prediction <= 0:
        return Estimate(prediction, None, None)

    spreads = _variances(parts, residuals)
    pieces: dict = {}  # Pool -> [variance, degrees of freedom].
    for cell, unseen_jobs, (variance, freedom, pool) in zip(parts, left, spreads):
        m = len(unseen_jobs)
        if not m:
            continue
        if not freedom:  # One job says nothing about how jobs differ.
            return Estimate(prediction, None, None)
        piece = pieces.setdefault(pool, [0.0, freedom])
        piece[0] += (m**2 / cell.places + m) * variance
    variance = sum(piece for piece, _ in pieces.values())
    if variance == 0:
        return Estimate(prediction, prediction, prediction)
    freedom = variance**2 / sum(piece**2 / own for piece, own in pieces.values())
    relative = math.sqrt(variance) / prediction
    factor = math.exp(_t_95(max(freedom, 2.5)) * math.sqrt(math.log1p(relative**2)))
    return Estimate(prediction, prediction / factor, prediction * factor)


def _line(columns: list, targets: list, y: np.ndarray, w: np.ndarray, count: int) -> tuple:
    """Fit a weighted line. Return residuals, the unseen jobs' cost and each job's influence."""
    share = w / w.sum()
    y_mean = share @ y
    prediction, residuals, influence = count * y_mean, y - y_mean, share
    if columns:
        x = np.column_stack(columns)
        means = share @ x
        x = x - means
        inverse = np.linalg.pinv((x * w[:, None]).T @ x, rcond=1e-10, hermitian=True)
        slopes = inverse @ (x.T @ (w * (y - y_mean)))
        prediction += slopes @ (np.array(targets) - count * means)
        residuals = residuals - x @ slopes
        influence = influence + w * np.einsum("ij,jk,ik->i", x, inverse, x)
    return residuals, prediction, influence


def _variances(parts: list[Cell], residuals: np.ndarray) -> list[tuple]:
    """Return the variance, its degrees of freedom and its pool for each cell."""
    own, start = [], 0
    for cell in parts:
        errors = residuals[start : start + cell.places]
        start += cell.places
        own.append((float(errors.var(ddof=1)) if cell.places > 1 else 0.0, cell.places - 1))
    found = []
    for number, cell in enumerate(parts):
        same = [i for i, other in enumerate(parts) if other.group == cell.group]
        if len(same) > 1 and min(parts[i].places for i in same) < POOL_BELOW:
            freedom = sum(own[i][1] for i in same)
            pooled = sum(own[i][0] * own[i][1] for i in same) / freedom
            found.append((pooled, freedom, ("group", cell.group)))
        else:
            found.append((*own[number], ("cell", number)))
    return found
