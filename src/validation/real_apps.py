"""Grades the three external applications together: uv run python -m validation.real_apps

The protocols are docs/experiments/05-pr-agent-paperqa-gptme/pr-agent-protocol.md and docs/experiments/05-pr-agent-paperqa-gptme/agent-apps-protocol.md. The runs are
made by validation.campaign. --check counts them and shows no cost. --grade
grades all applications at once, saves the result and only then shows it. The
main database is only read. It makes no API calls and costs nothing.
"""

import argparse
import hashlib
import json
import math
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from foresight import app_config, evaluate, predictor, predictor_v2, prices, rehearsal
from foresight import ledger as ledger_module
from foresight.app_predict import changed_models
from foresight.predictor import JobEstimate
from foresight.predictor_v2 import StepRun, estimate, run_adaptively
from foresight.prices import PRICES, format_dollars
from foresight.runner import INTERRUPTED, SavedRun, database_lock, find_run, saved_run
from foresight.trace import cost_of_trace
from validation import __main__ as validation
from validation import holdout
from validation.long_list import PREDICTOR_V2_SHA256

ORIGINAL = "original"


@dataclass(frozen=True)
class App:
    """One application under test, and the rules fixed for it."""

    name: str  # As in its configuration file.
    config: str  # Paths from the project folder.
    jobs_file: str
    changes: tuple[str, ...]  # The code change and the model change.
    model_setting: str  # The setting that names the model.
    by_rank: bool = False  # Jobs run by rank; otherwise in a random order.
    # Whether rehearsals give the simple estimate. Not if the number of requests
    # changes between equal runs.
    rehearsal: bool = False
    confined: bool = False  # It runs commands written by the model.

    @property
    def versions(self) -> tuple[str, ...]:
        return (ORIGINAL, *self.changes)


@dataclass(frozen=True)
class Rules:
    """The sizes of the reduced plan. Only tests use other ones."""

    jobs: int = 60  # Of each application.
    job_limit: int = 30  # Jobs the predictor may run.
    block: int = 10
    check: int = 5  # Jobs of the cost check.
    repeat: int = 30


# Fixed in the protocols. Do not change them after seeing a cost.
PR_AGENT = App(
    "pr-agent", "apps/pr-agent.toml", "apps/pr-agent-jobs.json",
    ("prompt-change", "model-change"), "CONFIG__MODEL", by_rank=True, rehearsal=True,
)  # fmt: skip
PAPER_QA = App(
    "paper-qa", "apps/paper-qa.toml", "apps/paper-qa-jobs.json",
    ("release", "model-change"), "PQA_MODEL",
)  # fmt: skip
GPTME = App(
    "gptme", "apps/gptme.toml", "apps/gptme-jobs.json",
    ("release", "model-change"), "GPTME_JOB_MODEL", confined=True,
)  # fmt: skip
APPS = {app.name: app for app in (PR_AGENT, PAPER_QA, GPTME)}  # In the order they run.

# The criteria.
COUNTING_PERCENT = 95  # Jobs that must count.
ACCURATE_PERCENT = 80  # Criterion 2: repetitions within 10%.
COVERAGE_PERCENT = 85  # Criterion 3: repetitions with the cost in the range.
WORSE_BY_AT_MOST = 0.02  # Criterion 4: against the simple estimate, in any change.
ERROR_PERCENT = 5  # More application errors than this: no claim about connection.
ORDER_SEED = 0  # The order of the agents' jobs.
CHECK_SEED = 0  # Draws the jobs of the cost check.
REPEAT_SEED = 1  # Draws the jobs of the repeat.
RUN, REPEAT_RUN = 1, 2  # Run numbers of the saved runs.
# Problems that are the provider's or Foresight's, not the application's.
NOT_THE_APPLICATION = ("the provider", "the connection", "the gateway", "the cost of",
                       "blocked", INTERRUPTED, "stopped by")  # fmt: skip

METHODS = ("v2", "no rehearsal", "normal", "v1", "simple", "average")
LABELS = {
    "v2": "version 2", "no rehearsal": "v2, no rehearsal", "normal": "v2, normal limit",
    "v1": "version 1", "simple": "simple estimate", "average": "plain average",
}  # fmt: skip


