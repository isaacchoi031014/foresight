"""Compares version 3 of the predictor with version 2 on records that were already graded.

A check during development, as fixed in docs/predictor/v3/method.md, not a test: the
results of version 2 on these records led to version 3. No paid requests.

    uv run python -m validation.compare_v3 --run
"""

import argparse
import json
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

import validation.__main__ as validation
from foresight import evaluate, predictor_v2, predictor_v3
from foresight.importers import mini_swe
from foresight.predictor import JobEstimate
from foresight.predictor_v2 import StepRun, sample_at, sampling_order
from validation import comparisons, holdout, long_list, real_apps

SEED = 0
REPETITIONS = 1000
COUNT = 39  # Comparisons.
SMALL = 30  # The size that all sources share.
WORSE_WHOLE = 0.01  # Condition 2: the whole list, in points...
WORSE_UNSEEN = 0.15  # ...and the jobs not run, relative to version 2.
NO_DIFFERENCE = 0.005
MOTIVE = "pr-agent"  # Condition 3.
METHODS = ("v2", "v3", "first draft", "ppi", "simple")

STRESS_JOBS, STRESS_RUN, STRESS_LISTS = 1000, 100, 200
STRESS_FACTORS = (1, 10, 30)
STRESS_STREAM = 11  # Its own random numbers; holdout.ORDER is 10.


@dataclass(frozen=True)
class Case:
    """One comparison. Rows are jobs, columns are recorded runs."""

    name: str
    source: str
    app: str
    estimates: tuple[tuple[JobEstimate, ...], ...]
    changed: np.ndarray
    sizes: tuple[int, ...]
    limit: int  # Of version 2, for the largest size.

    @property
    def count(self) -> int:
        return len(self.estimates)

    @property
    def runs(self) -> int:
        return self.changed.shape[1]


# --- One repetition ---


def ppi(jobs: list[JobEstimate], sample: dict) -> float:
    """PPI++ for the jobs not run, with one weight for all jobs.

    The published weight has a further factor 1 / (1 + n / m), because its target
    is the average of an unlimited population. For the m jobs not run, the error
    is smallest without it.
    """
    s = np.array([job.simple_estimate for job in jobs if job.key in sample], dtype=float)
    y = np.array([sample[job.key] for job in jobs if job.key in sample], dtype=float)
    unseen = np.array([job.simple_estimate for job in jobs if job.key not in sample], dtype=float)
    spread = s.var(ddof=1)
    weight = np.cov(y, s)[0, 1] / spread if spread else 0.0
    return float(len(unseen) * (y.mean() + weight * (unseen.mean() - s.mean())))


def figures(jobs: list[JobEstimate], costs: dict, sample: dict) -> dict:
    """Every method's figures with the same measured jobs."""
    total, run_total = sum(costs.values()), sum(sample.values())
    unseen = total - run_total
    second, third = predictor_v2.estimate(jobs, sample), predictor_v3.estimate(jobs, sample)
    simple = float(sum(job.simple_estimate for job in jobs if job.key not in sample))
    draft, line = second.remaining, True
    if second.low is not None:
        fitted = predictor_v3.fit(jobs, sample)
        line, difference = fitted["line"], second.remaining - simple
        kept = max(0.0, 1 - fitted["correction"] / difference**2) if difference else 0.0
        draft = simple + kept * difference
    predicted = {
        "v2": second.remaining, "v3": third.remaining, "first draft": draft,
        "ppi": ppi(jobs, sample), "simple": simple,
    }  # fmt: skip
    found = {"jobs": len(sample), "weight": third.weight, "extended": third.extended,
             "single ratio": not line, "no range": second.low is None}  # fmt: skip
    for method, remaining in predicted.items():
        found[f"{method}: error"] = abs(remaining - unseen) / total
        found[f"{method}: signed"] = (remaining - unseen) / total
        found[f"{method}: unseen error"] = abs(remaining - unseen) / unseen if unseen else 0.0
    for name, one in (("v2", second), ("v3", third)):
        found[f"{name}: inside"] = (
            one.low is not None
            and one.low * (1 - evaluate.ROUNDING) <= unseen <= one.high * (1 + evaluate.ROUNDING)
        )
    return found


