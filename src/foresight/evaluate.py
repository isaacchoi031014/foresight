"""Grades Foresight on records made by other people, as fixed in docs/experiments/02-exgentic-tau2/protocol.md.

A "comparison" is an original version of an application and one changed version,
with the recorded runs of the same jobs. Each "repetition" plays one possible
history: every job gets one of its recorded runs, a few jobs are sampled, and
the predictor guesses the total changed cost of the others.

This file only calculates: it reads no files and makes no calls. All costs are
in nanodollars.
"""

import hashlib
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field, replace

import numpy as np

from foresight.baseline import job_estimates
from foresight.locked import check_unlocked
from foresight.predictor import JobEstimate, choose_sample, predict
from foresight.trace import Prices, Trace, cost_of_trace

# Fixed in docs/experiments/02-exgentic-tau2/protocol.md before any result was seen. Do not change them.
SIZES = (3, 5, 10, 20, 30)
MAIN_SIZE = 30  # Only this sample size decides.
APPROXIMATE_RANGE_SIZES = (3, 5)  # Too few jobs to call the range a 90% range.
REPETITIONS = 1000
SEED = 0  # Only this seed decides.
OTHER_SEEDS = (1, 2)  # Reported, but they do not change the result.
DRAWS = 2_000  # Draws used for the range.
CLOSE_ENOUGH = 0.10  # A prediction is close if it is within 10% of the actual cost.
PASS_SHARE = 0.80  # Condition 1: share of repetitions that must be close.
COVERAGE_SHARE = 0.85  # Condition 2: share of ranges that must hold the actual cost.
COMPARISONS = 14
COMPARISONS_NEEDED = 12  # So many must meet both conditions.
AGENT_CHANGES = 4  # All must meet both, to claim that agent changes work.
CLEAR_DIFFERENCE = 0.005  # Smaller gaps to random sampling are "no clear difference".

ROUNDING = 1e-9  # Ignores the tiny rounding errors of decimal arithmetic.

METHODS = ("foresight", "simple", "random", "ungrouped")
NOT_ACHIEVABLE = (
    "Not achievable with this number of unseen jobs, because identical runs differ too much."
)
CANNOT_SEPARATE = (
    "Chance and real differences between jobs cannot be separated, because each job was run once."
)

# What each stream of random numbers is for. These numbers are part of the
# "address" of a stream, so never change or reuse them.
ORIGINAL_RUNS = 0
CHANGED_RUNS = 1
SAMPLES = 2
RANGE = 3
RANDOM_SAMPLES = 4
AFFECTED_JOBS = 5  # Used by the stress tests.
LARGE_LISTS = 6  # Used by the stress tests.


class Ungradable(Exception):
    """The records of a comparison are not complete enough to grade it."""


@dataclass(frozen=True)
class Comparison:
    """One original version and one changed version, with their recorded runs."""

    name: str
    app: str
    kind: str  # "model" or "agent": what was changed.
    original: tuple[Trace, ...]
    changed: tuple[Trace, ...]
    model_changes: Mapping[str, str] = field(default_factory=dict)  # Old model -> new one.
    runs_per_job: int = 1  # More than 1: every job must have exactly this many runs.
    min_jobs: int = 1
    problem: str | None = None  # Set by whoever loaded the records, if they are incomplete.


@dataclass(frozen=True)
class Jobs:
    """The costs of one comparison, ready to be drawn from. Rows are jobs, columns runs."""

    app: str
    job_ids: tuple[str, ...]
    estimates: tuple[tuple[JobEstimate, ...], ...]
    original: np.ndarray
    simple: np.ndarray
    changed: np.ndarray
    longer: np.ndarray  # The changed cost if every answer were twice as long.
    unmatched_original: int = 0  # Jobs only the original has. They are left out.
    unmatched_changed: int = 0
    same_run: bool = False  # An unchanged application: the changed run is the original one.

    @property
    def count(self) -> int:
        return len(self.job_ids)

    @property
    def runs(self) -> int:
        return self.original.shape[1]

    def without(self, job_id: str) -> "Jobs":
        """Return the same jobs with one of them removed (for leave-one-out)."""
        keep = [i for i, other in enumerate(self.job_ids) if other != job_id]
        return replace(
            self,
            job_ids=tuple(self.job_ids[i] for i in keep),
            estimates=tuple(self.estimates[i] for i in keep),
            original=self.original[keep],
            simple=self.simple[keep],
            changed=self.changed[keep],
            longer=self.longer[keep],
        )