@dataclass(frozen=True)
class Paths:
    project: Path
    main_db: Path
    rehearsal_db: Path
    plan: Path  # The limit and the size chosen after the cost check. To be committed.
    progress: Path
    results: Path

    # The extension has its own plan and progress, next to the first ones.
    @property
    def plan_2(self) -> Path:
        return self.plan.with_name(f"{self.plan.stem}-2.json")

    @property
    def progress_2(self) -> Path:
        return self.progress.with_name(f"{self.progress.stem}-2.json")

    @classmethod
    def real(cls, project: Path) -> "Paths":
        results = project / "data" / "results"
        return cls(
            project, ledger_module.DEFAULT_PATH, project / "data" / "rehearsal.db",
            project / "apps" / "three-apps-plan.json", results / "three-apps-progress.json",
            results,
        )  # fmt: skip

    @classmethod
    def simulated(cls, project: Path, folder: Path | str) -> "Paths":
        """Everything that is written goes into one folder, away from the real files."""
        folder = Path(folder).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        main_db = folder / "simulated.db"
        if rehearsal.is_main_database(main_db):
            raise ValueError("Simulated runs cannot use the main database.")
        return cls(
            project, main_db, folder / "rehearsal.db", folder / "plan.json",
            folder / "progress.json", folder / "results",
        )  # fmt: skip


@dataclass(frozen=True)
class Comparison:
    """The original against one changed version, on the jobs that count in both."""

    name: str
    app: str
    estimates: tuple[JobEstimate, ...]  # With the rehearsal, if the application has one.
    plain: tuple[JobEstimate, ...]  # Without it.
    costs: dict  # Job key -> cost of the changed version.
    limit: int
    planned: int  # Jobs in the list.
    rules: dict  # Job id -> the rule of its simple estimate.
    left_out: dict  # Job id -> why it does not count.


# --- Jobs ---


def job_list(app: App, project: Path, config, rules: Rules) -> dict[str, str]:
    """Return job -> checksum of the list, in the order the jobs run, after checking them."""
    listed = json.loads((project / app.jobs_file).read_text(encoding="utf-8"))
    listed = sorted(listed, key=lambda entry: entry["rank"])  # Equal ranks keep their order.
    if not app.by_rank:
        order = np.random.default_rng(ORDER_SEED).permutation(len(listed))
        listed = [listed[i] for i in order]
    chosen = {e["job"]: e["sha256"] for e in listed[: rules.jobs]}
    if len(chosen) != rules.jobs:
        raise evaluate.Ungradable(f"{app.name} has {len(chosen)} jobs, not {rules.jobs}.")
    for job, checksum in chosen.items():
        path = config.jobs_folder / job
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise evaluate.Ungradable(f"{job} is missing or is not the listed file.")
    return chosen


def check_jobs(jobs, rules: Rules) -> list[str]:
    return _draw(jobs, rules.check, CHECK_SEED)


def repeat_jobs(jobs, rules: Rules) -> list[str]:
    return sorted(_draw(jobs, rules.repeat, REPEAT_SEED))


def _draw(jobs, count: int, seed: int) -> list[str]:
    names = sorted(jobs)
    rng = np.random.default_rng(seed)
    return [names[i] for i in rng.choice(len(names), min(count, len(names)), replace=False)]


# --- Reading ---


def read_runs(
    database: Path, config, version: str, jobs, run_number: int = RUN
) -> dict[str, SavedRun | None]:
    """Read the saved runs of one version, without any way of writing."""
    found = {}
    label = config.label(version)
    try:
        for job in jobs:
            run = find_run(database, config.name, label, job, run_number, read_only=True)
            found[job] = saved_run(database, run, read_only=True) if run else None
    except sqlite3.Error as error:
        if "no such table: app_runs" in str(error):  # No application was ever run.
            return dict.fromkeys(jobs)
        raise evaluate.Ungradable(f"cannot read {database}: {error}") from None
    return found


def complete(saved: SavedRun | None) -> bool:
    return saved is not None and not saved.run.cut_short


