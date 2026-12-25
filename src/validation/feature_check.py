"""Measures how much job features could improve predictions, at best.

The plan and its decision rule are in docs/predictor/v4/feature-check.md. This is a
check on records that were already graded, not a test. No paid requests.

    uv run python -m validation.feature_check
"""

import json
import sys
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np

import validation.__main__ as validation
from foresight.baseline import simple_estimate
from foresight.importers import mini_swe
from foresight.list_prices import LIST_PRICES
from foresight.predictor import size_groups
from foresight.prices import PRICES
from foresight.trace import Trace, all_input, cost_of_trace
from validation import compare_v3, comparisons, holdout, long_list, real_apps
from validation.load import load

LIMIT = 0.934  # Continue only if the error ratio is at most this. Do not change it.
RUN = 30  # Jobs that would be measured.
REHEARSED = "pr-agent"  # Its simple estimates come from rehearsals.
CUTOFF = 1e-6  # Features that nearly duplicate each other share one weight.
FEATURES = ("input part", "requests", "first input")
PENALTIES = tuple(10.0**power for power in range(-4, 5))


def features(trace: Trace, model_changes: Mapping[str, str], prices) -> tuple[float, ...]:
    """What is known about a job before the changed version is run, in the order of FEATURES."""
    calls = tuple(
        replace(call, model=model_changes.get(call.model, call.model), output_tokens=0)
        for call in trace.calls
    )
    first = min(trace.calls, key=lambda call: call.order)
    reading = cost_of_trace(replace(trace, calls=calls), prices)
    return (float(reading), float(len(trace.calls)), float(all_input(first)))


# --- Fitting ---


def leave_one_out(columns: np.ndarray, y: np.ndarray) -> np.ndarray:
    """The error of each job, predicted by a least-squares fit to all the others."""
    x = np.asarray(columns, dtype=float).reshape(len(y), -1)
    errors = np.empty(len(y))
    for i in range(len(y)):
        others = np.arange(len(y)) != i
        rest, centre = x[others], x[others].mean(axis=0)
        spread = rest.std(axis=0)
        varies = spread > 1e-9 * np.abs(rest).max(axis=0)
        scaled = (rest[:, varies] - centre[varies]) / spread[varies]
        average = y[others].mean()
        slopes = np.linalg.lstsq(scaled, y[others] - average, rcond=CUTOFF)[0]
        errors[i] = y[i] - average - (x[i, varies] - centre[varies]) / spread[varies] @ slopes
    return errors


def ridge_leave_one_out(columns: np.ndarray, y: np.ndarray, penalty: float) -> np.ndarray:
    """The same for ridge regression, with the scale of all jobs and the usual shortcut."""
    x = columns[:, columns.std(axis=0) > 1e-9 * np.abs(columns).max(axis=0)]
    x = np.column_stack([np.ones(len(y)), (x - x.mean(axis=0)) / x.std(axis=0)])
    weights = np.full(x.shape[1], penalty * len(y))
    weights[0] = 0.0  # The constant is not held back.
    hat = x @ np.linalg.solve(x.T @ x + np.diag(weights), x.T)
    return (y - hat @ y) / (1 - np.diag(hat))


def expected_error(errors: np.ndarray, groups: list[np.ndarray], total: float) -> float:
    """The expected error of the whole list with RUN jobs run, as a share of its cost."""
    variance = sum(len(g) * errors[g].var(ddof=1) for g in groups)
    return float(np.sqrt((len(errors) - RUN) / RUN * variance) / total)


def learning(jobs: int, added: int) -> float:
    """What learning more numbers from RUN jobs adds, beyond what leave-one-out includes."""
    return float(np.sqrt((1 + added / (RUN - 5)) * (jobs - 2 - added) / (jobs - 2)))