@dataclass(frozen=True)
class Scores:
    """How one method did over all repetitions. Errors are shares of the actual cost."""

    error: float  # Average size of the error.
    median_error: float
    share_close: float  # Share of repetitions within 10%.
    sample_cost: float = 0.0  # Average cost of running the sample, in nanodollars.


@dataclass(frozen=True)
class SizeResult:
    """The results for one sample size."""

    size: int
    problem: str | None = None  # Why this size is not available. Then there is nothing else.
    methods: dict[str, Scores] | None = None
    coverage: float | None = None  # How often the actual cost was inside Foresight's range.
    above: float | None = None  # How often the actual cost was above the range.
    below: float | None = None
    width_median: float | None = None  # Width of the range as a share of the actual cost.
    width_p95: float | None = None
    # Only with several runs per job: results against the average of the runs.
    mean_methods: dict[str, Scores] | None = None
    mean_coverage: float | None = None
    perfect: Scores | None = None  # A prediction that knows each unseen job's average cost.


@dataclass(frozen=True)
class Pairing:
    """Results when every job uses the same recorded trial of each version."""

    original_run: int  # The position of the trial: 1 is the first.
    changed_run: int
    result: SizeResult
    cost_ratio: float  # Total changed cost divided by total original cost.


@dataclass(frozen=True)
class ComparisonResult:
    name: str
    app: str
    kind: str
    problem: str | None = None  # Why it cannot be graded.
    jobs: int = 0
    runs: int = 0
    unmatched_original: int = 0
    unmatched_changed: int = 0
    sizes: dict[int, SizeResult] = field(default_factory=dict)
    largest_ratios: list[tuple[str, float]] = field(default_factory=list)
    median_ratio: float | None = None
    pairings: list[Pairing] = field(default_factory=list)

    @property
    def main(self) -> SizeResult | None:
        """The deciding result, or None if there is none."""
        result = self.sizes.get(MAIN_SIZE)
        return result if result and not result.problem and self.problem is None else None


@dataclass(frozen=True)
class Overall:
    passed: bool | None  # None means there is no overall result.
    reasons: list[str]  # Why there is none.
    # Without an overall result, the figures below cover only the graded comparisons.
    graded: int = 0
    met: int = 0  # Comparisons that meet both conditions.
    enough_met: bool | None = None  # Criterion 1.
    improved: bool | None = None  # Criterion 2.
    errors: dict[str, float] = field(default_factory=dict)  # Method -> average over comparisons.
    smaller_than_simple: int = 0  # Comparisons where Foresight's error was smaller.
    by_kind: dict[str, dict] = field(default_factory=dict)  # "model" and "agent" separately.
    claims: list[str] = field(default_factory=list)  # Limits on what may be claimed.


def stream(seed: int, app: str, purpose: int, *more: int) -> np.random.Generator:
    """Return the random numbers for one purpose in one application.

    The stream depends only on these values (the SeedSequence "spawn key" is the
    application's name turned into a number, the purpose, and for some purposes
    the sample size). So all comparisons of an application get the same
    original runs and samples, whatever else is run, in any number of processes.
    """
    app_number = int.from_bytes(hashlib.sha256(app.encode()).digest()[:4], "big")
    sequence = np.random.SeedSequence(seed, spawn_key=(app_number, purpose, *more))
    return np.random.default_rng(sequence)