def model_of(app: App, config, version: str) -> str:
    return config.version(version).env[app.model_setting].removeprefix("anthropic/")


def run_problems(app: App, config, version: str, runs: dict, jobs: dict) -> list[str]:
    """Why complete runs cannot be graded. Names only, no costs."""
    model = model_of(app, config, version)
    found = {}
    for job, saved in runs.items():
        if saved.run.input_hash != jobs[job]:
            why = "run with another input file"
        elif any(call.model != model for call in saved.trace.calls):
            why = f"asked for another model than {model}"
        elif saved.used_cost != cost_of_trace(saved.trace, PRICES):
            why = "saved at other prices than the price table's"
        else:
            continue
        found.setdefault(why, []).append(job)
    return [
        f"{app.name} {version}: {len(names)} job(s) {why}, such as {names[0]}."
        for why, names in found.items()
    ]


def read_rehearsals(database: Path, config, jobs: dict, names: tuple) -> dict:
    """Read the rehearsals of every job and version."""
    found = {}
    for version in names:
        found[version] = read_runs(database, config, version, jobs)
        unusable = [
            j for j, s in found[version].items() if s is None or s.run.input_hash != jobs[j]
        ]
        if unusable:
            raise evaluate.Ungradable(
                f"{len(unusable)} job(s) of {version} have no rehearsal of the listed file."
            )
    return found


def compare(
    name: str, config, originals: dict, changed: dict, rehearsals: dict, limit: int
) -> Comparison:
    """Put together one comparison. originals and changed map each job to its run."""
    left_out = {}
    for job, old in originals.items():
        for side, saved in ((ORIGINAL, old), (name, changed[job])):
            if not saved.counts:
                left_out[job] = f"{side}: {saved.run.problem or 'does not count'}"
                break
    counted = {job: old for job, old in originals.items() if job not in left_out}
    estimates = plain = ()
    rules = {}
    if counted:
        models = changed_models(config, ORIGINAL, name)
        old, new = rehearsals.get(ORIGINAL, {}), rehearsals.get(name, {})
        # The rules are fixed here, from the originals and the rehearsals only.
        with_it, rules = rehearsal.simple_estimates(counted, old, new, models, PRICES)
        without, _ = rehearsal.simple_estimates(counted, {}, {}, models, PRICES)
        estimates, plain = tuple(with_it), tuple(without)
    costs = {(config.name, job): changed[job].used_cost for job in counted}
    return Comparison(
        name, config.name, estimates, plain, costs, limit, len(originals), rules, left_out
    )


# --- Playing ---


def figures(costs: dict, sample: dict, remaining: float, low=None, high=None, success=False):
    """The numbers of one method in one repetition, named as in holdout.py."""
    total, run_total = sum(costs.values()), sum(sample.values())
    unseen = total - run_total
    ranged = low is not None
    above = ranged and unseen > high * (1 + evaluate.ROUNDING)
    below = ranged and unseen < low * (1 - evaluate.ROUNDING)
    return {
        "jobs": len(sample),
        "share": run_total / total,
        "error": abs(run_total + remaining - total) / total,
        "unseen_error": abs(remaining - unseen) / unseen if unseen else 0.0,
        "success": success,
        "inside": ranged and not above and not below,  # No range: not inside.
        "above": above,
        "below": below,
        "width": (high - low) / unseen if ranged and unseen else np.nan,
        "predicted": run_total + remaining,
    }