def flexible(columns: np.ndarray) -> np.ndarray:
    """The columns with their squares, products and logarithms."""
    scaled = columns / np.maximum(columns.mean(axis=0), 1e-12)
    pairs = [scaled[:, i] * scaled[:, j] for i in range(scaled.shape[1]) for j in range(i + 1)]
    return np.column_stack([scaled, *pairs, np.log(scaled + 1e-3)])


def expected_errors(
    simple: np.ndarray, extra: np.ndarray, y: np.ndarray, groups: list
) -> dict[str, float]:
    """The expected error with the simple estimate alone ("v2") and with each set of features."""

    def fitted(*columns) -> float:
        return expected_error(leave_one_out(np.column_stack(columns), y), groups, y.sum())

    count = len(y)
    found = {"v2": fitted(simple), "all": fitted(simple, extra) * learning(count, 3)}
    for i, name in enumerate(FEATURES):
        found[name] = fitted(simple, extra[:, i]) * learning(count, 1)
    # Without the cost of learning, and with the best penalty for the same jobs:
    # this figure is too good for a sample of RUN jobs.
    wide = flexible(np.column_stack([simple, extra]))
    found["flexible"] = min(
        expected_error(ridge_leave_one_out(wide, y, p), groups, y.sum()) for p in PENALTIES
    )
    return found


def check(case: compare_v3.Case, known: list[list[tuple[float, ...]]]) -> dict[str, float]:
    """Average the errors of one comparison over all pairs of an original and a changed run."""
    found = []
    for run in range(case.runs):
        jobs = [row[run] for row in case.estimates]
        place = {job.key: i for i, job in enumerate(jobs)}
        groups = [np.array([place[job.key] for job in part]) for part in size_groups(jobs).values()]
        simple = np.array([job.simple_estimate for job in jobs], dtype=float)
        extra = np.array([row[run] for row in known])
        for column in range(case.runs):
            y = case.changed[:, column].astype(float)
            found.append(expected_errors(simple, extra, y, groups))
    return {name: float(np.mean([one[name] for one in found])) for name in found[0]}


# --- Loading ---


def known_features(data: Path, cases: list[compare_v3.Case]) -> dict[str, list]:
    """The features of every comparison: one row per job, one entry per recorded run."""
    runs: dict[str, dict[str, list[tuple]]] = {}

    def add(name: str, traces, changes, prices) -> None:
        rows = runs.setdefault(name, {})
        for trace in sorted(traces, key=lambda t: (t.job_id, t.run)):
            found = features(trace, changes, prices), simple_estimate(trace, changes, prices)
            rows.setdefault(trace.job_id, []).append(found)

    for listed, locked in ((comparisons.COMPARISONS, False), (holdout.HOLDOUT, True)):
        found, _ = load(
            data / "external", list(listed), allow_locked=locked, domains=holdout.DOMAINS
        )
        for one in found:
            add(one.name, one.original, one.model_changes, LIST_PRICES)
    folder = data / "external" / "mini-swe-tokens"
    original = mini_swe.traces(
        mini_swe.load_table(folder, long_list.ORIGINAL), long_list.ORIGINAL, allow_locked=True
    )
    old = {call.model for trace in original for call in trace.calls}
    for version in long_list.CHANGED:
        changed = mini_swe.traces(
            mini_swe.load_table(folder, version), version, allow_locked=True
        )
        (new,) = {call.model for trace in changed for call in trace.calls}
        add(version, original, {model: new for model in old}, LIST_PRICES)
    paths, rules = real_apps.Paths.real(validation.PROJECT), real_apps.Rules()
    plan = real_apps.read_plans(paths)
    for app in real_apps.APPS.values():
        records = real_apps.load(app, paths, plan, rules)
        for name in app.changes:
            changes = real_apps.changed_models(records.config, real_apps.ORIGINAL, name)
            saved = records.runs[real_apps.ORIGINAL].values()
            add(f"{app.name}: {name}", [one.trace for one in saved], changes, PRICES)
    return {case.name: in_order(case, runs[case.name]) for case in cases}


