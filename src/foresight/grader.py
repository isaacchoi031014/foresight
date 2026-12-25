"""Grades Foresight against the simple estimate, using jobs whose real cost is known.

Many random samples are tried. For each one, Foresight sees only the costs of
the sampled jobs and predicts the total of the others, which is then compared
with what those others really cost. This file only calculates: it reads no
files and makes no calls. All costs are in nanodollars.
"""

from collections import Counter
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

import numpy as np

from foresight.predictor import JobEstimate, choose_sample, predict, size_groups
from foresight.prices import format_dollars

# The pass criteria, fixed in docs/experiments/01-internal-apps/protocol.md. Do not change them after seeing results.
CLOSE_ENOUGH = 0.10  # A prediction is close if it is within 10% of the actual total.
PASS_SHARE = 0.80  # Criterion 1: at least this share of samples must be close, in every version.
ALLOWED_WORSE = 0.02  # Criterion 2: in no version is Foresight's error this much above the simple one.
MAIN_SIZE = 10  # Sampled jobs per application type. Only this size decides.
MIN_UNSEEN = 5  # A sample size needs at least this many jobs of each type left over.
# The overall result needs every one of these.
CHANGED_VERSIONS = (
    "sonnet-5-6",
    "opus-5-6",
    "long-instructions",
    "detailed-answers",
    "answer-check",
    "combined-change",
)

# The same seed for every version, so every version is graded on the same samples.
DEFAULT_SEED = 0

# Ignores the tiny rounding errors of decimal arithmetic.
ROUNDING = 1e-9


@dataclass(frozen=True)
class JobResult:
    """A job's estimate together with what it really cost on the changed version."""

    estimate: JobEstimate
    actual_cost: int
    original_flags: tuple[str, ...] = ()  # Why the job is flagged on the original.
    flags: tuple[str, ...] = ()  # Why it is flagged on this version.
    drifted: bool = False  # The recorded customer messages may not fit.

    @property
    def name(self) -> str:
        return f"{self.estimate.app_type}/{self.estimate.job_id}"


@dataclass(frozen=True)
class Scores:
    """Averages over all the random samples. Errors are shares of the actual cost."""

    share_close: float  # Share of samples where Foresight was within 10%.
    foresight_error: float
    simple_error: float
    simple_share_close: float
    simple_bias: float  # Average error with its sign: below zero means too low.


@dataclass(frozen=True)
class SizeResult:
    """How Foresight did with one sample size."""

    sample_size: int
    problem: str | None = None  # Why this size is not available. Then there are no scores.
    scores: Scores | None = None
    share_in_range: float | None = None  # How often the actual cost was in the 90% range.
    change_error: float | None = None  # Error of the cost change, as a share of original cost.
    by_type: dict[str, Scores] | None = None


@dataclass(frozen=True)
class NoChange:
    """The result for a version that changes no request. Nothing needs to be run."""

    predicted_change: int
    actual_change: int


@dataclass(frozen=True)
class Grade:
    jobs: dict[str, int]  # Number of jobs of each application type.
    original_flagged: list[str]
    flagged: list[str]
    drifted: list[str]
    sizes: list[SizeResult]
    passed: bool | None  # This version's own checks. None means it cannot be judged.
    no_change: NoChange | None
    picks: int
    seed: int

    @property
    def main(self) -> SizeResult | None:
        """The sample size that decides, or None if it was not tried."""
        return next((s for s in self.sizes if s.sample_size == MAIN_SIZE), None)

    @property
    def main_scores(self) -> Scores | None:
        """The scores that decide, or None if the main size was not available."""
        return self.main.scores if self.main else None


@dataclass(frozen=True)
class Checks:
    """What one version meets."""

    accurate: bool  # Criterion 1.
    never_much_worse: bool  # Criterion 2, the part that applies to each version.
    original_rule: bool  # Would pass the original, stricter rule.


@dataclass(frozen=True)
class Overall:
    """The result of the experiment, from all the changed versions together."""

    passed: bool | None  # None means there is no overall result.
    missing: list[str]  # Versions that are absent or cannot be graded.
    foresight_error: float | None  # Averages over the versions, with equal weight.
    simple_error: float | None


