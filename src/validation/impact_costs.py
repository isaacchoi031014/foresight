"""Experiment 7, part 2: predictions with version 6 on real costs.

The method and criteria are fixed in docs/experiments/07-code-impact/protocol.md.

    uv run python -m validation.impact_costs --rehearse                free
    uv run python -m validation.impact_costs --check --approved 5.60   PAID: the first 5 diffs
    uv run python -m validation.impact_costs --size                    choose the number of diffs, free
    uv run python -m validation.impact_costs --run --approved 5.60     PAID: all diffs of the plan
    uv run python -m validation.impact_costs --grade                   free
"""

import argparse
import json
import os
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

import validation.__main__ as validation
from foresight import app_config, predictor_v2, predictor_v6, rehearsal
from foresight.gateway import Gateway
from foresight.ledger import DEFAULT_PATH, Ledger, format_dollars
from foresight.predictor import JobEstimate
from foresight.prices import PRICES, from_dollars
from foresight.recorder import Recorder
from foresight.runner import Runner, SavedRun, database_lock
from foresight.versions import DEFAULT_ROOT
from validation import impact_benchmark
from validation.campaign import HOLD, PAUSES, STOP_AFTER
from validation.impact_benchmark import APP, COMMANDS, PART_2, normalized
from validation.real_apps import read_runs

EXPERIMENT = "code-impact-costs"
FIRST = 5  # Diffs run before the number of diffs is chosen.
SIZES = (30, 25, 20)
MARGIN = 1.15
LEFT_OVER = "0.10"  # Dollars of the project's limit that are not planned.
WORKERS = 3
# (version, run number, commands)
RUNS = (
    ("original", 1, ("describe", "improve")),
    ("original", 2, ("describe", "improve")),
    ("improve-runs-review", 1, ("improve",)),
    ("fixes", 1, ("review",)),
)
VERSIONS = ("before-fixes", "fixes", "original", "improve-runs-review")

PLACES = (12, 15, 18, 21, 24, 30, 36, 45)
DECIDING = 30
REPETITIONS, OTHER_REPETITIONS = 10_000, 2_000  # The second for other numbers of places.
SEEDS = (0, 1, 2)  # Only seed 0 decides.
RATIO, WORSE_BY, COVERAGE = 0.80, 0.005, 0.85  # Criteria 3 and 4.
METHODS = ("v6", "v2", "rehearsal", "ai", "wrong", "simple")


@dataclass(frozen=True)
class Setup:
    project: Path
    database: Path = DEFAULT_PATH
    apps_root: Path = DEFAULT_ROOT
    client: Callable | None = None  # For tests only.

    @property
    def plan(self) -> Path:
        return self.project / "data" / "impact-benchmark" / "size.json"

    def config(self, name: str = APP):
        return app_config.load(self.project / "apps" / f"{name}.toml")

    def diffs(self) -> list[str]:
        listed = json.loads((self.project / "apps" / "three-apps-plan.json").read_text("utf-8"))
        return [job.removesuffix(".diff") for job in listed["jobs"]["pr-agent"]]


def names(diffs: list[str], commands=COMMANDS) -> list[str]:
    return [f"{command}--{diff}.json" for diff in diffs for command in commands]


# --- Running ---


def rehearse_all(setup: Setup, count: int = max(SIZES)) -> dict:
    return rehearsal.rehearse(
        setup.config(), list(VERSIONS), names(setup.diffs()[:count]), apps_root=setup.apps_root
    )


def pay(setup: Setup, count: int, approved: str, say=print) -> bool:
    """Run every version of the first diffs. Finished runs are not repeated."""
    config, diffs = setup.config(), setup.diffs()[:count]
    with database_lock(setup.database):
        ledger = Ledger(setup.database)
        try:
            recorder = Recorder(
                ledger, experiment=EXPERIMENT, allow_paid_calls=True, approved_dollars=approved,
                client=setup.client(config) if setup.client else None,
            )  # fmt: skip
            with Gateway(recorder, pauses=PAUSES, stop_after=STOP_AFTER, hold=HOLD) as gateway:
                runner = Runner(config, gateway, setup.database, apps_root=setup.apps_root)
                for start in range(0, count, FIRST):  # In blocks, so that every version advances.
                    for version, number, commands in RUNS:
                        jobs = names(diffs[start : start + FIRST], commands)
                        batch = runner.run_jobs(version, jobs, run_number=number, workers=WORKERS)
                        if gateway.halted or batch.stopped:
                            say(f"Stopped: {gateway.halted or batch.stopped}")
                            return False
                    used = format_dollars(ledger.amount_used(EXPERIMENT))
                    say(f"{min(start + FIRST, count)} of {count} diffs, {used}")
        finally:
            ledger.close()
    return True