def prepare(comparison: Comparison, prices: Prices, *, allow_locked: bool = False) -> Jobs:
    """Check that the records are complete, and price every run.

    Raises Ungradable with the reason if a comparison cannot be graded.
    """
    check_unlocked(comparison.app, allow_locked)
    for trace in (*comparison.original, *comparison.changed):
        check_unlocked(trace.app, allow_locked)
        if trace.app != comparison.app:
            raise ValueError(f"{comparison.name}: a trace of another application, {trace.app!r}.")
    if comparison.problem:
        raise Ungradable(comparison.problem)

    original = _by_job(comparison.original)
    changed = _by_job(comparison.changed)
    needed = comparison.runs_per_job
    only_original = sorted(set(original) - set(changed))
    only_changed = sorted(set(changed) - set(original))
    if needed > 1 and (only_original or only_changed):
        raise Ungradable(
            f"{len(only_original) + len(only_changed)} job(s) do not have {needed} runs in both "
            "versions."
        )
    job_ids = tuple(sorted(set(original) & set(changed)))
    wrong = [j for j in job_ids if len(original[j]) != needed or len(changed[j]) != needed]
    if wrong:
        raise Ungradable(f"{len(wrong)} job(s) do not have {needed} run(s) in both versions.")
    if len(job_ids) < comparison.min_jobs:
        raise Ungradable(
            f"Only {len(job_ids)} jobs are shared, but {comparison.min_jobs} are needed."
        )
    _check_models(
        comparison,
        [t for j in job_ids for t in original[j]],
        [t for j in job_ids for t in changed[j]],
        prices,
    )
    for versions in (original, changed):
        zero = sum(cost_of_trace(trace, prices) == 0 for j in job_ids for trace in versions[j])
        if zero:
            raise Ungradable(f"{zero} run(s) have a cost of zero.")

    # One list of estimates for each run position, then turned into one row per job.
    by_run = [
        job_estimates([original[j][run] for j in job_ids], comparison.model_changes, prices)
        for run in range(needed)
    ]
    estimates = tuple(zip(*by_run))

    def table(versions, price: Callable[[Trace], int]) -> np.ndarray:
        return np.array([[price(t) for t in versions[j]] for j in job_ids], dtype=np.int64)

    return Jobs(
        app=comparison.app,
        job_ids=job_ids,
        estimates=estimates,
        original=table(original, lambda t: cost_of_trace(t, prices)),
        simple=np.array([[e.simple_estimate for e in row] for row in estimates], dtype=np.int64),
        changed=table(changed, lambda t: cost_of_trace(t, prices)),
        longer=table(changed, lambda t: cost_of_trace(double_output(t), prices)),
        unmatched_original=len(only_original),
        unmatched_changed=len(only_changed),
    )


def double_output(trace: Trace) -> Trace:
    """Return the trace with every answer twice as long. The inputs stay the same."""
    calls = tuple(replace(c, output_tokens=2 * c.output_tokens) for c in trace.calls)
    return replace(trace, calls=calls)


def _by_job(traces: Iterable[Trace]) -> dict[str, list[Trace]]:
    """Group one version's runs by job, each job's runs in run order."""
    traces = list(traces)
    if len({t.version for t in traces}) > 1:
        raise ValueError("The traces of one side must all be of the same version.")
    if len({t.key for t in traces}) != len(traces):
        raise ValueError("The same run of a job is listed twice.")
    jobs = {}
    for trace in sorted(traces, key=lambda t: (t.job_id, t.run)):
        jobs.setdefault(trace.job_id, []).append(trace)
    return jobs


def _check_models(
    comparison: Comparison, originals: list[Trace], changed: list[Trace], prices: Prices
) -> None:
    """Raise Ungradable if the model names in the records cannot be priced as listed."""
    used = {c.model for t in originals for c in t.calls}
    models = used | {c.model for t in changed for c in t.calls}
    unpriced = (models | set(comparison.model_changes.values())) - set(prices)
    if unpriced:
        raise Ungradable(f"No price is listed for: {', '.join(sorted(unpriced))}.")
    if not comparison.model_changes:
        return
    # A model with no new name would silently be priced at the old price.
    missed = used - set(comparison.model_changes)
    if missed:
        raise Ungradable(f"No new model is given for: {', '.join(sorted(missed))}.")
    unused = set(comparison.model_changes) - used
    if unused:
        raise Ungradable(f"No original request uses: {', '.join(sorted(unused))}.")


def run_picks(seed: int, jobs: Jobs, purpose: int, repetitions: int) -> np.ndarray:
    """For every repetition and job, which recorded run is used (0 is the first)."""
    return stream(seed, jobs.app, purpose).integers(jobs.runs, size=(repetitions, jobs.count))