@dataclass(frozen=True)
class Sensitivity:
    """Whether the result depends on single jobs (leave one out)."""

    overall: bool  # Judged over all versions, or one version's own checks.
    passed: bool | None  # The result with all jobs.
    removals: int  # How many jobs were removed, one at a time.
    changed_by: list[str]  # Jobs whose removal turns a pass into a fail, or the reverse.
    not_judged_without: list[str]  # Jobs without which there is no result.
    # For each version: the share within 10% with all jobs, and its lowest and highest
    # value with one job removed.
    shares: dict[str, tuple[float, float, float]]
    picks: int


def grade(
    results: list[JobResult],
    *,
    picks: int = 1000,
    seed: int = DEFAULT_SEED,
    sample_sizes: tuple[int, ...] = (3, 5, 10, 15),
    draws: int = 1000,
) -> Grade:
    """Grade one version."""
    results = _checked(results, picks)
    jobs = dict(Counter(r.estimate.app_type for r in results))
    original_flagged = [f"{r.name}: {', '.join(r.original_flags)}" for r in results if r.original_flags]
    flagged = [f"{r.name}: {', '.join(r.flags)}" for r in results if r.flags]
    drifted = [r.name for r in results if r.drifted]
    notes = (jobs, original_flagged, flagged, drifted)

    if all(r.estimate.unchanged for r in results):
        return Grade(*notes, [], None, check_no_change(results, seed), picks, seed)

    sizes = [_grade_size(results, size, picks, seed, draws) for size in sample_sizes]
    passed = None
    for size in sizes:
        if size.sample_size == MAIN_SIZE and size.scores:
            checks = version_checks(size.scores)
            passed = checks.accurate and checks.never_much_worse
    return Grade(*notes, sizes, passed, None, picks, seed)


def version_checks(scores: Scores) -> Checks:
    """The pass rule for one version.

    1. Within 10% of the actual total in at least 80% of samples.
    2. Foresight's average error is at most 2 points above the simple estimate's.
    The original rule asked for a strictly smaller error instead of 2.
    """
    accurate = scores.share_close >= PASS_SHARE
    return Checks(
        accurate=accurate,
        never_much_worse=scores.foresight_error <= scores.simple_error + ALLOWED_WORSE + ROUNDING,
        original_rule=accurate and scores.foresight_error < scores.simple_error - ROUNDING,
    )


def judge_overall(scores: dict[str, Scores | None]) -> Overall:
    """The overall pass rule, from each version's scores.

    Every changed version must meet its own checks, and Foresight's error averaged
    over the versions must be strictly smaller than the simple estimate's.
    """
    missing = [name for name in CHANGED_VERSIONS if scores.get(name) is None]
    if missing:
        return Overall(None, missing, None, None)
    chosen = [scores[name] for name in CHANGED_VERSIONS]
    foresight = sum(s.foresight_error for s in chosen) / len(chosen)
    simple = sum(s.simple_error for s in chosen) / len(chosen)
    checks = [version_checks(s) for s in chosen]
    passed = foresight < simple - ROUNDING and all(
        c.accurate and c.never_much_worse for c in checks
    )
    return Overall(passed, [], foresight, simple)


def grade_versions(
    results_by_version: dict[str, list[JobResult]],
    *,
    picks: int = 1000,
    seed: int = DEFAULT_SEED,
    draws: int = 1000,
    workers: int = 1,
) -> dict[str, Grade]:
    """Grade several versions of the same jobs, on the same samples.

    workers is the number of processes to use. It does not change the results.
    """
    _check_same_jobs(results_by_version)
    tasks = [(results, picks, seed, draws) for results in results_by_version.values()]
    grades = _map(_grade_task, tasks, workers)
    return dict(zip(results_by_version, grades))


def _grade_task(task: tuple) -> Grade:
    results, picks, seed, draws = task
    return grade(results, picks=picks, seed=seed, draws=draws)