def one_repetition(one: Comparison, seed: int, r: int) -> dict:
    """Run version 2 once, and give every other method the same sample."""
    estimates, costs = list(one.estimates), one.costs

    def stream():
        return evaluate.stream(seed, one.app, holdout.ORDER, r)

    def adaptive(**limit):
        measured = {}

        def run(keys):
            found = {key: costs[key] for key in keys}
            measured.update(found)
            return StepRun(found)

        result = run_adaptively(estimates, run, stream(), **limit)
        if result.stop_reason not in (*holdout.ALLOWED_STOPS, "all jobs run"):
            raise RuntimeError(f"Version 2 stopped unexpectedly: {result.stop_reason}")
        return measured, result

    sample, result = adaptive(max_jobs=one.limit)
    unseen = len(costs) - len(sample)
    found = {
        "v2": figures(costs, sample, result.remaining, result.low, result.high, result.reached)
    }
    plain = estimate(list(one.plain), sample)
    found["no rehearsal"] = figures(costs, sample, plain.remaining, plain.low, plain.high)
    normal_sample, normal = adaptive()
    found["normal"] = figures(
        costs, normal_sample, normal.remaining, normal.low, normal.high, normal.reached
    )
    old = predictor.predict(estimates, sample, stream(), draws=0)
    found["v1"] = figures(costs, sample, old.remaining)
    simple = sum(job.simple_estimate for job in estimates if job.key not in sample)
    found["simple"] = figures(costs, sample, simple)
    found["average"] = figures(costs, sample, sum(sample.values()) / len(sample) * unseen)
    return found


def play(task: tuple) -> dict:
    """Play every repetition of one comparison."""
    one, seed, repetitions = task
    out = {}
    for r in range(repetitions):
        for method, values in one_repetition(one, seed, r).items():
            arrays = out.setdefault(method, {name: np.zeros(repetitions) for name in values})
            for name, value in values.items():
                arrays[name][r] = value
    return out


def summarise(one: Comparison, out: dict) -> dict:
    """The figures of one comparison and seed."""
    original = sum(job.original_cost for job in one.estimates)
    predicted = out["v2"]["predicted"] / original - 1
    return {
        "methods": holdout.summarise(out),
        "actual_change": sum(one.costs.values()) / original - 1,
        "predicted_change": [float(v) for v in np.percentile(predicted, (50, 5, 95))],
    }


# --- Judging ---


def enough(count: int, planned: int) -> bool:
    return 100 * count >= COUNTING_PERCENT * planned


def judge(app: App, comparisons: dict, results: dict, counted: dict, planned: int) -> dict:
    """Apply the four criteria to one application.

    counted maps each version to the jobs that count. comparisons and results are
    by the name of the change; results holds what summarise() returned, and
    nothing for a change without any job.
    """
    changes = {}
    for name in app.changes:
        done = enough(len(comparisons[name].estimates), planned)
        figures_of = results[name]["methods"]["v2"] if name in results else None
        reps = figures_of["repetitions"] if figures_of else 0
        ready = bool(done and reps)
        changes[name] = {
            "complete": done,
            "accurate": ready and 100 * figures_of["close"] >= ACCURATE_PERCENT * reps,
            "honest": ready and 100 * figures_of["inside"] >= COVERAGE_PERCENT * reps,
        }
    connected = all(enough(counted[v], planned) for v in app.versions) and all(
        change["complete"] for change in changes.values()
    )
    errors, improved = {}, False
    if all(change["complete"] for change in changes.values()):
        errors = {
            m: [results[name]["methods"][m]["error"] for name in app.changes]
            for m in ("v2", "simple", "average")
        }
        improved = sum(errors["v2"]) < sum(errors["simple"]) - evaluate.ROUNDING and all(
            v2 - simple <= WORSE_BY_AT_MOST + evaluate.ROUNDING
            for v2, simple in zip(errors["v2"], errors["simple"])
        )
    both = all(change["accurate"] and change["honest"] for change in changes.values())
    return {
        "changes": changes,
        "connected": connected,
        "improved": improved,
        "errors": {m: sum(v) / len(v) for m, v in errors.items()},
        "passed": bool(connected and both and improved),
    }


def application_error(saved: SavedRun) -> bool:
    """Whether the application itself failed on a job. A limit is not a failure."""
    problem = saved.run.problem
    return (
        bool(problem)
        and not saved.run.timed_out
        and not problem.startswith(NOT_THE_APPLICATION)
    )


def chance(originals: dict, repeats: dict, jobs: int) -> float | None:
    """How much the total of the same version changes by chance, in nanodollars."""
    differences = [
        s.used_cost - originals[job].used_cost
        for job, s in repeats.items()
        if s.counts and originals[job].counts
    ]
    if len(differences) < 2:
        return None
    return 2 * math.sqrt(jobs) * float(np.std(differences, ddof=1))


# --- Report ---


