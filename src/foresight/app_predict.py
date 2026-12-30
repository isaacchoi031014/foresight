"""Predicts what a changed version of an external application will cost.

The original's costs come from saved runs. A rehearsal with a simulated provider
improves the simple estimates. predictor_v2 then chooses jobs, which are run on
the changed version until the prediction is close enough.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from foresight import versions
from foresight.app_config import AppConfig
from foresight.predictor import JobEstimate
from foresight.predictor_v2 import (
    DEFAULT_MAX_JOBS,
    StepRun,
    hidden_risk_text,
    run_adaptively,
)
from foresight.prices import PRICES, format_dollars
from foresight.rehearsal import REHEARSED, rehearse, simple_estimates
from foresight.runner import (
    MAX_WORKERS,
    Runner,
    SavedRun,
    file_hash,
    find_run,
    saved_run,
)


@dataclass(frozen=True)
class Inputs:
    """Everything that decides which jobs are sampled, fixed before anything is paid."""

    originals: dict[str, SavedRun]  # The original's run of each job that has one.
    not_covered: list[dict]
    model_changes: dict[str, str]
    use_rehearsal: bool
    estimates: list[JobEstimate]
    rules: dict[str, str]


def prepare(
    config: AppConfig,
    database: Path,
    *,
    original: str,
    changed: str,
    run_number: int = 1,
    workers: int = MAX_WORKERS,
    use_rehearsal: bool = True,
    rehearsal_database: Path | str | None = None,
    apps_root: Path | str = versions.DEFAULT_ROOT,
    rehearsal_original: str | None = None,
) -> Inputs:
    """Read the original's runs and give each job its simple estimate. It costs nothing.

    rehearsal_original names a version to rehearse in place of the original.
    """
    before = rehearsal_original or original
    old_label = config.label(original)
    files = config.job_files()
    originals: dict[str, SavedRun] = {}
    not_covered = []
    for job in files:
        run = find_run(database, config.name, old_label, job, run_number)
        saved = saved_run(database, run) if run else None
        changed_input = run is not None and run.input_hash != file_hash(files[job])
        if saved and saved.counts and not changed_input:
            originals[job] = saved
        else:
            reason = (run.problem or "did not finish") if run else "not run yet"
            if changed_input:
                reason = "the input changed since the original run"
            not_covered.append({"job": job, "reason": reason,
                                "cost": saved.spent if saved else 0})
    if not originals:
        raise ValueError(
            f"No job has a saved run of {original!r} that counts (run {run_number}). "
            "Run the original version first."
        )

    # A recorded run is of another commit than the merge base, whose settings count.
    model_changes = changed_models(
        config, before, changed, any_commit=rehearsal_original is not None
    )  # fmt: skip
    used = {call.model for saved in originals.values() for call in saved.trace.calls}
    model_changes = {old: new for old, new in model_changes.items() if old in used}
    input_hashes = {job: saved.run.input_hash for job, saved in originals.items()}
    rehearsals = {}
    use_rehearsal = use_rehearsal and config.rehearsal
    if use_rehearsal:
        rehearsals = rehearse(
            config, [before, changed], list(originals), database=rehearsal_database,
            apps_root=apps_root, workers=workers, input_hashes=input_hashes,
        )
    # Fixed before any cost of the changed version is read.
    estimates, rules = simple_estimates(
        originals, rehearsals.get(before, {}), rehearsals.get(changed, {}), model_changes, PRICES
    )
    return Inputs(originals, not_covered, model_changes, use_rehearsal, estimates, rules)


def predict(
    config: AppConfig,
    runner: Runner,
    *,
    original: str,
    changed: str,
    run_number: int = 1,
    workers: int = MAX_WORKERS,
    seed: int = 0,
    use_rehearsal: bool = True,
    rehearsal_database: Path | str | None = None,
    max_jobs: int | None = None,
    inputs: "Inputs | None" = None,
) -> dict:
    """Run a sample of jobs on the changed version and return the prediction.

    max_jobs limits the sample. inputs are what prepare() already gave, so that the
    sample is exactly the one that the caller saw.
    """
    label = config.label(changed)
    found = inputs or prepare(
        config, runner.database, original=original, changed=changed, run_number=run_number,
        workers=workers, use_rehearsal=use_rehearsal, rehearsal_database=rehearsal_database,
        apps_root=runner.apps_root,
    )  # fmt: skip
    originals, estimates, rules = found.originals, found.estimates, found.rules
    not_covered, model_changes = found.not_covered, found.model_changes
    use_rehearsal = found.use_rehearsal
    input_hashes = {job: saved.run.input_hash for job, saved in originals.items()}

    changed_runs: dict[str, SavedRun] = {}
    not_started: list[str] = []
    measured: dict = {}  # The jobs that the predictor uses.
    stopped = None

    def run_changed(keys):
        nonlocal stopped
        batch = runner.run_jobs(
            changed, [job for _, job in keys], run_number=run_number, workers=workers,
            input_hashes=input_hashes,
        )
        stopped = batch.stopped or stopped
        not_started.extend(batch.not_started)
        costs, unfinished_cost = {}, 0
        for job, run in batch.runs.items():
            saved = changed_runs[job] = saved_run(runner.database, run)
            if saved.counts:
                costs[(config.name, job)] = saved.used_cost
                # Failed attempts within a successful run were also paid for.
                unfinished_cost += saved.spent - saved.billed_cost
            else:
                unfinished_cost += saved.spent
        if len(costs) == len(keys):  # The predictor does not use an incomplete step.
            measured.update(costs)
        return StepRun(costs, unfinished_cost)

    result = run_adaptively(
        estimates, run_changed, np.random.default_rng(seed),
        max_jobs=DEFAULT_MAX_JOBS if max_jobs is None else max_jobs,
    )

    # A job not started this time may have cost money in an earlier attempt.
    earlier_cost = 0
    for job in not_started:
        run = find_run(runner.database, config.name, label, job, run_number)
        if run:
            earlier_cost += saved_run(runner.database, run).spent

    original_total = sum(job.original_cost for job in estimates)
    total = low = high = percent = None
    if result.remaining is not None:
        total = result.measured_total + result.remaining
        percent = 100 * (total / original_total - 1)
        if result.low is not None:
            low = result.measured_total + result.low
            high = result.measured_total + result.high
    return {
        "app": config.name,
        "original": original,
        "changed": changed,
        "run": run_number,
        "jobs_in_list": len(estimates),
        "not_covered": not_covered,
        "model_changes": model_changes,
        "rehearsal": use_rehearsal,
        "rules": rules,
        "original_total": original_total,
        "predicted_total": total,
        "change_percent": percent,
        "low": low,
        "high": high,
        "target_reached": result.reached,
        "stop_reason": result.stop_reason,
        "stopped": stopped,
        "jobs_run": sorted(changed_runs),
        "jobs_used": result.jobs_run,
        "jobs_measured": sorted(job for _, job in measured),
        # (Recorded cost, new cost) of each job used in the prediction.
        "pairs": [
            (job.original_cost, measured[job.key]) for job in estimates if job.key in measured
        ],
        "not_started": not_started,
        "analysis_cost": sum(s.spent for s in changed_runs.values()) + earlier_cost,
        "original_runs_cost": sum(s.spent for s in originals.values())
        + sum(entry["cost"] for entry in not_covered),
        "failures": [
            {"job": job, "problem": s.run.problem or "did not finish", "cost": s.spent}
            for job, s in sorted(changed_runs.items())
            if not s.counts
        ],
        # These count, because they were billed, but the application had trouble.
        "application_problems": [
            {"job": job, "version": name, "problem": s.run.problem}
            for name, runs in ((original, originals), (changed, changed_runs))
            for job, s in sorted(runs.items())
            if s.counts and s.run.problem
        ],
        "repeated": [
            {"job": job, "version": name, "problem": s.run.first_problem,
             "extra_cost": s.spent - s.billed_cost}
            for name, runs in ((original, originals), (changed, changed_runs))
            for job, s in sorted(runs.items())
            if s.run.first_problem
        ],
        "uncertain_requests": sum(s.uncertain for s in changed_runs.values())
        + sum(s.uncertain for s in originals.values()),
        "hidden_risk": hidden_risk_text(result),
    }


def report_text(report: dict) -> str:
    """Write the prediction as plain text."""
    money = lambda amount: format_dollars(round(amount))
    lines = [
        f"Cost prediction for {report['app']}: {report['original']} -> {report['changed']}",
        f"Jobs in the list: {report['jobs_in_list']}",
        f"Original total:   {money(report['original_total'])}",
    ]
    if report["predicted_total"] is None:
        lines.append("Predicted total:  none")
    else:
        lines.append(
            f"Predicted total:  {money(report['predicted_total'])} "
            f"({report['change_percent']:+.1f}%)"
        )
        if report["low"] is None:
            lines.append("90% range:        not known")
        else:
            lines.append(f"90% range:        {money(report['low'])} to {money(report['high'])}")
    reached = "yes" if report["target_reached"] else "no"
    lines.append(f"Target reached:   {reached} ({report['stop_reason']})")
    if report["stopped"]:
        lines.append(f"Stopped:          {report['stopped']}")
    lines.append(
        f"Jobs run on the changed version: {len(report['jobs_run'])}, "
        f"used in the prediction: {report['jobs_used']}"
    )
    lines.append(
        f"Cost of the analysis: {money(report['analysis_cost'])} for the changed version, "
        f"{money(report['original_runs_cost'])} for the original runs (saved answers included)"
    )
    if report["model_changes"]:
        changes = ", ".join(f"{a} -> {b}" for a, b in report["model_changes"].items())
        lines.append(f"Model change:     {changes}")
    if report["rehearsal"]:
        rehearsed = sum(rule == REHEARSED for rule in report["rules"].values())
        lines.append(
            f"Simple estimates: {rehearsed} from the rehearsal, "
            f"{len(report['rules']) - rehearsed} from the original's tokens"
        )
    else:
        lines.append("Simple estimates: all from the original's tokens (no rehearsal)")
    if report["application_problems"]:
        lines.append(
            "Jobs counted although the application had a problem: "
            f"{len(report['application_problems'])}"
        )
        lines += [
            f"  {p['job']} ({p['version']}): {p['problem']}" for p in report["application_problems"]
        ]
    if report["repeated"]:
        lines.append(f"Jobs repeated after a temporary failure: {len(report['repeated'])}")
        lines += [
            f"  {r['job']} ({r['version']}): {r['problem']} (extra cost {money(r['extra_cost'])})"
            for r in report["repeated"]
        ]
    if report["failures"]:
        lines.append(f"Failed jobs on the changed version: {len(report['failures'])}")
        lines += [
            f"  {f['job']}: {f['problem']} (cost {money(f['cost'])})" for f in report["failures"]
        ]
    if report["not_started"]:
        lines.append(f"Jobs not started: {', '.join(report['not_started'])}")
    if report["not_covered"]:
        lines.append(
            f"NOT in the prediction, with no original run that counts: {len(report['not_covered'])}"
        )
        lines += [f"  {n['job']}: {n['reason']}" for n in report["not_covered"]]
    if report["uncertain_requests"]:
        lines.append(
            f"Requests with an uncertain cost: {report['uncertain_requests']} "
            "(counted at their highest possible cost)"
        )
    if report["hidden_risk"]:
        lines.append(report["hidden_risk"])
    return "\n".join(lines)


def changed_models(
    config: AppConfig, original: str, changed: str, *, any_commit: bool = False
) -> dict[str, str]:
    """Return old model -> new model, if a model setting is the only change.

    With any_commit, only the settings are compared, and the code may differ too.
    """
    old, new = config.version(original), config.version(changed)
    if (old.commit != new.commit and not any_commit) or set(old.env) != set(new.env):
        return {}
    changes = {}
    for name, value in old.env.items():
        if new.env[name] == value:
            continue
        # Frameworks often write the provider first, as in anthropic/claude-...
        before, after = (text.removeprefix("anthropic/") for text in (value, new.env[name]))
        if before not in PRICES or after not in PRICES:
            return {}
        changes[before] = after
    return changes