def simulate(
    jobs: Jobs,
    size: int,
    *,
    seed: int = SEED,
    repetitions: int = REPETITIONS,
    draws: int = DRAWS,
    situation: "Callable | None" = None,
    longer_answers: bool = False,
    fixed_runs: tuple[int, int] | None = None,
) -> dict[str, np.ndarray]:
    """Play every repetition and return one number per repetition for each quantity.

    situation(changed, original, rng) may alter the changed costs (stress tests).
    fixed_runs = (original, changed) uses that trial for every job instead of
    drawing one. The predictor is given the drawn original run of every job and
    the drawn changed run of the sampled jobs, and nothing else.
    """
    n = jobs.count
    if fixed_runs is None:
        original_picks = run_picks(seed, jobs, ORIGINAL_RUNS, repetitions)
        changed_picks = (
            original_picks
            if jobs.same_run
            else run_picks(seed, jobs, CHANGED_RUNS, repetitions)
        )
    else:
        original_picks = np.full((repetitions, n), fixed_runs[0])
        changed_picks = np.full((repetitions, n), fixed_runs[1])
    sample_rng = stream(seed, jobs.app, SAMPLES, size)
    range_rng = stream(seed, jobs.app, RANGE, size)
    random_rng = stream(seed, jobs.app, RANDOM_SAMPLES, size)
    affected_rng = stream(seed, jobs.app, AFFECTED_JOBS)

    changed_table = jobs.longer if longer_answers else jobs.changed
    job_means = changed_table.mean(axis=1)
    rows = np.arange(n)
    names = (
        "actual", "foresight", "low", "high", "simple", "sample_cost", "mean_actual",
        "random_actual", "random", "ungrouped", "random_cost", "random_mean_actual",
    )  # fmt: skip
    out = {name: np.zeros(repetitions) for name in names}

    for r in range(repetitions):
        picks = original_picks[r]
        estimates = [jobs.estimates[i][run] for i, run in enumerate(picks)]
        original = jobs.original[rows, picks]
        simple = jobs.simple[rows, picks]
        changed = changed_table[rows, changed_picks[r]]
        if situation:
            # Chosen before the sample, from separate random numbers.
            changed = situation(changed, original, affected_rng)

        # Foresight, with its own sample.
        chosen = choose_sample(estimates, size, sample_rng)
        sampled = np.array([job.key in chosen for job in estimates])
        measured = {estimates[i].key: int(changed[i]) for i in np.flatnonzero(sampled)}
        prediction = predict(estimates, measured, range_rng, draws)
        unseen = ~sampled
        out["actual"][r] = changed[unseen].sum()
        out["foresight"][r] = prediction.remaining
        out["low"][r] = np.nan if prediction.low is None else prediction.low
        out["high"][r] = np.nan if prediction.high is None else prediction.high
        out["simple"][r] = simple[unseen].sum()
        out["sample_cost"][r] = changed[sampled].sum()
        out["mean_actual"][r] = job_means[unseen].sum()

        # The two other methods share one plain random sample.
        picked = np.zeros(n, dtype=bool)
        picked[random_rng.choice(n, size=size, replace=False)] = True
        rest = ~picked
        out["random_actual"][r] = changed[rest].sum()
        out["random"][r] = changed[picked].mean() * (n - size)
        out["ungrouped"][r] = changed[picked].sum() / simple[picked].sum() * simple[rest].sum()
        out["random_cost"][r] = changed[picked].sum()
        out["random_mean_actual"][r] = job_means[rest].sum()
    return out


def grade_size(jobs: Jobs, size: int, **settings) -> SizeResult:
    """Grade one sample size."""
    if size >= jobs.count:
        return SizeResult(size, problem=f"{size} samples leave no unseen job of {jobs.count}")
    # The job averages are of the recorded costs, so they do not fit altered costs.
    repeated = jobs.runs > 1 and settings.get("situation") is None
    return summarise(size, simulate(jobs, size, **settings), repeated)