def in_order(case: compare_v3.Case, runs: Mapping[str, list[tuple]]) -> list[list[tuple]]:
    """The features in the order of the comparison's jobs and runs.

    runs holds the features and the simple estimate of every run of every job. The
    estimate must be that of the comparison, which shows that the right runs were
    joined. PR-Agent's estimates come from rehearsals instead, so they may differ.
    """
    ordered = []
    for row in case.estimates:
        found = runs[row[0].job_id]
        if len(found) != case.runs:
            raise ValueError(f"{case.name}: the runs of the features and the costs differ.")
        same = [one.simple_estimate for one in row] == [estimate for _, estimate in found]
        if not same and case.app != REHEARSED:
            raise ValueError(f"{case.name}: the features belong to other runs than the costs.")
        ordered.append([values for values, _ in found])
    return ordered


# --- Result ---


def judge(cases: list[compare_v3.Case], results: list[dict[str, float]]) -> dict:
    """Average within each application, then over the applications, and apply the rule."""
    names = list(results[0])
    by_app = {
        app: {n: float(np.mean([r[n] for c, r in zip(cases, results) if c.app == app]))
              for n in names}
        for app in sorted({case.app for case in cases})
    }  # fmt: skip

    def ratio(apps) -> dict[str, float]:
        average = {n: float(np.mean([by_app[app][n] for app in apps])) for n in names}
        return {n: average[n] / average["v2"] for n in names if n != "v2"}

    total = ratio(by_app)
    return {
        "continue": total["all"] <= LIMIT,
        "ratio": total,
        "without": {app: ratio([o for o in by_app if o != app])["all"] for app in by_app},
        "by_application": by_app,
    }


def report(cases: list[compare_v3.Case], results: list[dict[str, float]], verdict: dict) -> str:
    names = list(verdict["ratio"])

    def line(label: str, row: dict[str, float]) -> str:
        return (
            f"  {label[:43]:<44}{100 * row['v2']:>10.1f}%"
            + "".join(f"{row[name] / row['v2']:>13.3f}" for name in names)
        )

    without = verdict["without"]
    return "\n".join([
        "Expected error with job features, divided by that with the simple estimate alone",
        f"({RUN} jobs run, whole list; below 1 the features help; a check on known data)",
        "The flexible fit leaves out the cost of learning, so its figure is too good.",
        "",
        f"CONTINUE: {'yes' if verdict['continue'] else 'NO'} "
        f"({verdict['ratio']['all']:.3f}; at most {LIMIT} is needed)",
        "Ratio without one application: "
        + ", ".join(f"{app} {value:.3f}" for app, value in without.items()),
        "",
        f"  {'':<44}{'v2 error':>11}" + "".join(f"{name:>13}" for name in names),
        f"  {'ALL APPLICATIONS':<44}{'':>11}"
        + "".join(f"{verdict['ratio'][name]:>13.3f}" for name in names),
        *[line(app, row) for app, row in verdict["by_application"].items()],
        "",
        *[line(case.name, row) for case, row in zip(cases, results)],
    ])  # fmt: skip


def main() -> int:
    data = validation.PROJECT / "data"
    cases = compare_v3.load_cases(data)
    known = known_features(data, cases)
    results = [check(case, known[case.name]) for case in cases]
    verdict = judge(cases, results)
    text = report(cases, results, verdict)
    now = datetime.now()
    target = data / "results" / f"feature-check-{now:%Y%m%d-%H%M%S}.json"
    saved = {
        "date": now.isoformat(timespec="seconds"),
        "verdict": verdict,
        "comparisons": [{"name": c.name, "app": c.app, "jobs": c.count, "errors": r}
                        for c, r in zip(cases, results)],
    }  # fmt: skip
    with open(target, "x", encoding="utf-8") as file:
        json.dump(saved, file, indent=1)
    target.with_suffix(".txt").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