def choose_size(setup: Setup, approved: str) -> dict:
    """Choose the largest number of diffs that fits, from the cost of the first ones.

    The cost of a diff is taken as proportional to that of its review in experiment 5.
    """
    if setup.plan.exists():
        raise SystemExit(f"The number of diffs is fixed already: {setup.plan}")
    diffs, config = setup.diffs(), setup.config()
    for version, number, commands in RUNS:
        runs = read_runs(setup.database, config, version, names(diffs[:FIRST], commands), number)
        missing = [job for job, run in runs.items() if not (run and run.counts)]
        if missing:
            raise SystemExit(f"The check is not complete: {version}, run {number}: {missing}")
    reviews = earlier_reviews(setup, "prompt-change", diffs[: max(SIZES)])
    weight = lambda n: sum(reviews[diff].used_cost for diff in diffs[:n])
    ledger = Ledger(setup.database)
    try:
        spent = ledger.amount_used(EXPERIMENT)
        left = from_dollars("75") - ledger.amount_used() - from_dollars(LEFT_OVER)
    finally:
        ledger.close()
    limit = min(from_dollars(approved), spent + left)
    expected = {n: round(spent * weight(n) / weight(FIRST) * MARGIN) for n in SIZES}
    fits = [n for n in SIZES if expected[n] <= limit]
    if not fits:
        raise SystemExit(f"Not even {min(SIZES)} diffs fit: {expected}")
    plan = {"diffs": fits[0], "spent_on_first": spent, "expected": expected, "limit": limit}
    setup.plan.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    return plan


def earlier_reviews(setup: Setup, version: str, diffs: list[str]) -> dict[str, SavedRun]:
    """Read experiment 5's reviews of these diffs."""
    runs = read_runs(setup.database, setup.config("pr-agent"), version, [f"{d}.diff" for d in diffs])
    if not all(run and run.counts for run in runs.values()):
        raise SystemExit(f"Experiment 5 has no complete review of every diff for {version}.")
    return {job.removesuffix(".diff"): run for job, run in runs.items()}


# --- Reading ---


@dataclass(frozen=True)
class Job:
    """One job of a comparison. Each version has one or two interchangeable runs."""

    job_id: str
    command: str
    before: tuple[int, ...]
    after: tuple[int, ...]  # Empty if the requests are identical: then before holds two runs.
    simple: tuple[int, ...]  # The simple estimate that belongs to each run in before.


@dataclass(frozen=True)
class Comparison:
    name: str
    jobs: tuple[Job, ...]
    labels: dict  # Method -> the affected commands.


def sent(run: SavedRun) -> tuple[str, ...]:
    """Return a run's requests. Their order does not count, because some are sent in parallel."""
    return tuple(
        sorted(normalized(json.dumps(r, sort_keys=True, ensure_ascii=False)) for r in run.requests)
    )