def _check_same_jobs(results_by_version: dict[str, list[JobResult]]) -> None:
    jobs = {
        name: sorted(r.estimate.key for r in results)
        for name, results in results_by_version.items()
    }
    first = next(iter(jobs), None)
    for name, keys in jobs.items():
        if keys != jobs[first]:
            different = sorted(set(keys) ^ set(jobs[first])) or "a job listed twice"
            raise ValueError(f"Versions {first} and {name} do not cover the same jobs: {different}")


def _map(function: Callable, tasks: list, workers: int) -> list:
    """Apply the function to every task, in order, using several processes if asked."""
    if workers <= 1 or len(tasks) <= 1:
        return [function(task) for task in tasks]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(function, tasks))


def check_no_change(results: list[JobResult], seed: int = DEFAULT_SEED) -> NoChange:
    """Predict the change of a version that changes no request, and compare."""
    jobs = [r.estimate for r in results]
    if not all(job.unchanged for job in jobs):
        raise ValueError("Some requests changed, so this is not a no-change version.")
    rng = np.random.default_rng(seed)
    if choose_sample(jobs, MAIN_SIZE, rng):
        raise ValueError("A version without changes must not need any job to be run.")
    predicted = round(predict(jobs, {}, rng, draws=0).remaining)
    original = sum(job.original_cost for job in jobs)
    return NoChange(
        predicted_change=predicted - original,
        actual_change=sum(r.actual_cost for r in results) - original,
    )


def leave_one_out(
    results_by_version: dict[str, list[JobResult]],
    *,
    picks: int = 1000,
    seed: int = DEFAULT_SEED,
    workers: int = 1,
) -> Sensitivity:
    """Judge the main sample size again with each job removed from every version.

    With one version, its own checks are judged; with several, the overall result.
    """
    _check_same_jobs(results_by_version)
    checked = {name: _checked(results, picks) for name, results in results_by_version.items()}
    overall = len(checked) > 1
    passed, shares = _judge((checked, overall, picks, seed))

    names = [(r.estimate.key, r.name) for r in next(iter(checked.values()))]
    outcomes = []
    if passed is not None:
        tasks = []
        for key, _ in names:
            without = {
                version: [r for r in results if r.estimate.key != key]
                for version, results in checked.items()
            }
            tasks.append((without, overall, picks, seed))
        outcomes = _map(_judge, tasks, workers)

    changed_by = []
    not_judged = []
    for (_, name), (without, _) in zip(names, outcomes):
        if without is None:
            not_judged.append(name)
        elif without != passed:
            changed_by.append(name)
    ranges = {}
    for version, share in shares.items():
        others = [s[version] for _, s in outcomes if s[version] is not None]
        if share is not None and others:
            ranges[version] = (share, min(others), max(others))
    return Sensitivity(overall, passed, len(outcomes), changed_by, not_judged, ranges, picks)


def _judge(task: tuple) -> tuple[bool | None, dict[str, float | None]]:
    """Return the result and each version's share within 10%, for one set of jobs."""
    results_by_version, overall, picks, seed = task
    scores = {}
    for version, results in results_by_version.items():
        scores[version] = None
        if results:
            # The ranges do not affect passing, so they are not calculated.
            graded = grade(results, picks=picks, seed=seed, sample_sizes=(MAIN_SIZE,), draws=0)
            scores[version] = graded.main_scores
    shares = {version: s.share_close if s else None for version, s in scores.items()}
    if overall:
        return judge_overall(scores).passed, shares
    [only] = scores.values()
    if only is None:
        return None, shares
    checks = version_checks(only)
    return checks.accurate and checks.never_much_worse, shares


def _checked(results: list[JobResult], picks: int) -> list[JobResult]:
    """Refuse results that cannot be graded. Return them in a fixed order."""
    if not results:
        raise ValueError("There are no results to grade.")
    if picks < 1:
        raise ValueError("At least one random sample is needed.")
    if any(r.actual_cost <= 0 or r.estimate.original_cost <= 0 for r in results):
        raise ValueError("Every job must have a cost above zero.")
    return sorted(results, key=lambda r: r.estimate.key)