def _money(amount: float) -> str:
    return format_dollars(round(amount))


def _verdict_lines(verdict: dict) -> list[str]:
    def word(met: bool) -> str:
        return "met" if met else "NOT MET"

    lines = [f"1. Connection: {word(verdict['connected'])}"]
    for name, change in verdict["changes"].items():
        why = "" if change["complete"] else " (too few jobs count)"
        lines.append(
            f"2 and 3, {name}: accuracy {word(change['accurate'])}, honest range "
            f"{word(change['honest'])}{why}"
        )
    errors = verdict["errors"]
    detail = (
        f": average error {holdout._percent(errors['v2'])}, simple estimate "
        f"{holdout._percent(errors['simple'])}"
        if errors
        else ": a comparison has too few jobs"
    )
    lines.append(f"4. Improvement: {word(verdict['improved'])}{detail}")
    missed = [n for n, c in verdict["changes"].items() if not (c["accurate"] and c["honest"])]
    if missed:
        lines.append(f"No claim is made for: {', '.join(missed)}.")
    return lines


def _comparison_lines(one: Comparison, result: dict | None) -> list[str]:
    rehearsed = sum(rule == rehearsal.REHEARSED for rule in one.rules.values())
    lines = [
        "",
        f"{one.name}: {len(one.estimates)} of {one.planned} jobs count, job limit {one.limit}",
        f"  Rules: {rehearsed} from the rehearsal, {len(one.rules) - rehearsed} from the "
        "original's tokens",
    ]
    lines += [f"  left out: {job}: {why}" for job, why in sorted(one.left_out.items())]
    if result is None:
        return [*lines, "  No job counts, so nothing is graded."]
    middle, low, high = result["predicted_change"]
    methods = result["methods"]
    lines.append(
        f"  Actual change {result['actual_change']:+.1%}; predicted {middle:+.1%} (median; "
        f"90% of repetitions {low:+.1%} to {high:+.1%})"
    )
    for method in ("simple", "average"):
        share = methods[method]["close"] / methods[method]["repetitions"]
        met = 100 * share >= ACCURATE_PERCENT
        lines.append(
            f"  The {LABELS[method]} would {'also' if met else 'not'} meet criterion 2 "
            f"({share:.1%} within 10%)."
        )
    if abs(methods["v2"]["error"] - methods["average"]["error"]) < holdout.NO_DIFFERENCE:
        lines.append("  Version 2 and the plain average: no clear difference.")
    lines.append(holdout.TABLE_HEADER)
    for method in METHODS:
        row = dict(methods[method])
        if method == "no rehearsal":
            row.pop("successes")  # It has no success report of its own.
            lines.append(holdout._table_row(LABELS[method], row))
            share = row["inside"] / row["repetitions"]
            lines.append(f"    in range without rehearsal: {share:.1%}")
        else:
            lines.append(holdout._table_row(LABELS[method], row))
    return lines


def _version_figures(runs: dict) -> dict:
    """What one version cost, and how many jobs had trouble."""
    present = list(runs.values())
    counted = [s for s in present if s.counts]
    solved = []
    for s in present:
        try:
            solved.append(json.loads(s.run.result)["tests_pass"] is True)
        except (TypeError, ValueError, KeyError):
            pass  # This application, or this job, reports no result.
    return {
        "jobs": len(present),
        "counted": len(counted),
        "billed": sum(s.billed_cost for s in counted),
        "graded": sum(s.used_cost for s in counted),
        "spent": sum(s.spent for s in present),
        "application_errors": sum(application_error(s) for s in present),
        "solved": sum(solved) / len(present) if solved else None,
    }