def load(setup: Setup, answers: dict) -> tuple[list[Comparison], dict]:
    """Read every run and put the comparisons together. Also returns what is reported about them."""
    config = setup.config()
    count = json.loads(setup.plan.read_text(encoding="utf-8"))["diffs"]
    diffs = setup.diffs()[:count]
    paid = {
        (version, number, command): read_runs(
            setup.database, config, version, names(diffs, (command,)), number
        )
        for version, number, commands in RUNS
        for command in commands
    }
    old_reviews = earlier_reviews(setup, "original", diffs)
    new_reviews = earlier_reviews(setup, "prompt-change", diffs)
    free = {
        v: read_runs(rehearsal.default_database(), config, v, names(diffs)) for v in VERSIONS
    }

    kept, left_out = [], {}
    for diff in diffs:
        bad = [
            f"{version} {command} {number}: {(run.run.problem if run else None) or 'not complete'}"
            for (version, number, command), runs in paid.items()
            if not ((run := runs[f"{command}--{diff}.json"]) and run.counts)
        ]
        if bad:
            left_out[diff] = bad
        else:
            kept.append(diff)

    def runs_of(command: str, diff: str) -> dict[str, list[SavedRun]]:
        job = f"{command}--{diff}.json"
        if command == "review":
            # Every version from "fixes" on sends the same review.
            new = [new_reviews[diff], paid["fixes", 1, command][job]]
            return {"before-fixes": [old_reviews[diff]], "fixes": new, "original": new,
                    "improve-runs-review": new}  # fmt: skip
        both = [paid["original", n, command][job] for n in (1, 2)]
        last = [paid["improve-runs-review", 1, command][job]] if command == "improve" else both
        return dict.fromkeys(("before-fixes", "fixes", "original"), both) | {
            "improve-runs-review": last
        }

    different = []  # Paid runs without any of the rehearsed requests.
    comparisons = []
    for name, old, new, version in (
        ("I", "original", "improve-runs-review", "improve-runs-review"),
        ("R", "before-fixes", "fixes", "fixes"),
        ("N", "original", "original", None),
    ):
        jobs, changed = [], set()
        for diff in kept:
            for command in COMMANDS:
                job = f"{command}--{diff}.json"
                runs, (a, b) = runs_of(command, diff), (free[old][job], free[new][job])
                for side, rehearsed in ((old, a), (new, b)):
                    different += [
                        (side, job) for run in runs[side] if not set(sent(run)) & set(sent(rehearsed))
                    ]
                before = runs[old]
                same = sent(a) == sent(b)
                if same and (runs[new] is not before or len(before) != 2):
                    raise SystemExit(f"{name}: {job} has no two runs to exchange.")
                if not same:
                    changed.add(command)
                jobs.append(Job(
                    job, command, tuple(run.used_cost for run in before),
                    () if same else tuple(run.used_cost for run in runs[new]),
                    tuple(
                        run.used_cost if same
                        else rehearsal._rehearsed(run.trace.calls, a, b, PRICES) or run.used_cost
                        for run in before
                    ),
                ))  # fmt: skip
        ai = set()
        if version:
            commit = next(c for c in answers if c.startswith(PART_2[version]))
            ai = set(answers[commit]["ai"])
        others = [c for c in COMMANDS if c not in changed]
        labels = {"v6": ai | changed, "rehearsal": changed, "ai": ai, "wrong": {others[0]}}
        comparisons.append(Comparison(name, tuple(jobs), labels))
    failed = {
        " ".join(map(str, key)): sum(r.run.problem is not None for r in runs.values() if r)
        for key, runs in paid.items()
    }
    return comparisons, {"diffs": len(kept), "left_out": left_out, "with_a_problem": failed,
                         "other_requests": different}  # fmt: skip


# --- Playing ---


def draw(comparison: Comparison, rng, *, exchange: bool = True) -> tuple[list[JobEstimate], dict]:
    """Choose which run of each job is the recorded one, and which the new one."""
    jobs, costs = [], {}
    for job, a, b in zip(comparison.jobs, *rng.integers(2, size=(2, len(comparison.jobs)))):
        if not exchange:
            a, b = 0, len(job.after) - 1
        a = a % len(job.before)
        jobs.append(JobEstimate(APP, job.job_id, job.before[a], job.simple[a], unchanged=False))
        costs[jobs[-1].key] = job.after[b % len(job.after)] if job.after else job.before[1 - a]
    return jobs, costs