def play(task: tuple) -> dict:
    """Average the figures of one comparison over all repetitions, for every size."""
    case, repetitions = task
    originals = evaluate.run_picks(SEED, case, evaluate.ORIGINAL_RUNS, repetitions)
    changes = evaluate.run_picks(SEED, case, evaluate.CHANGED_RUNS, repetitions)
    rows: dict = {}
    for r in range(repetitions):
        jobs = [case.estimates[i][run] for i, run in enumerate(originals[r])]
        changed = case.changed[np.arange(case.count), changes[r]]
        costs = {job.key: int(cost) for job, cost in zip(jobs, changed)}

        # The same stream as in the earlier tests, so the same jobs are sampled.
        def stream():
            return evaluate.stream(SEED, case.app, holdout.ORDER, r)

        order = sampling_order(jobs, stream())
        for size in case.sizes:
            sample = {key: costs[key] for key in sample_at(order, size)}
            rows.setdefault(str(size), []).append(figures(jobs, costs, sample))

        measured: dict = {}

        def run(keys):
            found = {key: costs[key] for key in keys}
            measured.update(found)
            return StepRun(found)

        result = predictor_v3.run_adaptively(jobs, run, stream(), max_jobs=case.limit)
        row = figures(jobs, costs, measured)
        if abs(row["v3: signed"] * sum(costs.values()) + sum(costs.values())
               - result.run.measured_total - result.estimate.remaining) > 1:
            raise RuntimeError("The adaptive run and the figures do not agree.")
        row |= {"v2: reached": result.run.reached, "v3: reached": result.reached}
        rows.setdefault("largest", []).append(row)
    return {
        size: {name: float(np.mean([row[name] for row in found])) for name in found[0]}
        for size, found in rows.items()
    }


# --- Rare, expensive jobs ---


