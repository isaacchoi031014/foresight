"""Stress tests: recorded costs are changed in known ways, to see when Foresight fails.

Only the changed costs are altered, for sampled and unseen jobs alike. The
original costs and simple estimates stay the same, and the predictor is not
told. These are not pass criteria (see docs/experiments/02-exgentic-tau2/results.md).
This file only calculates. All costs are in nanodollars.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial

import numpy as np

from foresight import evaluate
from foresight.evaluate import MAIN_SIZE, SEED, Comparison, Jobs, SizeResult
from foresight.predictor import JobEstimate, choose_sample, predict
from foresight.trace import Prices

LIST_LENGTH = 1000  # Jobs in each simulated list.
SIZES_TRIED = (10, 20, 30, 50, 100, 200, 300)
# Fewer than the 1,000 of the main test, so the run takes minutes. Reported only.
LIST_REPETITIONS = 200


def affected_count(jobs: int, percent: int) -> int:
    """Return percent of the jobs, rounded to a whole number (halves up), at least 1."""
    return max(1, (percent * jobs + 50) // 100)


def random_jobs(changed, original, rng, *, percent: int, factor: int) -> np.ndarray:
    """Jobs chosen at random cost factor times as much."""
    result = changed.copy()
    count = affected_count(len(changed), percent)
    result[rng.choice(len(changed), size=count, replace=False)] *= factor
    return result


def one_kind_of_user(changed, original, rng, *, percent: int, factor: int, top: bool):
    """The jobs with the highest (or lowest) original cost cost factor times as much."""
    result = changed.copy()
    order = np.argsort(original, kind="stable")  # Ties keep the order of the job ids.
    count = affected_count(len(changed), percent)
    result[order[-count:] if top else order[:count]] *= factor
    return result


@dataclass(frozen=True)
class Situation:
    name: str
    change: Callable | None = None  # change(changed, original, rng) -> new changed costs
    longer_answers: bool = False


SITUATIONS = (
    Situation("no situation"),
    Situation("1% of jobs cost 10x", partial(random_jobs, percent=1, factor=10)),
    Situation("5% of jobs cost 10x", partial(random_jobs, percent=5, factor=10)),
    Situation("20% of jobs cost 10x", partial(random_jobs, percent=20, factor=10)),
    Situation("10% of jobs cost 3x (agent repeats work)", partial(random_jobs, percent=10, factor=3)),
    Situation("dearest 20% cost 3x", partial(one_kind_of_user, percent=20, factor=3, top=True)),
    Situation("cheapest 20% cost 3x", partial(one_kind_of_user, percent=20, factor=3, top=False)),
    Situation("output tokens doubled", longer_answers=True),
)


def unchanged_application(comparison: Comparison, prices: Prices) -> Jobs:
    """Return the jobs of a comparison's original, "changed" into itself."""
    same = replace(comparison, changed=comparison.original, model_changes={}, problem=None)
    return replace(evaluate.prepare(same, prices), same_run=True)


def large_list_share(
    jobs: Jobs,
    situation: Situation,
    size: int,
    *,
    seed: int = SEED,
    repetitions: int = LIST_REPETITIONS,
    length: int = LIST_LENGTH,
) -> float:
    """Return how often Foresight is within 10% on simulated lists of many jobs.

    Each repetition makes a new list by drawing recorded jobs with repeats. Every
    copy draws its own original and changed run.
    """
    rng = evaluate.stream(seed, jobs.app, evaluate.LARGE_LISTS, size)
    sample_rng = evaluate.stream(seed, jobs.app, evaluate.SAMPLES, size)
    affected_rng = evaluate.stream(seed, jobs.app, evaluate.AFFECTED_JOBS)
    changed_table = jobs.longer if situation.longer_answers else jobs.changed
    ids = [f"{i:04}" for i in range(length)]
    errors = np.zeros(repetitions)
    for r in range(repetitions):
        picked = rng.integers(jobs.count, size=length)
        original_runs = rng.integers(jobs.runs, size=length)
        changed_runs = rng.integers(jobs.runs, size=length)
        if jobs.same_run:
            changed_runs = original_runs
        original = jobs.original[picked, original_runs]
        simple = jobs.simple[picked, original_runs]
        changed = changed_table[picked, changed_runs]
        if situation.change:
            changed = situation.change(changed, original, affected_rng)
        estimates = [
            JobEstimate(jobs.app, job_id, cost, guess, False)
            for job_id, cost, guess in zip(ids, original.tolist(), simple.tolist())
        ]
        chosen = choose_sample(estimates, size, sample_rng)
        sampled = np.array([job.key in chosen for job in estimates])
        measured = {estimates[i].key: int(changed[i]) for i in np.flatnonzero(sampled)}
        remaining = predict(estimates, measured, rng, draws=0).remaining
        actual = changed[~sampled].sum()
        errors[r] = abs(remaining - actual) / actual
    close = errors <= evaluate.CLOSE_ENOUGH + evaluate.ROUNDING
    return int(close.sum()) / repetitions


def jobs_needed(
    jobs: Jobs, situation: Situation, *, sizes: tuple[int, ...] = SIZES_TRIED, **settings
) -> int | None:
    """Return the smallest sample size that is within 10% often enough, or None."""
    for size in sizes:
        share = large_list_share(jobs, situation, size, **settings)
        if share >= evaluate.PASS_SHARE - evaluate.ROUNDING:
            return size
    return None


@dataclass(frozen=True)
class StressResult:
    case: str  # A comparison, or "unchanged <application>".
    situation: str
    result: SizeResult  # At 30 sampled jobs, on the recorded jobs.
    needed: int | None  # Sampled jobs needed for 1,000 jobs. None: more than 300.


def _task(task: tuple) -> StressResult:
    case, jobs, situation, settings, list_settings = task
    result = evaluate.grade_size(
        jobs,
        MAIN_SIZE,
        situation=situation.change,
        longer_answers=situation.longer_answers,
        **settings,
    )
    return StressResult(case, situation.name, result, jobs_needed(jobs, situation, **list_settings))


def stress_test(
    cases: dict[str, Jobs],
    *,
    seed: int = SEED,
    repetitions: int = evaluate.REPETITIONS,
    draws: int = evaluate.DRAWS,
    list_repetitions: int = LIST_REPETITIONS,
    workers: int = 1,
    progress: Callable | None = None,
) -> list[StressResult]:
    """Apply every situation to every case (name -> jobs)."""
    settings = {"seed": seed, "repetitions": repetitions, "draws": draws}
    list_settings = {"seed": seed, "repetitions": list_repetitions}
    tasks = [
        (name, jobs, situation, settings, list_settings)
        for name, jobs in cases.items()
        for situation in SITUATIONS
        # An unchanged application with no situation is trivially exact.
        if not (jobs.same_run and situation.name == "no situation")
    ]
    return evaluate.run_tasks(_task, tasks, workers, progress)