def _grade_size(
    results: list[JobResult], size: int, picks: int, seed: int, draws: int
) -> SizeResult:
    jobs = [r.estimate for r in results]
    problem = _size_problem(jobs, size)
    if problem:
        return SizeResult(size, problem=problem)

    # Choosing samples and drawing ranges use separate random numbers, so that
    # the samples do not depend on the version being graded.
    sample_rng = np.random.default_rng([seed, size, 0])
    range_rng = np.random.default_rng([seed, size, 1])
    types = sorted({job.app_type for job in jobs})
    # For each sample: Foresight's signed error and the simple estimate's.
    overall = []
    per_type = {app_type: [] for app_type in types}
    in_range = []
    change_errors = []
    for _ in range(picks):
        sample = choose_sample(jobs, size, sample_rng)
        # The predictor is given the sampled costs and nothing else.
        measured = {r.estimate.key: r.actual_cost for r in results if r.estimate.key in sample}
        prediction = predict(jobs, measured, range_rng, draws)
        unseen = [r for r in results if r.estimate.key not in sample]

        actual = sum(r.actual_cost for r in unseen)
        overall.append(_errors(prediction.remaining, unseen))
        for app_type in types:
            of_type = [r for r in unseen if r.estimate.app_type == app_type]
            per_type[app_type].append(_errors(prediction.by_type[app_type], of_type))
        original = sum(r.estimate.original_cost for r in unseen)
        # Both changes start from the original cost, so their difference is this.
        change_errors.append(abs(prediction.remaining - actual) / original)
        if prediction.low is not None:
            in_range.append(
                prediction.low * (1 - ROUNDING) <= actual <= prediction.high * (1 + ROUNDING)
            )

    return SizeResult(
        size,
        scores=_scores(overall),
        share_in_range=sum(in_range) / len(in_range) if in_range else None,
        change_error=sum(change_errors) / picks,
        by_type={app_type: _scores(errors) for app_type, errors in per_type.items()},
    )


def _size_problem(jobs: list[JobEstimate], size: int) -> str | None:
    """Say why a sample size is not available, or return None if it is."""
    for app_type in sorted({job.app_type for job in jobs}):
        typed = [job for job in jobs if job.app_type == app_type]
        if all(job.unchanged for job in typed):
            continue
        if len(typed) - size < MIN_UNSEEN:
            return (
                f"{app_type} has {len(typed)} jobs, but {size + MIN_UNSEEN} are needed "
                f"to leave {MIN_UNSEEN} unseen"
            )
        if size < len(size_groups(typed)):
            return f"{size} jobs cannot cover the size groups of {app_type}"
    return None


def _errors(predicted: float, unseen: list[JobResult]) -> tuple[float, float]:
    """Return the signed errors of Foresight and the simple estimate on the same jobs."""
    actual = sum(r.actual_cost for r in unseen)
    simple = sum(r.estimate.simple_estimate for r in unseen)
    return (predicted - actual) / actual, (simple - actual) / actual


def _scores(errors: list[tuple[float, float]]) -> Scores:
    foresight, simple = (np.array(column) for column in zip(*errors))

    def share_close(column: np.ndarray) -> float:
        return int((np.abs(column) <= CLOSE_ENOUGH + ROUNDING).sum()) / len(column)

    return Scores(
        share_close=share_close(foresight),
        foresight_error=float(np.abs(foresight).mean()),
        simple_error=float(np.abs(simple).mean()),
        simple_share_close=share_close(simple),
        simple_bias=float(simple.mean()),
    )


