"""Experiment 6: AI-guided sampling on comparisons A and C.

The method and criteria are fixed in docs/experiments/06-ai-guided-sampling/protocol.md.

    uv run python -m validation.guided_test                       show the request, free
    uv run python -m validation.guided_test --labels --approved 0.10   PAID: ask for the labels
    uv run python -m validation.guided_test --grade               grade A and C, free
"""

import argparse
import difflib
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

import validation.__main__ as validation
from foresight import evaluate, predictor_v2
from foresight.change_analysis import Analysis, JobNote, analyse, build_request, excerpt
from foresight.importers.tau2 import read_tau2
from foresight.ledger import DEFAULT_PATH, Ledger, format_dollars
from foresight.predictor import JobEstimate, size_groups
from foresight.predictor_v5 import CANDIDATES, cells, choose, estimate
from foresight.recorder import Recorder
from foresight.runner import database_lock
from validation import holdout
from validation.comparisons import GPT_4_1, O4_MINI, Listed

CANDIDATE = "balanced"  # Chosen by validation.guided_simulation.
SIMULATION = "guided-simulation-20261226-020302.json"  # The result that chose it.
EXPERIMENT = "guided-sampling-labels"
REPETITIONS = 10_000
SEEDS = (0, 1, 2)  # Only seed 0 decides.
LABELINGS = 1000
PLACES = 30
JOBS = 114
STREAM, SHUFFLES = 12, 13  # Random numbers of their own; holdout.ORDER is 10.
WORSE_BY = 0.005  # Criterion 2.
COVERAGE, COVERAGE_MARGIN = 0.85, 0.02
RATIO, CHANCE = 0.90, 0.05  # Criteria 1 and 3.
METHODS = ("v2", "guided", "largest")


def _pair(name: str, model: str) -> Listed:
    file = lambda app: holdout._tau2_file(model, app, "default")
    return Listed(name, "telecom", "policy", "tau2", file("telecom"), file("telecom-workflow"),
                  (), 4, JOBS)  # fmt: skip


PAIRS = {"A": _pair("A: workflow, o4-mini", O4_MINI), "C": _pair("C: workflow, GPT-4.1", GPT_4_1)}


@dataclass(frozen=True)
class Case:
    """The first recorded run of the original, and every run of the changed version."""

    name: str
    jobs: tuple[JobEstimate, ...]
    changed: np.ndarray  # Rows are jobs, columns runs.
    places: int


# --- Reading ---


def load_case(name: str, external: Path) -> Case:
    pair = PAIRS[name]
    domains = {pair.changed: "telecom-workflow"}
    comparisons, _ = holdout.load(external, [pair], allow_locked=True, domains=domains)
    jobs = evaluate.prepare(comparisons[0], holdout.LIST_PRICES, allow_locked=True)
    if jobs.count != JOBS or jobs.runs != 4:
        raise evaluate.Ungradable(f"{name} has {jobs.count} jobs with {jobs.runs} runs.")
    return Case(name, tuple(row[0] for row in jobs.estimates), jobs.changed, PLACES)


def change_text(external: Path) -> str:
    """Return the difference between the two policies. No result is read from the changed file."""
    texts = []
    for file in (PAIRS["A"].original, PAIRS["A"].changed):
        data = json.loads((external / "tau2" / file).read_text(encoding="utf-8"))
        texts.append(data["info"]["environment_info"]["policy"].splitlines())
    lines = difflib.unified_diff(*texts, "policy before", "policy after", lineterm="", n=0)
    return "\n".join(line for line in lines if line.strip("+- "))


def job_notes(external: Path) -> list[JobNote]:
    """Describe the jobs of A from the first recorded run of the original."""
    path = external / "tau2" / PAIRS["A"].original
    traces = {t.job_id: t for t in read_tau2(path, version="original", allow_locked=True) if not t.run}
    first = {}
    for run in json.loads(path.read_text(encoding="utf-8"))["simulations"]:
        if run["trial"] == 0:
            first[run["task_id"]] = next(
                m["content"] for m in run["messages"] if m["role"] == "user"
            )
    if set(first) != set(traces) or len(first) != JOBS:
        raise evaluate.Ungradable("The first run does not cover every job.")
    return [
        JobNote(job, len(t.calls), sum(c.input_tokens for c in t.calls),
                sum(c.output_tokens for c in t.calls), excerpt(first[job]))
        for job, t in sorted(traces.items())
    ]  # fmt: skip