def stress(task: tuple) -> dict:
    """Average signed error with 1% of the jobs of a long list made more expensive.

    unchanged: every job costs its simple estimate, except the expensive ones.
    """
    case, factor, unchanged, lists = task
    out = {method: [] for method in METHODS}
    for r in range(lists):
        rng = evaluate.stream(SEED, case.name, STRESS_STREAM, r)
        rows = rng.integers(case.count, size=STRESS_JOBS)
        columns = rng.integers(case.runs, size=(2, STRESS_JOBS))
        jobs, costs = [], {}
        rare = set(rng.choice(STRESS_JOBS, size=STRESS_JOBS // 100, replace=False).tolist())
        for i, row in enumerate(rows):
            old = case.estimates[row][columns[0, i]]
            job = JobEstimate(case.app, f"{i:04}", old.original_cost, old.simple_estimate, False)
            jobs.append(job)
            cost = old.simple_estimate if unchanged else int(case.changed[row, columns[1, i]])
            costs[job.key] = cost * factor if i in rare else cost
        sample = {k: costs[k] for k in sample_at(sampling_order(jobs, rng), STRESS_RUN)}
        found = figures(jobs, costs, sample)
        for method in METHODS:
            out[method].append(found[f"{method}: signed"])
    return {method: float(np.mean(values)) for method, values in out.items()}


# --- What theory predicts ---


def theory(jobs: int, ran: int, true_error: float, repetitions: int = 20_000) -> dict:
    """The error of version 3 divided by that of version 2, for one artificial list.

    Every job costs its simple estimate plus an error. The errors of the list have
    a normal shape, a standard deviation of 1 and an average of true_error /
    sqrt(ran). true_error is therefore the average error of the simple estimate for
    the jobs not run, in units of sqrt(Vc). The same list is sampled again and
    again, without size groups.
    """
    rng = np.random.default_rng(SEED)
    errors = rng.normal(size=jobs)
    errors = (errors - errors.mean()) / errors.std(ddof=1) + true_error / np.sqrt(ran)
    left, squares = jobs - ran, {"v2": 0.0, "v3": 0.0, "first draft": 0.0}
    for _ in range(repetitions):
        mixed = rng.permutation(errors)
        measured, actual = mixed[:ran], mixed[ran:].sum()
        difference = left * measured.mean()
        variance = left**2 / ran * measured.var(ddof=1)
        kept = {
            "v2": 1.0, "v3": predictor_v3.shrink(difference, variance),
            "first draft": max(0.0, 1 - variance / difference**2),
        }  # fmt: skip
        for name, weight in kept.items():
            squares[name] += (weight * difference - actual) ** 2
    return {name: float(np.sqrt(squares[name] / squares["v2"])) for name in ("v3", "first draft")}


def theory_text() -> str:
    sizes = ((60, 30), (500, 100), (500, 30))
    lines = ["Error divided by that of version 2: version 3 (first draft)",
             f"{'True error':<12}" + "".join(f"{f'{n} of {N} jobs':>20}" for N, n in sizes)]  # fmt: skip
    for true_error in (0, 0.5, 1, 1.25, 1.5, 2, 2.5, 3, 4, 6):
        found = [theory(jobs, ran, true_error) for jobs, ran in sizes]
        lines.append(f"{true_error:<12}" + "".join(
            f"{f['v3']:>12.2f} ({f['first draft']:.2f})" for f in found))  # fmt: skip
    return "\n".join(lines)


# --- The decision rule ---


def judge(cases: list[Case], results: list[dict]) -> dict:
    """Apply the rule of docs/predictor/v3/method.md."""
    sizes = (str(SMALL), "largest")

    def mean(size, name, chosen=None):
        return float(np.mean([r[size][name] for c, r in zip(cases, results)
                              if chosen is None or c.app == chosen]))  # fmt: skip

    averages = {
        size: {m: mean(size, f"{m}: error") for m in METHODS} for size in sizes
    }
    worse = []
    for case, result in zip(cases, results):
        for size in sizes:
            one = result[size]
            whole = one["v3: error"] - one["v2: error"]
            relative = one["v3: unseen error"] / one["v2: unseen error"] - 1
            if whole > WORSE_WHOLE or relative > WORSE_UNSEEN:
                worse.append({"case": case.name, "size": size, "whole": whole, "unseen": relative})
    motive = {m: mean("largest", f"{m}: error", MOTIVE) for m in METHODS}
    conditions = {
        "not worse on average": all(averages[s]["v3"] <= averages[s]["v2"] for s in sizes),
        "never much worse": not worse,
        "better for PR-Agent": motive["v3"] < motive["v2"],
    }
    apps = sorted({case.app for case in cases})
    return {
        "forward": all(conditions.values()),
        "conditions": conditions,
        "averages": averages,
        "by_application": {
            size: {m: float(np.mean([mean(size, f"{m}: error", app) for app in apps]))
                   for m in METHODS}
            for size in sizes
        },  # fmt: skip
        "clear": {s: abs(averages[s]["v3"] - averages[s]["v2"]) >= NO_DIFFERENCE for s in sizes},
        "too_much_worse": worse,
        "pr_agent": motive,
        "applications": len(apps),
    }


# --- Loading ---


def _from_jobs(name: str, source: str, jobs: evaluate.Jobs, limit: int) -> Case:
    return Case(name, source, jobs.app, jobs.estimates, jobs.changed, (SMALL,), limit)


def load_cases(data: Path) -> list[Case]:
    """Read all 39 comparisons. Raises Ungradable if one is missing."""
    external = data / "external"
    cases, problems = [], {}
    for source, listed, limit in (
        ("open", comparisons.COMPARISONS, SMALL),
        ("holdout", holdout.HOLDOUT, holdout.MAX_JOBS),
    ):
        ready, wrong, _ = holdout._prepare(external, list(listed), allow_locked=source == "holdout")
        problems |= wrong
        cases += [_from_jobs(name, source, jobs, limit) for name, jobs in ready.items()]
    folder = external / "mini-swe-tokens"
    versions = (long_list.ORIGINAL, *long_list.CHANGED)
    tables = {version: mini_swe.load_table(folder, version) for version in versions}
    for version in long_list.CHANGED:
        jobs = long_list.prepare(tables, version, long_list.MIN_SHARED)
        cases.append(_from_jobs(version, "long list", jobs, long_list.MAX_JOBS))
    paths, rules = real_apps.Paths.real(validation.PROJECT), real_apps.Rules()
    plan = real_apps.read_plans(paths)
    for app in real_apps.APPS.values():
        records = real_apps.load(app, paths, plan, rules)
        if isinstance(records, str):
            problems[app.name] = records
            continue
        for name in app.changes:
            one = real_apps.compare(
                name, records.config, records.runs[real_apps.ORIGINAL], records.runs[name],
                records.rehearsals, rules.job_limit,
            )  # fmt: skip
            if one.left_out:
                problems[f"{app.name}: {name}"] = f"jobs left out: {one.left_out}"
            changed = np.array([[one.costs[job.key]] for job in one.estimates], dtype=np.int64)
            cases.append(
                Case(f"{app.name}: {name}", "three applications", app.name,
                     tuple((job,) for job in one.estimates), changed, (20, SMALL), one.limit)
            )  # fmt: skip
    if problems or len(cases) != COUNT:
        raise evaluate.Ungradable(f"{len(cases)} of {COUNT} comparisons can be read. {problems}")
    return cases


def earlier_errors(results: Path) -> dict[str, float]:
    """The whole-list error of version 2 that the earlier tests saved, for each comparison."""
    found = {}
    for pattern, method in (
        ("open-holdout-code-*.json", "fixed 30"), ("holdout-*.json", "v2"), ("long-list-*.json", "v2"),
    ):  # fmt: skip
        files = sorted(results.glob(pattern))
        if not files:
            raise evaluate.Ungradable(f"there is no earlier result {pattern}")
        saved = json.loads(files[-1].read_text(encoding="utf-8"))
        listed = saved["comparisons"]
        names = listed if isinstance(listed, dict) else [one["name"] for one in listed]
        for name, summary in zip(names, saved["seeds"][str(SEED)]["summaries"], strict=True):
            found[name] = summary[method]["error"]
    saved = json.loads((results / "three-apps-result.json").read_text(encoding="utf-8"))
    for app, one in saved["apps"].items():
        for change, result in one["seeds"][str(SEED)]["results"].items():
            found[f"{app}: {change}"] = result["methods"]["v2"]["error"]
    return found


def check_earlier(cases: list[Case], results: list[dict], earlier: dict[str, float]) -> None:
    """Stop if version 2 does not give the errors that were published."""
    if set(earlier) != {case.name for case in cases}:
        raise evaluate.Ungradable("the comparisons are not those of the earlier tests.")
    wrong = [
        case.name for case, result in zip(cases, results)
        if abs(result["largest"]["v2: error"] - earlier[case.name]) > 1e-9
    ]  # fmt: skip
    if wrong:
        raise evaluate.Ungradable(f"version 2 does not repeat its earlier errors: {wrong}")


# --- Report ---


def report(cases: list[Case], results: list[dict], verdict: dict, stressed: dict) -> str:
    percent = lambda value: f"{100 * value:.1f}%"
    lines = [
        "Version 3 against version 2 on records already graded (a development check)",
        "",
        f"GOES FORWARD TO A TEST ON NEW DATA: {'yes' if verdict['forward'] else 'NO'}",
        *[f"  {name}: {'met' if met else 'NOT MET'}" for name, met in verdict["conditions"].items()],
    ]
    header = f"  {'':<44}{'jobs':>6}" + "".join(f"{m:>13}" for m in METHODS)
    for size in (str(SMALL), "largest"):
        lines += ["", f"Average error for the whole list, {size} jobs", header]
        for label, row in (("all comparisons", verdict["averages"][size]),
                           ("each application equally", verdict["by_application"][size])):
            lines.append(f"  {label:<44}{'':>6}" + "".join(f"{percent(row[m]):>13}" for m in METHODS))
        lines.append(f"  Clear difference: {'yes' if verdict['clear'][size] else 'no'}")
        if size == "largest":
            lines.append("  For the open data and the three applications, this is also 30 jobs.")
        for source in dict.fromkeys(case.source for case in cases):
            lines.append(f"  -- {source}")
            for case, result in zip(cases, results):
                if case.source == source:
                    one = result[size]
                    lines.append(
                        f"  {case.name[:43]:<44}{one['jobs']:>6.0f}"
                        + "".join(f"{percent(one[f'{m}: error']):>13}" for m in METHODS)
                    )
    columns = (
        ("v2 unseen", "v2: unseen error"), ("v3 unseen", "v3: unseen error"),
        ("v2 signed", "v2: signed"), ("v3 signed", "v3: signed"),
        ("v2 in", "v2: inside"), ("v3 in", "v3: inside"), ("extended", "extended"),
        ("1 ratio", "single ratio"), ("no range", "no range"),
        ("v2 ok", "v2: reached"), ("v3 ok", "v3: reached"),
    )  # fmt: skip
    for size in (str(SMALL), "largest"):
        used = [c for c in columns if c[1] in results[0][size]]
        lines += [
            "", f"Error of the jobs not run, signed error of the list, range and special cases, {size} jobs",
            f"  {'':<44}{'list':>6}{'weight':>8}" + "".join(f"{label:>11}" for label, _ in used),
        ]  # fmt: skip
        for case, result in zip(cases, results):
            one = result[size]
            lines.append(
                f"  {case.name[:43]:<44}{case.count:>6}{one['weight']:>8.2f}"
                + "".join(f"{percent(one[name]):>11}" for _, name in used)
            )
    small = [(c, r["20"]) for c, r in zip(cases, results) if "20" in r]
    if small:
        lines += ["", "20 jobs, whole list", header]
        lines += [f"  {c.name[:43]:<44}{20:>6}" + "".join(f"{percent(r[f'{m}: error']):>13}"
                  for m in METHODS) for c, r in small]  # fmt: skip
    lines += ["", f"1% of {STRESS_JOBS} jobs made more expensive, {STRESS_RUN} run: average signed error"]
    for factor, row in stressed.items():
        lines.append(f"  {factor:<50}" + "".join(f"{percent(row[m]):>13}" for m in METHODS))
    lines += ["", "Too much worse than version 2:"]
    lines += [f"  {w['case']} ({w['size']} jobs): {100 * w['whole']:+.1f} points for the list, "
              f"{100 * w['unseen']:+.0f}% for the jobs not run"
              for w in verdict["too_much_worse"]] or ["  none"]  # fmt: skip
    return "\n".join(lines)


def compare(
    cases: Iterable[Case], repetitions: int, lists: int, workers: int, earlier: dict | None = None
) -> tuple:
    cases = list(cases)
    say = validation._progress
    results = evaluate.run_tasks(play, [(c, repetitions) for c in cases], workers, say("Comparing"))
    results = list(results)
    open_cases = [case for case in cases if case.source == "open"]
    kinds = [(factor, unchanged) for unchanged in (True, False) for factor in STRESS_FACTORS]
    tasks = [(case, *kind, lists) for kind in kinds for case in open_cases]
    found = list(evaluate.run_tasks(stress, tasks, workers, say("Rare jobs"))) if tasks else []
    stressed = {}
    for i, (factor, unchanged) in enumerate(kinds if tasks else ()):
        rows = found[i * len(open_cases) : (i + 1) * len(open_cases)]
        name = "nothing else changed" if unchanged else "in the 14 comparisons"
        stressed[f"{factor} times, {name}"] = {m: float(np.mean([row[m] for row in rows])) for m in METHODS}
    if earlier is not None:
        check_earlier(cases, results, earlier)
    verdict = judge(cases, results)
    return results, verdict, stressed, report(cases, results, verdict, stressed)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="validation.compare_v3", description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", action="store_true", help="compare the versions")
    group.add_argument("--theory", action="store_true", help="show what theory predicts")
    parser.add_argument("--workers", type=int, default=4, help="at most 4")
    args = parser.parse_args(argv)
    if args.theory:
        print(theory_text())
        return 0
    data = validation.PROJECT / "data"
    if holdout.code_sha256(predictor_v2.__file__) != {
        "predictor_v2.py": long_list.PREDICTOR_V2_SHA256
    }:
        print("Stopped: predictor_v2.py is not the version tagged predictor-v2.", file=sys.stderr)
        return 1
    workers = max(1, min(args.workers, 4))
    try:
        cases, earlier = load_cases(data), earlier_errors(data / "results")
        results, verdict, stressed, text = compare(
            cases, REPETITIONS, STRESS_LISTS, workers, earlier
        )
    except evaluate.Ungradable as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    saved = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "seed": SEED, "repetitions": REPETITIONS, "verdict": verdict, "stress": stressed,
        "code_sha256": holdout.code_sha256(
            predictor_v2.__file__, predictor_v3.__file__, __file__, evaluate.__file__
        ),
        "comparisons": [
            {"name": c.name, "source": c.source, "app": c.app, "jobs": c.count, "sizes": r}
            for c, r in zip(cases, results)
        ],
    }  # fmt: skip
    name = f"compare-v3-{datetime.now():%Y%m%d-%H%M%S}"
    (data / "results" / f"{name}.json").write_text(json.dumps(saved, indent=1), encoding="utf-8")
    (data / "results" / f"{name}.txt").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