def _version_lines(name: str, found: dict, runs: dict) -> list[str]:
    solved = found["solved"]
    lines = [
        f"{name}: {found['counted']} of {found['jobs']} jobs count; billed "
        f"{_money(found['billed'])}, graded {_money(found['graded'])}, all spending "
        f"{_money(found['spent'])}; application errors: {found['application_errors']}"
        + ("" if solved is None else f"; solved {solved:.0%}")
    ]
    for job, s in sorted(runs.items()):
        if s.run.held_seconds:
            ended = "; then ended by the time limit" if s.run.timed_out else ""
            lines.append(
                f"  held for the provider: {job}: {s.run.held_seconds:.0f} of "
                f"{s.run.provider_seconds:.0f} s of waiting{ended}"
            )
        if s.run.first_problem:
            extra = _money(s.spent - s.billed_cost)
            lines.append(f"  repeated: {job}: {s.run.first_problem} (extra {extra})")
        if not s.counts:
            lines.append(f"  not counted: {job}: {s.run.problem} (cost {_money(s.spent)})")
        elif s.run.problem:
            lines.append(f"  counted, with a problem: {job}: {s.run.problem}")
        elif s.trace.ended_early:
            lines.append(f"  counted, answer ended early: {job}: {s.trace.ended_early}")
    return lines


def _repeat_lines(originals: dict, repeats: dict) -> list[str]:
    pairs = [
        (originals[job].used_cost, s.used_cost)
        for job, s in repeats.items()
        if s.counts and originals[job].counts
    ]
    if not pairs:
        return ["", "repeat: no job was run twice and counts both times."]
    first, second = sum(a for a, _ in pairs), sum(b for _, b in pairs)
    each = sum(abs(b - a) / a for a, b in pairs) / len(pairs)
    return [
        "",
        f"repeat: {len(pairs)} jobs. First run {_money(first)}, second {_money(second)} "
        f"({second / first - 1:+.1%}). Average difference of one job: {each:.1%}.",
    ]


# --- Grading ---


@dataclass(frozen=True)
class Records:
    """Everything the grading of one application reads."""

    config: object
    jobs: dict
    runs: dict  # Version -> job -> run.
    rehearsals: dict
    repeats: dict  # Job -> the repeat runs that are complete.


def ended(progress: Path) -> bool:
    """Whether a run is complete, or the money limit stopped it for good."""
    state = json.loads(progress.read_text(encoding="utf-8")) if progress.is_file() else {}
    return bool(state.get("done") or state.get("limit_reached"))


def read_plans(paths: Paths) -> dict:
    """Return the first plan and its extension as one, once nothing more will run."""
    if not paths.plan.is_file():
        raise evaluate.Ungradable(f"there is no plan: {paths.plan}")
    if not paths.plan_2.is_file():
        raise evaluate.Ungradable(
            "it is not decided yet whether the left-out application is run. Run: "
            "python -m validation.campaign extend"
        )
    first, second = (
        json.loads(p.read_text(encoding="utf-8")) for p in (paths.plan, paths.plan_2)
    )
    for plan, progress in ((first, paths.progress), (second, paths.progress_2)):
        if plan["apps"] and not ended(progress):
            raise evaluate.Ungradable(f"a run has not ended. See {progress}.")
    return {
        "apps": first["apps"] + second["apps"],
        "jobs": first["jobs"] | second["jobs"],
        "versions": first["versions"] | second["versions"],
        "repeat": [n for plan in (first, second) if plan["repeat"] for n in plan["apps"]],
        "plans": [first, second],
    }


def load(app: App, paths: Paths, plan: dict, rules: Rules) -> Records | str:
    """Read one application, or say why it has no result. Shows no cost.

    Raises Ungradable if the records are wrong, which has to be put right before
    anything is graded.
    """
    if app.name not in plan["apps"]:
        return "left out of the plan, because it did not fit the money"
    config = app_config.load(paths.project / app.config)
    jobs = job_list(app, paths.project, config, rules)
    if list(jobs) != plan["jobs"][app.name]:
        raise evaluate.Ungradable(f"the job list of {app.name} is not the one of the plan.")
    if {v: config.label(v) for v in app.versions} != plan["versions"][app.name]:
        raise evaluate.Ungradable(f"{app.config} changed after the plan was made.")
    runs = {v: read_runs(paths.main_db, config, v, jobs) for v in app.versions}
    missing = sum(not complete(s) for found in runs.values() for s in found.values())
    if missing:
        return f"{missing} run(s) are not complete"
    problems = [x for v in app.versions for x in run_problems(app, config, v, runs[v], jobs)]
    again = repeat_jobs(jobs, rules) if app.name in plan["repeat"] else []
    found = read_runs(paths.main_db, config, ORIGINAL, again, REPEAT_RUN)
    repeats = {job: s for job, s in found.items() if complete(s)}
    problems += run_problems(app, config, ORIGINAL, repeats, jobs)
    if problems:
        raise evaluate.Ungradable("there is no result yet.\n  " + "\n  ".join(problems))
    rehearsals = {}
    if app.rehearsal:
        rehearsals = read_rehearsals(paths.rehearsal_db, config, jobs, app.versions)
    return Records(config, jobs, runs, rehearsals, repeats)