# --- Labels ---


def ask(external: Path, target: Path, approved: str, client=None, database=DEFAULT_PATH) -> Analysis:
    """Ask for the labels of A and save them. They are never replaced."""
    if target.exists():
        raise SystemExit(f"The labels exist already: {target}")
    change, notes = change_text(external), job_notes(external)
    with database_lock(database):
        ledger = Ledger(database)
        try:
            recorder = Recorder(
                ledger, experiment=EXPERIMENT, allow_paid_calls=True, approved_dollars=approved,
                client=client,
            )  # fmt: skip
            found = analyse(recorder, "telecom", "telecom-workflow", change, notes)
        finally:
            ledger.close()
    saved = asdict(found) | {"likely": sorted(found.likely) if found.likely else None}
    target.write_text(json.dumps(saved, indent=1), encoding="utf-8")
    return found


# --- Grading ---


def labels_of(case: Case, likely_ids) -> frozenset:
    keys = frozenset(job.key for job in case.jobs if job.job_id in set(likely_ids))
    if len(keys) != len(set(likely_ids)):
        raise evaluate.Ungradable("A label belongs to no job of the list.")
    return keys


def largest_jobs(case: Case, likely: frozenset) -> frozenset:
    """Give the same number of labels per size group to the largest simple estimates."""
    found = set()
    for group in size_groups(case.jobs).values():
        count = sum(job.key in likely for job in group)
        ordered = sorted(group, key=lambda job: (-job.simple_estimate, job.job_id))
        found |= {job.key for job in ordered[:count]}
    return frozenset(found)


def play(task: tuple) -> dict:
    """Sample one case again and again. Return the figures of every method."""
    case, likely, seed, start, stop = task
    candidate = CANDIDATES[CANDIDATE]
    chosen = {"guided": likely, "largest": largest_jobs(case, likely)}
    parts = {name: cells(case.jobs, keys, case.places, candidate) for name, keys in chosen.items()}
    rows = {method: [] for method in METHODS}
    for r in range(start, stop):
        rng = np.random.default_rng([seed, STREAM, ord(case.name), r])
        runs = rng.integers(case.changed.shape[1], size=len(case.jobs))
        costs = {j.key: int(c) for j, c in zip(case.jobs, case.changed[np.arange(len(runs)), runs])}
        order, total = predictor_v2.sampling_order(case.jobs, rng), sum(costs.values())
        for method in METHODS:
            if method == "v2":
                sample = {k: costs[k] for k in predictor_v2.sample_at(order, case.places)}
                found = predictor_v2.estimate(case.jobs, sample)
            else:
                sample = {k: costs[k] for k in choose(parts[method], order)}
                found = estimate(parts[method], sample, chosen[method], term=candidate.term)
            unseen = total - sum(sample.values())
            inside = found.low is not None and (
                found.low * (1 - evaluate.ROUNDING) <= unseen <= found.high * (1 + evaluate.ROUNDING)
            )
            signed = (found.remaining - unseen) / total
            rows[method].append((abs(signed), signed, inside, abs(signed) <= 0.10))
    return {method: np.sum(values, axis=0) for method, values in rows.items()}


def figures(case: Case, likely: frozenset, seed: int, repetitions: int, workers: int) -> dict:
    step = math.ceil(repetitions / workers)
    tasks = [(case, likely, seed, a, min(a + step, repetitions)) for a in range(0, repetitions, step)]
    found = evaluate.run_tasks(play, tasks, workers)
    names = ("error", "signed", "inside", "within 10%")
    return {m: dict(zip(names, (sum(f[m] for f in found) / repetitions).tolist())) for m in METHODS}