def summarise(size: int, out: dict[str, np.ndarray], repeated: bool) -> SizeResult:
    """Turn the numbers of every repetition into the figures that are reported."""
    costs = {
        "foresight": out["sample_cost"].mean(),
        "simple": 0.0,  # Runs nothing.
        "random": out["random_cost"].mean(),
        "ungrouped": out["random_cost"].mean(),
    }

    def methods(actual_of_sample: str, actual_of_random: str) -> dict[str, Scores]:
        actual = {
            "foresight": out[actual_of_sample],
            "simple": out[actual_of_sample],
            "random": out[actual_of_random],
            "ungrouped": out[actual_of_random],
        }
        return {m: score(out[m], actual[m], float(costs[m])) for m in METHODS}

    low, high, actual = out["low"], out["high"], out["actual"]
    ranged = not np.isnan(low).any()
    figures = {}
    if ranged:
        above = actual > high * (1 + ROUNDING)
        below = actual < low * (1 - ROUNDING)
        width = (high - low) / actual
        figures = {
            "coverage": int((~above & ~below).sum()) / len(actual),
            "above": float(above.mean()),
            "below": float(below.mean()),
            "width_median": float(np.median(width)),
            "width_p95": float(np.percentile(width, 95)),
        }
    if repeated:
        mean = out["mean_actual"]
        figures["mean_methods"] = methods("mean_actual", "random_mean_actual")
        figures["perfect"] = score(mean, actual)
        if ranged:
            inside = (low * (1 - ROUNDING) <= mean) & (mean <= high * (1 + ROUNDING))
            figures["mean_coverage"] = int(inside.sum()) / len(mean)
    return SizeResult(size, methods=methods("actual", "random_actual"), **figures)


def score(predicted: np.ndarray, actual: np.ndarray, sample_cost: float = 0.0) -> Scores:
    errors = np.abs(predicted - actual) / actual
    return Scores(
        error=float(errors.mean()),
        median_error=float(np.median(errors)),
        share_close=int((errors <= CLOSE_ENOUGH + ROUNDING).sum()) / len(errors),
        sample_cost=sample_cost,
    )


def meets_accuracy(result: SizeResult) -> bool:
    """Within 10% of the actual cost in at least 80% of repetitions."""
    return result.methods["foresight"].share_close >= PASS_SHARE - ROUNDING


def meets_coverage(result: SizeResult) -> bool:
    """The 90% range holds the actual cost in at least 85% of repetitions."""
    return result.coverage is not None and result.coverage >= COVERAGE_SHARE - ROUNDING


def meets_both(result: SizeResult) -> bool:
    return meets_accuracy(result) and meets_coverage(result)


def job_ratios(jobs: Jobs, largest: int = 5) -> tuple[list[tuple[str, float]], float]:
    """Return the largest cost ratios of single jobs (changed / original), and the middle one."""
    ratios = jobs.changed.mean(axis=1) / jobs.original.mean(axis=1)
    order = np.argsort(-ratios, kind="stable")[:largest]
    return [(jobs.job_ids[i], float(ratios[i])) for i in order], float(np.median(ratios))


def run_tasks(
    function: Callable, tasks: list, workers: int = 1, progress: Callable | None = None
) -> list:
    """Apply the function to every task, using several processes if asked.

    The answers come back in the order of the tasks. progress(done, total) is
    called after each one.
    """
    answers = [None] * len(tasks)
    if workers <= 1 or len(tasks) <= 1:
        for i, task in enumerate(tasks):
            answers[i] = function(task)
            if progress:
                progress(i + 1, len(tasks))
        return answers
    with ProcessPoolExecutor(max_workers=workers) as pool:
        waiting = {pool.submit(function, task): i for i, task in enumerate(tasks)}
        for done, future in enumerate(as_completed(waiting), start=1):
            answers[waiting[future]] = future.result()
            if progress:
                progress(done, len(tasks))
    return answers


def _size_task(task: tuple) -> SizeResult:
    jobs, size, settings = task
    return grade_size(jobs, size, **settings)


def _pairing_task(task: tuple) -> Pairing:
    jobs, original_run, changed_run, settings = task
    result = grade_size(jobs, MAIN_SIZE, fixed_runs=(original_run, changed_run), **settings)
    ratio = jobs.changed[:, changed_run].sum() / jobs.original[:, original_run].sum()
    return Pairing(original_run + 1, changed_run + 1, result, float(ratio))