def grade_app(
    app: App, records: Records, rules: Rules, repetitions: int, workers: int
) -> tuple[dict, list[str]]:
    """Grade one application. Return what to save and its part of the report."""
    config, runs, originals = records.config, records.runs, records.runs[ORIGINAL]
    planned = len(records.jobs)
    comparisons = {
        name: compare(name, config, originals, runs[name], records.rehearsals, rules.job_limit)
        for name in app.changes
    }
    graded = [name for name, one in comparisons.items() if one.estimates]
    tasks = [(comparisons[n], seed, repetitions) for seed in holdout.SEEDS for n in graded]
    played = iter(
        evaluate.run_tasks(
            play, tasks, max(1, min(workers, 4)), validation._progress(f"Grading {app.name}")
        )
    )
    versions = {v: _version_figures(runs[v]) for v in app.versions}
    counted = {v: found["counted"] for v, found in versions.items()}
    seeds = {}
    for seed in holdout.SEEDS:
        results = {n: summarise(comparisons[n], next(played)) for n in graded}
        verdict = judge(app, comparisons, results, counted, planned)
        seeds[seed] = {"results": results, "verdict": verdict}

    official = seeds[holdout.SEEDS[0]]
    verdict = official["verdict"]
    errors = [
        v for v, f in versions.items() if 100 * f["application_errors"] > ERROR_PERCENT * planned
    ]
    claim = verdict["connected"] and not errors
    code = comparisons[app.changes[0]]
    # For as many jobs as the effect it is compared with is summed over.
    by_chance = chance(originals, records.repeats, len(code.estimates))
    effect = sum(code.costs.values()) - sum(j.original_cost for j in code.estimates)

    lines = [
        "",
        f"=== {app.name}: {'PASS' if verdict['passed'] else 'FAIL'} ===",
        *_verdict_lines(verdict),
        f"Claim about connection: {'yes' if claim else 'NONE'}",
    ]
    if errors:
        lines.append(f"More than {ERROR_PERCENT}% application errors in: {', '.join(errors)}")
    if by_chance is None:
        lines.append(
            "Chance: not measured, so it cannot be said whether the effect of "
            f"{code.name} is larger than chance."
        )
    else:
        separated = "larger than" if abs(effect) >= by_chance else "CANNOT be separated from"
        lines.append(
            f"Chance: {_money(by_chance)}. The effect of {code.name}, {_money(effect)}, is "
            f"{separated} chance."
        )
    for name, one in comparisons.items():
        lines += _comparison_lines(one, official["results"].get(name))
    lines += _repeat_lines(originals, records.repeats)
    lines += ["", "Jobs and costs of each version"]
    for version in app.versions:
        lines += _version_lines(version, versions[version], runs[version])
    if records.repeats:
        lines += _version_lines("repeat", _version_figures(records.repeats), records.repeats)
    lines += ["", "Other seeds (they do not change the result)"]
    for seed in holdout.SEEDS[1:]:
        lines += [f"  Seed {seed}:", *[f"  {x}" for x in _verdict_lines(seeds[seed]["verdict"])]]
    saved = {
        "passed": verdict["passed"],
        "connection_claim": claim,
        "chance": by_chance,
        "code_change_effect": effect,
        "versions": {v: config.label(v) for v in app.versions},
        "version_figures": versions,
        "job_costs": {
            v: {j: s.used_cost for j, s in runs[v].items() if s.counts} for v in app.versions
        },
        "repeat_costs": {j: s.used_cost for j, s in records.repeats.items() if s.counts},
        # Each job's rule and simple estimate, fixed before any changed cost was read.
        "estimates": {
            name: {
                job.job_id: {"rule": one.rules[job.job_id], "simple_estimate": job.simple_estimate}
                for job in one.estimates
            }
            for name, one in comparisons.items()
        },
        "seeds": seeds,
    }
    return saved, lines