def format_report(grade: Grade, version: str, *, show_original_flags: bool = True) -> str:
    """Show one version's grade as plain text. It gives no overall result."""
    counts = ", ".join(f"{app_type} {count}" for app_type, count in grade.jobs.items())
    lines = [
        f"Grade for version: {version}",
        f"Jobs: {sum(grade.jobs.values())} ({counts})",
    ]
    if show_original_flags:
        lines += _flag_lines("on the original", grade.original_flagged)
    lines += [
        *_flag_lines("on this version", grade.flagged),
        f"Jobs with possible drift (a warning only): {len(grade.drifted)}",
        *[f"  {job}" for job in grade.drifted],
        "",
    ]
    if grade.no_change:
        lines += [
            "This version changes no request, so no jobs need to be run.",
            f"Predicted change in cost: {format_dollars(grade.no_change.predicted_change)}",
            f"Actual change in cost: {format_dollars(grade.no_change.actual_change)}",
            "The pass criteria are not used for a version without changes.",
        ]
        return "\n".join(lines)
    return "\n".join([*lines, *_verdict(grade), *_details(grade)])


def format_overall(grades: dict[str, Grade]) -> str:
    """Show the overall result and a table of the changed versions."""
    overall = judge_overall({name: grade.main_scores for name, grade in grades.items()})
    if overall.passed is None:
        lines = [
            "OVERALL RESULT: NONE. These versions are missing or cannot be graded: "
            f"{', '.join(overall.missing)}."
        ]
    else:
        lines = [
            f"OVERALL RESULT: {'PASS' if overall.passed else 'FAIL'}",
            f"Average error over the six versions: Foresight {overall.foresight_error:.2%}, "
            f"simple estimate {overall.simple_error:.2%} (Foresight's must be smaller).",
            f"Every version must also be within {CLOSE_ENOUGH:.0%} in at least {PASS_SHARE:.0%} "
            "of samples (check 1), and have an error at most "
            f"{ALLOWED_WORSE * 100:.0f} points above the simple estimate's (check 2).",
        ]
    row = "{:<19}{:>12}{:>11}{:>9}{:>13}{:>14}{:>9}{:>9}{:>15}"
    lines += [
        "",
        row.format(
            "version", f"within {CLOSE_ENOUGH:.0%}", "Foresight", "simple", "simple bias",
            "change error", "check 1", "check 2", "original rule",
        ),
    ]
    judged = original_passes = 0
    for name in CHANGED_VERSIONS:
        scores = grades[name].main_scores if name in grades else None
        if scores is None:
            lines.append(f"{name:<19}not available")
            continue
        checks = version_checks(scores)
        judged += 1
        original_passes += checks.original_rule
        lines.append(
            row.format(
                name,
                f"{scores.share_close:.1%}",
                f"{scores.foresight_error:.2%}",
                f"{scores.simple_error:.2%}",
                f"{scores.simple_bias:+.2%}",
                f"{grades[name].main.change_error:.2%}",
                "met" if checks.accurate else "NOT MET",
                "met" if checks.never_much_worse else "NOT MET",
                "would pass" if checks.original_rule else "would fail",
            )
        )
    lines += [
        "",
        "Foresight and simple are average errors. A simple bias below zero means that the simple "
        "estimate was too low. Change error is Foresight's error on the change in cost, as a "
        "share of the original cost.",
        "answer-check reuses saved original answers, which makes it easier to predict.",
        "This rule is easier to pass than the original one, which required a smaller error in "
        f"every one of the six versions. Of the {judged} graded, {original_passes} would have "
        "passed under the original rule.",
    ]
    return "\n".join(lines)


def format_sensitivity(sensitivity: Sensitivity) -> str:
    """Show the leave-one-out check as plain text."""
    title = f"Leave-one-out check ({MAIN_SIZE} sampled jobs, {sensitivity.picks} samples each)"
    if sensitivity.passed is None:
        return f"{title}: not run, because there is no result to check."
    what = "overall result" if sensitivity.overall else "result of this version's own checks"
    value = "PASS" if sensitivity.passed else "FAIL"
    if not sensitivity.overall:
        value = "MET" if sensitivity.passed else "NOT MET"
    where = " from all versions" if sensitivity.overall else ""
    return "\n".join(
        [
            title,
            f"Each of {sensitivity.removals} jobs was removed{where} in turn. "
            f"The {what} with all jobs is {value}.",
            *([f"Share of samples within {CLOSE_ENOUGH:.0%}:"] if sensitivity.shares else []),
            *[
                f"  {version}: {full:.1%} with all jobs; {low:.1%} to {high:.1%} "
                "with one job removed"
                for version, (full, low, high) in sensitivity.shares.items()
            ],
            "The result can also change because of the average errors, which are not shown here.",
            "Removing a job also changes the size groups and the random samples. A move of a "
            "few points can be chance, so a listed job is not proof that it decides the result.",
            f"Removals that change the result: {len(sensitivity.changed_by)}",
            *[f"  {job}" for job in sensitivity.changed_by],
            "Removals after which the result cannot be judged: "
            f"{len(sensitivity.not_judged_without)}",
            *[f"  {job}" for job in sensitivity.not_judged_without],
        ]
    )