def one(jobs, costs: dict, affected: dict, places: int, seed: list[int]) -> dict:
    """Return the error, whether the range was right, the money and the jobs of each method."""
    total = sum(costs.values())
    out = {}
    order = predictor_v2.sampling_order(jobs, np.random.default_rng(seed))
    sample = {key: costs[key] for key in predictor_v2.sample_at(order, places)}
    simple = sum(job.simple_estimate for job in jobs if job.key not in sample)
    found = {
        "v2": (sample, predictor_v2.estimate(jobs, sample), ""),
        "simple": (sample, predictor_v2.Estimate(simple, None, None), ""),
    }
    for method, keys in affected.items():
        result = predictor_v6.run(
            jobs, keys, places, lambda chosen: {key: costs[key] for key in chosen},
            np.random.default_rng(seed),
        )  # fmt: skip
        found[method] = (result.measured, result.estimate, result.way)
    for method, (measured, estimate, way) in found.items():
        unseen = total - sum(measured.values())
        inside = estimate.low is not None and estimate.low <= unseen <= estimate.high
        out[method] = (
            abs(estimate.remaining - unseen) / total, inside, sum(measured.values()),
            len(measured), way == predictor_v6.NOT_TRUSTED,
            (estimate.remaining - unseen) / total,
        )  # fmt: skip
    return out


def play(task: tuple) -> dict:
    """Average many repetitions of one comparison."""
    comparison, places, seed, repetitions, exchange = task
    rows: dict = {}
    for r in range(repetitions):
        key = [seed, "IRN".index(comparison.name), places, r]
        jobs, costs = draw(comparison, np.random.default_rng([*key, 1]), exchange=exchange)
        commands = {j.key: job.command for j, job in zip(jobs, comparison.jobs)}
        affected = {
            method: {key for key, command in commands.items() if command in chosen}
            for method, chosen in comparison.labels.items()
        }
        for method, values in one(jobs, costs, affected, places, [*key, 2]).items():
            rows.setdefault(method, []).append(values)
    fields = ("error", "coverage", "spent", "jobs", "not_trusted", "bias")
    return {m: dict(zip(fields, np.mean(v, axis=0).tolist())) for m, v in rows.items()}


def judge(at: dict) -> dict:
    """Apply criteria 3 and 4 to the results with the deciding number of places."""
    error = lambda name, method: at[name][method]["error"]
    ratio = {name: error(name, "v6") / error(name, "v2") for name in "IR"}
    both = sum(error(n, "v6") for n in "IR") / sum(error(n, "v2") for n in "IR")
    return {
        "ratio": ratio | {"both": both},
        "more_accurate": ratio["I"] <= RATIO and both <= RATIO,
        "not_harmful": all(
            error(n, "v6") <= error(n, "v2") + WORSE_BY and at[n]["v6"]["coverage"] >= COVERAGE
            for n in "IR"
        ),
    }


def grade(setup: Setup, workers: int, repetitions: int = REPETITIONS,
          others: int = OTHER_REPETITIONS) -> tuple[dict, str]:  # fmt: skip
    answers = json.loads(
        impact_benchmark.Paths(setup.project).answers.read_text(encoding="utf-8")
    )
    comparisons, facts = load(setup, answers)
    tasks = {
        (seed, places, c.name): (c, places, seed, repetitions if places == DECIDING else others, True)
        for c in comparisons
        for places in PLACES
        for seed in (SEEDS if places == DECIDING else SEEDS[:1])
    }
    tasks |= {
        ("fixed order", DECIDING, c.name): (c, DECIDING, 0, others, False) for c in comparisons
    }
    with ProcessPoolExecutor(workers) as pool:
        found = dict(zip(tasks, pool.map(play, tasks.values())))
    at = lambda seed, places: {n: found[seed, places, n] for n in "IRN"}
    verdicts = {seed: judge(at(seed, DECIDING)) for seed in SEEDS}
    totals = {
        c.name: {
            command: {
                "before": [sum(j.before[k] for j in jobs) for k in range(len(jobs[0].before))],
                "after": [sum(j.after[k] for j in jobs) for k in range(len(jobs[0].after))],
            }
            for command in COMMANDS
            if (jobs := [j for j in c.jobs if j.command == command])
        }
        for c in comparisons
    }
    results = {
        "facts": facts, "verdicts": verdicts, "totals": totals,
        "labels": {c.name: {m: sorted(x) for m, x in c.labels.items()} for c in comparisons},
        "found": {" ".join(map(str, key)): value for key, value in found.items()},
    }  # fmt: skip
    return results, report(results, at)