def expected_error(case: Case, likely: frozenset | None) -> float:
    """The expected error from the variance within each cell of the complete list."""
    parts = cells(case.jobs, likely, case.places, CANDIDATES[CANDIDATE])
    row = {job.key: i for i, job in enumerate(case.jobs)}
    s = np.array([job.simple_estimate for job in case.jobs], dtype=float)
    found = []
    for run in case.changed.T.astype(float):
        # The line has the same weights for every labeling: those of the size groups.
        weights = np.empty(len(s))
        for cell in cells(case.jobs, None, case.places, CANDIDATES[CANDIDATE]):
            weights[[row[j.key] for j in cell.jobs]] = len(cell.jobs) / cell.places - 1
        root = np.sqrt(weights)
        line = np.linalg.lstsq(np.column_stack([root, root * s]), root * run, rcond=None)[0]
        residuals = run - line[0] - line[1] * s
        total = 0.0
        for cell in parts:
            size = len(cell.jobs)
            own = residuals[[row[j.key] for j in cell.jobs]]
            if size > cell.places:
                total += size * (size - cell.places) / cell.places * own.var(ddof=1)
        found.append(math.sqrt(total) / run.sum())
    return float(np.mean(found))


def shuffled(case: Case, likely: frozenset, rng: np.random.Generator) -> frozenset:
    """Exchange the labels between the jobs of each size group."""
    found = set()
    for group in size_groups(case.jobs).values():
        count = sum(job.key in likely for job in group)
        found |= {group[i].key for i in rng.choice(len(group), count, replace=False)}
    return frozenset(found)


def chance(case: Case, likely: frozenset, labelings: int = LABELINGS) -> dict:
    rng = np.random.default_rng([0, SHUFFLES])
    actual = expected_error(case, likely)
    random = [expected_error(case, shuffled(case, likely, rng)) for _ in range(labelings)]
    largest = expected_error(case, largest_jobs(case, likely))

    def p_value(value: float) -> float:
        return (1 + sum(r <= value * (1 + 1e-12) for r in random)) / (1 + labelings)

    return {"expected": actual, "v2": expected_error(case, None), "random": float(np.mean(random)),
            "largest": largest, "p": p_value(actual), "p largest": p_value(largest)}  # fmt: skip


def harmless(found: dict) -> bool:
    """Criterion 2."""
    v2, guided = found["v2"], found["guided"]
    covered = guided["inside"] >= min(COVERAGE, v2["inside"] - COVERAGE_MARGIN)
    return guided["error"] <= v2["error"] + WORSE_BY and covered


def needed_for_b(found: dict, simulation: list[dict]) -> dict:
    """Say which ratio B would need for criterion 1, and which is within reach."""
    rows = [r for r in simulation if r["layout"] == "layout of B" and r["judge"] == "right"
            and r["increase"] == 0.3]  # fmt: skip
    shares: dict = {}
    for row in rows:
        shares.setdefault(row["share"], []).append(row)
    options = []
    for share, own in shares.items():
        v2, guided = (float(np.mean([r[m] for r in own])) for m in ("v2", CANDIDATE))
        needed = (RATIO * (found["v2"]["error"] + v2) - found["guided"]["error"]) / v2
        options.append({"share": share, "needed": needed, "reachable": guided / v2})
    best = max(options, key=lambda o: o["needed"] - o["reachable"])
    return best | {"possible": best["needed"] >= best["reachable"]}