def _flag_lines(where: str, flagged: list[str]) -> list[str]:
    return [
        f"Jobs flagged {where}: {len(flagged)} (an answer cut off, refused or unfinished, or an "
        "earlier attempt that may have been charged; all are still counted)",
        *[f"  {job}" for job in flagged],
    ]


def _verdict(grade: Grade) -> list[str]:
    main = grade.main
    if grade.passed is None:
        why = main.problem if main else f"the sample size of {MAIN_SIZE} was not tried"
        return [f"THIS VERSION CANNOT BE JUDGED ({why}).", ""]

    scores = main.scores
    checks = version_checks(scores)
    accurate, close = (
        "met" if met else "NOT MET" for met in (checks.accurate, checks.never_much_worse)
    )
    return [
        f"THIS VERSION'S OWN CHECKS: {'MET' if grade.passed else 'NOT MET'}",
        f"With {MAIN_SIZE} sampled jobs per application type, all types together.",
        f"1. Within {CLOSE_ENOUGH:.0%} of the actual total of the jobs not sampled in "
        f"{scores.share_close:.1%} of samples (needs at least {PASS_SHARE:.0%}): {accurate}",
        f"2. Average error: Foresight {scores.foresight_error:.2%}, simple estimate "
        f"{scores.simple_error:.2%} (Foresight's may be at most "
        f"{ALLOWED_WORSE * 100:.0f} points larger): {close}",
        "Under the original, stricter rule (a smaller error in this version), it "
        f"{'would' if checks.original_rule else 'would not'} have passed.",
        "The overall result needs all six changed versions (--version all).",
        "",
    ]


def _details(grade: Grade) -> list[str]:
    lines = [
        f"Details, from {grade.picks} random samples of each size (seed {grade.seed}).",
        "Each sample predicts the total cost of the jobs that were not sampled.",
        "An error is how far off a prediction is, as a share of the actual cost.",
        "The samples reuse the same jobs, so a result close to 80% is inconclusive.",
        "Different sample sizes leave different jobs unseen, so do not compare them directly.",
    ]
    for size in grade.sizes:
        lines += ["", f"{size.sample_size} sampled jobs per application type"]
        if size.problem:
            lines.append(f"  Not available: {size.problem}.")
            continue
        in_range = "unknown" if size.share_in_range is None else f"{size.share_in_range:.1%}"
        lines += [
            *_score_lines("all types", size.scores),
            *[line for name, scores in size.by_type.items() for line in _score_lines(name, scores)],
            "  All types: the actual total of the jobs not sampled was inside the 90% range in "
            f"{in_range} of samples (the aim is 90%; somewhat less is expected with small samples)",
            f"  All types: error of the predicted cost change {size.change_error:.2%} "
            "of the original cost",
        ]
    return lines


def _score_lines(name: str, scores: Scores) -> list[str]:
    bias = f"{abs(scores.simple_bias):.2%}"
    if bias == "0.00%":
        bias = "with no bias"
    else:
        bias = f"on average {bias} {'too low' if scores.simple_bias < 0 else 'too high'}"
    return [
        f"  {name}",
        f"    Foresight: average error {scores.foresight_error:.2%}; within "
        f"{CLOSE_ENOUGH:.0%} in {scores.share_close:.1%} of samples",
        f"    Simple estimate: average error {scores.simple_error:.2%}; within "
        f"{CLOSE_ENOUGH:.0%} in {scores.simple_share_close:.1%} of samples; {bias}",
    ]