def prepare_all(
    comparisons: Iterable[Comparison], prices: Prices
) -> tuple[dict[str, Jobs], dict[str, str]]:
    """Price every comparison. Return the gradable ones, and why the others are not."""
    ready, problems = {}, {}
    for comparison in comparisons:
        if comparison.name in ready or comparison.name in problems:
            raise ValueError(f"Comparison listed twice: {comparison.name}")
        try:
            ready[comparison.name] = prepare(comparison, prices)
        except Ungradable as error:
            problems[comparison.name] = str(error)
    return ready, problems


def evaluate(
    comparisons: list[Comparison],
    ready: dict[str, Jobs],
    problems: dict[str, str],
    *,
    seed: int = SEED,
    sizes: tuple[int, ...] = SIZES,
    repetitions: int = REPETITIONS,
    draws: int = DRAWS,
    pairings: bool = True,
    workers: int = 1,
    progress: Callable | None = None,
) -> list[ComparisonResult]:
    """Grade every comparison at every sample size."""
    settings = {"seed": seed, "repetitions": repetitions, "draws": draws}
    names = [c.name for c in comparisons if c.name in ready]
    tasks = [(ready[name], size, settings) for name in names for size in sizes]
    answers = iter(run_tasks(_size_task, tasks, workers, progress))
    by_size = {name: {size: next(answers) for size in sizes} for name in names}

    repeated = [n for n in names if pairings and ready[n].runs > 1 and MAIN_SIZE in sizes]
    pairing_tasks = [
        (ready[name], i, j, settings)
        for name in repeated
        for i in range(ready[name].runs)
        for j in range(ready[name].runs)
    ]
    pairing_answers = iter(run_tasks(_pairing_task, pairing_tasks, workers, progress))
    paired = {n: [next(pairing_answers) for _ in range(ready[n].runs ** 2)] for n in repeated}

    results = []
    for comparison in comparisons:
        name = comparison.name
        facts = (name, comparison.app, comparison.kind)
        if name in problems:
            results.append(ComparisonResult(*facts, problem=problems[name]))
            continue
        jobs = ready[name]
        largest, median = job_ratios(jobs)
        results.append(
            ComparisonResult(
                *facts,
                jobs=jobs.count,
                runs=jobs.runs,
                unmatched_original=jobs.unmatched_original,
                unmatched_changed=jobs.unmatched_changed,
                sizes=by_size[name],
                largest_ratios=largest,
                median_ratio=median,
                pairings=paired.get(name, []),
            )
        )
    return results


def judge(results: list[ComparisonResult]) -> Overall:
    """Apply the pass criteria of docs/experiments/02-exgentic-tau2/protocol.md at 30 sampled jobs."""
    reasons = [f"{r.name}: {r.problem}" for r in results if r.problem]
    reasons += [
        f"{r.name}: no result with {MAIN_SIZE} sampled jobs"
        for r in results
        if not r.problem and r.main is None
    ]
    if len({r.name for r in results}) != COMPARISONS or len(results) != COMPARISONS:
        reasons.append(f"There must be {COMPARISONS} comparisons, but there are {len(results)}.")

    graded = [r for r in results if r.main]
    met = sum(meets_both(r.main) for r in graded)

    def average(chosen: list[ComparisonResult]) -> dict[str, float | None]:
        return {
            m: sum(r.main.methods[m].error for r in chosen) / len(chosen) if chosen else None
            for m in METHODS
        }

    errors = average(graded)
    by_kind = {}
    for kind in ("model", "agent"):
        chosen = [r for r in graded if r.kind == kind]
        by_kind[kind] = {
            "count": len(chosen),
            "met": sum(meets_both(r.main) for r in chosen),
            "errors": average(chosen),
        }

    claims = []
    agents = by_kind["agent"]
    if agents["met"] < AGENT_CHANGES:
        claims.append(
            f"Do not claim that Foresight works for agent changes: only {agents['met']} of "
            f"{AGENT_CHANGES} meet the first criterion."
        )
    smaller = sum(
        r.main.methods["foresight"].error < r.main.methods["simple"].error - ROUNDING
        for r in graded
    )
    figures = (len(graded), met)
    if reasons:
        return Overall(
            None, reasons, *figures, None, None, errors, smaller, by_kind, claims
        )

    if abs(errors["foresight"] - errors["random"]) < CLEAR_DIFFERENCE - ROUNDING:
        claims.append(
            "There is no clear difference between Foresight and plain random sampling: their "
            f"average errors differ by less than {CLEAR_DIFFERENCE * 100} points."
        )
    enough = met >= COMPARISONS_NEEDED
    improved = all(errors["foresight"] < errors[m] - ROUNDING for m in ("simple", "random"))
    return Overall(
        enough and improved, [], *figures, enough, improved, errors, smaller, by_kind, claims
    )