def grade(external: Path, labels: dict, simulation: list[dict], repetitions: int, workers: int):
    result: dict = {"candidate": CANDIDATE, "repetitions": repetitions, "cases": {}}
    if not labels["likely"]:
        return result | {"run_b": False, "why": f"no guidance: {labels['problem']}"}
    for name in PAIRS:
        case = load_case(name, external)
        likely = labels_of(case, labels["likely"])
        parts = cells(case.jobs, likely, case.places, CANDIDATES[CANDIDATE])
        result["cases"][name] = {
            "seeds": {s: figures(case, likely, s, repetitions, workers) for s in SEEDS},
            "chance": chance(case, likely),
            "cells": [(c.group, len(c.jobs), c.places) for c in parts],
        }
    first = result["cases"]["A"]
    divided = len(first["cells"]) > 3
    found = first["seeds"][0]
    b = needed_for_b(found, simulation)
    reasons = [why for why, wrong in (
        ("no size group is divided", not divided), ("A fails criterion 2", not harmless(found)),
        ("criterion 1 is out of reach", not b["possible"])) if wrong]  # fmt: skip
    return result | {"b": b, "run_b": not reasons, "why": "; ".join(reasons)}


def report(result: dict, labels: dict) -> str:
    lines = [f"Experiment 6, candidate {result['candidate']}, {result['repetitions']} repetitions"]
    scores = labels["scores"]
    if scores:
        counts = [list(scores.values()).count(s) for s in range(4)]
        lines.append(f"Jobs with score 0, 1, 2, 3: {counts}. Likely affected: {len(labels['likely'] or [])}")
    for name, one in result["cases"].items():
        lines += ["", PAIRS[name].name, f"  cells (size group, jobs, places): {one['cells']}",
                  f"  {'':<16}{'error':>9}{'ratio':>8}{'signed':>9}{'in range':>10}{'within 10%':>12}"]
        for seed, found in one["seeds"].items():
            for method, f in found.items():
                lines.append(
                    f"  {f'{method}, seed {seed}':<16}{100 * f['error']:>8.2f}%"
                    f"{f['error'] / found['v2']['error']:>8.3f}{100 * f['signed']:>8.2f}%"
                    f"{100 * f['inside']:>9.1f}%{100 * f['within 10%']:>11.1f}%")  # fmt: skip
        c = one["chance"]
        lines.append(
            f"  expected error: AI {100 * c['expected']:.2f}%, random labels {100 * c['random']:.2f}%, "
            f"largest jobs {100 * c['largest']:.2f}%, version 2 {100 * c['v2']:.2f}%. "
            f"p = {c['p']:.3f}, for the largest jobs {c['p largest']:.3f}"
        )
    lines.append("")
    if "b" in result:
        b = result["b"]
        lines.append(f"B would need {b['needed']:.2f} times the error of version 2; "
                     f"right labels reach {b['reachable']:.2f}")  # fmt: skip
    lines.append("RUN B: yes" if result["run_b"] else f"RUN B: NO ({result['why']})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--labels", action="store_true", help="PAID: ask for the labels")
    action.add_argument("--grade", action="store_true", help="grade A and C")
    parser.add_argument("--approved", help="the approved amount in dollars")
    parser.add_argument("--workers", type=int, default=7)
    options = parser.parse_args(argv)
    data = Path(validation.PROJECT) / "data"
    external, target = data / "external", data / "results" / "guided-labels-a.json"
    if options.labels:
        if not options.approved:
            parser.error("--labels needs --approved")
        found = ask(external, target, options.approved)
        print(f"Cost: {format_dollars(found.cost)}. Usable: {'yes' if found.likely else found.problem}")
    elif options.grade:
        labels = json.loads(target.read_text(encoding="utf-8"))
        simulated = json.loads((data / "results" / SIMULATION).read_text(encoding="utf-8"))
        if simulated["verdict"]["chosen"] != CANDIDATE:
            raise SystemExit("The simulation chose another candidate.")
        result = grade(external, labels, simulated["rows"], REPETITIONS, options.workers)
        text = report(result, labels)
        print(text)
        name = f"guided-test-{datetime.now():%Y%m%d-%H%M%S}"
        (data / "results" / f"{name}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        (data / "results" / f"{name}.txt").write_text(text + "\n", encoding="utf-8")
    else:
        request = build_request(change_text(external), job_notes(external))
        text = request["system"] + request["messages"][0]["content"]
        print(text[:1500], "\n[...]\n", text[-1200:], f"\n\n{len(text)} characters")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