def grade(
    apps: dict, paths: Paths, rules: Rules, repetitions: int, workers: int
) -> tuple[dict, str]:
    """Grade all applications. Nothing is graded unless all of them can be read."""
    if holdout.code_sha256(predictor_v2.__file__) != {"predictor_v2.py": PREDICTOR_V2_SHA256}:
        raise evaluate.Ungradable("predictor_v2.py is not the file tagged predictor-v2.")
    plan = read_plans(paths)
    records = {name: load(app, paths, plan, rules) for name, app in apps.items()}
    results, parts = {}, []
    for name, app in apps.items():
        found = records[name]
        if isinstance(found, str):
            results[name] = {"passed": False, "no_result": found}
            parts += ["", f"=== {name}: NO RESULT: {found} ==="]
        else:
            results[name], lines = grade_app(app, found, rules, repetitions, workers)
            parts += lines
    passed = all(result["passed"] for result in results.values())
    saved = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "passed": passed,
        "plan": plan,
        "seed": holdout.SEEDS[0],
        "repetitions": repetitions,
        "prices_checked_on": prices.PRICES_CHECKED_ON,
        "code_sha256": holdout.code_sha256(
            predictor_v2.__file__, predictor.__file__, __file__, rehearsal.__file__,
            holdout.__file__, evaluate.__file__,
        ),  # fmt: skip
        "apps": results,
    }
    lines = [
        "Test of three external applications",
        "",
        f"OVERALL RESULT: {'PASS' if passed else 'FAIL'}",
        *[
            f"  {name}: {'PASS' if r['passed'] else 'NO RESULT' if 'no_result' in r else 'FAIL'}"
            for name, r in results.items()
        ],
        "",
        "Within = share of repetitions within 10%; in range = the 90% range of the jobs not run.",
        *parts,
    ]
    return saved, "\n".join(lines)


def save_result(folder: Path, saved: dict, text: str) -> None:
    """Write the only result. An earlier one is never replaced."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "three-apps-result.json", "x", encoding="utf-8") as file:
        json.dump(saved, file, indent=1)
    (folder / "three-apps-result.txt").write_text(text + "\n", encoding="utf-8")


# --- Command ---


def main(
    argv: list[str] | None = None,
    *,
    project: Path = validation.PROJECT,
    apps: dict = APPS,
    rules: Rules = Rules(),
    repetitions: int = holdout.REPETITIONS,
) -> int:
    """The arguments after argv can be changed by the tests only."""
    parser = argparse.ArgumentParser(prog="validation.real_apps", description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="count the runs; no costs")
    group.add_argument("--grade", action="store_true")
    parser.add_argument("--simulated", metavar="FOLDER", help="grade a simulated campaign")
    parser.add_argument("--workers", type=int, default=4, help="at most 4")
    args = parser.parse_args(argv)
    try:
        paths = (
            Paths.simulated(project, args.simulated) if args.simulated else Paths.real(project)
        )
        if args.check:
            for app in apps.values():
                config = app_config.load(project / app.config)
                jobs = job_list(app, project, config, rules)
                for version in app.versions:
                    runs = read_runs(paths.main_db, config, version, jobs)
                    print(
                        f"{app.name} {version}: {sum(map(complete, runs.values()))} of "
                        f"{len(jobs)} complete"
                    )
            return 0
        if (paths.results / "three-apps-result.json").exists():
            raise evaluate.Ungradable(f"the result is already saved in {paths.results}.")
        # No run may start while grading: a restarted run still says it reached its limit.
        with database_lock(paths.main_db):
            saved, text = grade(apps, paths, rules, repetitions, args.workers)
            save_result(paths.results, saved, text)
    except (evaluate.Ungradable, ValueError, OSError) as error:
        print(f"Cannot grade: {error}", file=sys.stderr)
        return 2
    print(text)
    print(f"Saved in {paths.results}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