def failure_cases(results: list[ComparisonResult]) -> dict[str, list[str]]:
    """For every comparison that misses a condition, say what the figures show."""
    cases = {}
    for result in results:
        main = result.main
        if main is None or meets_both(main):
            continue
        why = []
        if not meets_accuracy(main):
            why.append(
                f"Within {CLOSE_ENOUGH:.0%} in only "
                f"{main.methods['foresight'].share_close:.1%} of repetitions."
            )
            if main.perfect is None:
                why.append(CANNOT_SEPARATE)
            elif main.perfect.share_close < PASS_SHARE - ROUNDING:
                why.append(NOT_ACHIEVABLE)
            else:
                why.append(
                    f"A perfect-knowledge prediction is within {CLOSE_ENOUGH:.0%} in "
                    f"{main.perfect.share_close:.1%}, so it can be met in principle."
                )
        if not meets_coverage(main):
            if main.coverage is None:
                why.append("No range could be calculated.")
            else:
                why.append(
                    f"The range held the actual cost in only {main.coverage:.1%} (actual above "
                    f"it in {main.above:.1%}, below in {main.below:.1%})."
                )
        why.append(
            f"Unevenness of the change: the largest job cost ratio is "
            f"{result.largest_ratios[0][1]:.2f}, the middle one {result.median_ratio:.2f}."
        )
        cases[result.name] = why
    return cases


@dataclass(frozen=True)
class LeaveOneOut:
    """Whether the overall result depends on single jobs."""

    passed: bool | None  # The result with all jobs.
    removals: int
    changed_by: list[str]  # "app/job" whose removal turns a pass into a fail, or the reverse.
    not_judged_without: list[str]
    met_lowest: int | None  # Fewest and most comparisons met, over all removals.
    met_highest: int | None

    @property
    def fragile(self) -> bool:
        return bool(self.changed_by)


def leave_one_out(
    results: list[ComparisonResult],
    ready: dict[str, Jobs],
    *,
    seed: int = SEED,
    repetitions: int = REPETITIONS,
    draws: int = DRAWS,
    workers: int = 1,
    progress: Callable | None = None,
) -> LeaveOneOut:
    """Remove each job in turn from all comparisons of its application, and judge again."""
    official = judge(results)
    if official.passed is None:
        return LeaveOneOut(None, 0, [], [], None, None)
    settings = {"seed": seed, "repetitions": repetitions, "draws": draws}
    removals = sorted({(jobs.app, job_id) for jobs in ready.values() for job_id in jobs.job_ids})
    affected = [
        [r.name for r in results if r.app == app and job_id in ready[r.name].job_ids]
        for app, job_id in removals
    ]
    tasks = [
        (ready[name].without(job_id), MAIN_SIZE, settings)
        for (_, job_id), names in zip(removals, affected)
        for name in names
    ]
    answers = iter(run_tasks(_size_task, tasks, workers, progress))

    changed_by, not_judged, met = [], [], []
    for (app, job_id), names in zip(removals, affected):
        new = {name: next(answers) for name in names}
        verdict = judge(
            [
                replace(r, sizes={MAIN_SIZE: new[r.name]}) if r.name in new else r
                for r in results
            ]
        )
        if verdict.passed is None:
            not_judged.append(f"{app}/{job_id}")
            continue
        met.append(verdict.met)
        if verdict.passed != official.passed:
            changed_by.append(f"{app}/{job_id}")
    return LeaveOneOut(
        official.passed,
        len(removals),
        changed_by,
        not_judged,
        min(met, default=None),
        max(met, default=None),
    )