def report(results: dict, at: Callable) -> str:
    facts, verdict = results["facts"], results["verdicts"][0]
    lines = [f"Diffs: {facts['diffs']}, left out: {facts['left_out'] or 'none'}",
             f"Runs with a problem: {facts['with_a_problem']}",
             f"Paid runs that sent none of the rehearsed requests: "
             f"{len(facts['other_requests'])} {facts['other_requests'][:4]}",
             f"Affected commands: {results['labels']}", ""]  # fmt: skip
    for name, commands in results["totals"].items():
        for command, t in commands.items():
            lines.append(f"{name} {command}: before {[format_dollars(x) for x in t['before']]}, "
                         f"after {[format_dollars(x) for x in t['after']] or 'the same requests'}")  # fmt: skip
    lines += ["", f"With {DECIDING} places (seed 0):",
              "    method      error   bias    range right  jobs  spent     checks failed"]  # fmt: skip
    for name, methods in at(0, DECIDING).items():
        for method in METHODS:
            f = methods[method]
            lines.append(f"{name}   {method:10} {f['error']:6.2%} {f['bias']:+7.2%}  {f['coverage']:7.1%}"
                         f"     {f['jobs']:5.1f}  {format_dollars(round(f['spent']))}  {f['not_trusted']:.1%}")  # fmt: skip
    lines += ["", "Error by number of places (v6 / v2 / rehearsal only):"]
    for name in "IRN":
        lines.append(f"{name}: " + "  ".join(
            f"{p}: {f['v6']['error']:.2%}/{f['v2']['error']:.2%}/{f['rehearsal']['error']:.2%}"
            for p in PLACES if (f := at(0, p)[name])
        ))  # fmt: skip
        needed = [p for p in PLACES
                  if at(0, p)[name]["v6"]["error"] <= at(0, DECIDING)[name]["v2"]["error"]]  # fmt: skip
        lines.append(f"   as accurate as version 2 with {DECIDING}: from {min(needed, default='none')} places")
    lines += ["", "Without exchanging runs: " + "; ".join(
        f"{n} v6 {f['v6']['error']:.2%} (range right {f['v6']['coverage']:.0%}), "
        f"v2 {f['v2']['error']:.2%} ({f['v2']['coverage']:.0%}), simple {f['simple']['error']:.2%}"
        for n, f in at("fixed order", DECIDING).items())]  # fmt: skip
    for seed, v in results["verdicts"].items():
        lines.append(f"Seed {seed}: ratio " + ", ".join(f"{k} {x:.3f}" for k, x in v["ratio"].items()))
    lines += [f"Criterion 3, more accurate: {'met' if verdict['more_accurate'] else 'NOT met'}",
              f"Criterion 4, not harmful: {'met' if verdict['not_harmful'] else 'NOT met'}"]  # fmt: skip
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, setup: Setup | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m validation.impact_costs")
    for name in ("rehearse", "size", "grade"):
        parser.add_argument(f"--{name}", action="store_true")
    for name in ("check", "run"):
        parser.add_argument(f"--{name}", action="store_true", help="PAID")
    parser.add_argument("--approved", help="dollars approved for this experiment")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    chosen = parser.parse_args(argv)
    setup = setup or Setup(validation.PROJECT)
    if (chosen.check or chosen.run or chosen.size) and not chosen.approved:
        parser.error("this step needs --approved")
    if chosen.rehearse:
        found = rehearse_all(setup)
        print({version: len(runs) for version, runs in found.items()})
    if chosen.check and not pay(setup, FIRST, chosen.approved):
        return 1
    if chosen.size:
        print(json.dumps(choose_size(setup, chosen.approved)))
    if chosen.run:
        count = json.loads(setup.plan.read_text(encoding="utf-8"))["diffs"]
        if not pay(setup, count, chosen.approved):
            return 1
    if chosen.grade:
        results, text = grade(setup, chosen.workers)
        print(text)
        name = f"impact-costs-{datetime.now():%Y%m%d-%H%M%S}"
        folder = setup.project / "data" / "results"
        (folder / f"{name}.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
        (folder / f"{name}.txt").write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
