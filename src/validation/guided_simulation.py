"""Chooses the candidate of version 5 with planted effects on recorded noise.

The rule is fixed in docs/predictor/v5/method.md. No paid requests.

    uv run python -m validation.guided_simulation
"""

import argparse
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import numpy as np

import validation.__main__ as validation
from foresight import evaluate, predictor_v2
from foresight.change_analysis import split
from foresight.predictor import JobEstimate
from foresight.predictor_v5 import CANDIDATES, cells, choose, estimate
from validation import compare_v3

SEED = 0
REPETITIONS = 100
MORE_FOR_B = 10  # The rule for running B needs a precise ratio.
SHARES = (0.1, 0.3, 0.6)
INCREASES = (0.1, 0.2, 0.3, 0.5, 1.0, 2.0)
FORMS = ("equal", "varying")
JUDGES = ("right", "partly right", "random")
REVERSED = 0.3  # Of the scores of a judge that is partly right.
NEEDED = 0.05  # A candidate replaces the default if its error is this much lower...
ALLOWED = 0.05  # ...and with random scores, at most this much above version 2.
DEFAULT = "balanced"
PR_AGENT, LAYOUT_B = "pr-agent: prompt-change", (40, 20)  # Jobs and places.
NAME_B = "layout of B"
LONG = ("claude-4-6-opus", "gpt-5-mini", "kimi-k2-5-high")
LONG_RUN = 100


def layouts(cases: list) -> list[tuple]:
    """Return (name, application, jobs per recorded run, changed costs, places)."""
    found = []
    for case in cases:
        jobs = [tuple(row[r] for row in case.estimates) for r in range(len(case.estimates[0]))]
        if case.source == "open" or case.name == PR_AGENT:
            found.append((case.name, case.app, jobs, case.changed, 30))
        elif case.name in LONG:
            found.append((case.name, case.app, jobs, case.changed, LONG_RUN))
        if case.name == PR_AGENT:
            size, places = LAYOUT_B
            first = [run[:size] for run in jobs]
            found.append((NAME_B, case.app, first, case.changed[:size], places))
    if len(found) != 14 + 2 + len(LONG):
        raise evaluate.Ungradable(f"{len(found)} layouts instead of {16 + len(LONG)}.")
    return found


def judge_scores(affected: np.ndarray, judge: str, rng: np.random.Generator) -> np.ndarray:
    """Return the scores that a simulated AI gives."""
    high = affected ^ (rng.random(len(affected)) < REVERSED) if judge == "partly right" else affected
    scores = 2 * high + rng.integers(2, size=len(high))
    return rng.permutation(scores) if judge == "random" else scores


def one(jobs: list[JobEstimate], costs: dict, likely, places: int, rng) -> dict:
    """Return error and range of version 2 and of every candidate with one random order."""
    total = sum(costs.values())
    order = predictor_v2.sampling_order(jobs, rng)
    sample = {key: costs[key] for key in predictor_v2.sample_at(order, places)}
    found = {"v2": (sample, predictor_v2.estimate(jobs, sample))}
    for name, candidate in CANDIDATES.items():
        if likely is None:
            found[name] = found["v2"]
            continue
        parts = cells(jobs, likely, places, candidate)
        sample = {key: costs[key] for key in choose(parts, order)}
        found[name] = sample, estimate(parts, sample, likely, term=candidate.term)
    out = {}
    for name, (sample, result) in found.items():
        unseen = total - sum(sample.values())
        inside = result.low is not None and result.low <= unseen <= result.high
        out[name] = (abs(result.remaining - unseen) / total, inside)
    return out


def play(task: tuple) -> list[dict]:
    """Average every condition of one layout with one average increase."""
    number, (name, app, runs, changed, places), increase, repetitions = task
    rows = []
    if name == NAME_B:
        repetitions *= MORE_FOR_B
    settings = [(s, increase, f, j) for s in SHARES for f in FORMS for j in JUDGES]
    for share, increase, form, judge in settings:
        found, guided, divided = [], 0, np.zeros(3)
        for r in range(repetitions):
            # The same jobs, effects and orders for every judge.
            rng = np.random.default_rng(
                [SEED, number, r, SHARES.index(share), INCREASES.index(increase), FORMS.index(form)]
            )
            jobs = list(runs[rng.integers(len(runs))])
            count = len(jobs)
            affected = np.zeros(count, dtype=bool)
            affected[rng.choice(count, round(share * count), replace=False)] = True
            size = increase * (rng.exponential(size=count) if form == "varying" else np.ones(count))
            base = changed[np.arange(count), rng.integers(changed.shape[1], size=count)]
            costs = {j.key: int(c) for j, c in zip(jobs, base * (1 + size * affected))}
            order, labels = rng.spawn(2)
            scores = judge_scores(affected, judge, labels)
            chosen = split({j.job_id: int(s) for j, s in zip(jobs, scores)})
            likely = None if chosen is None else {j.key for j in jobs if j.job_id in chosen}
            if likely:
                guided += 1
                groups = [c.group for c in cells(jobs, likely, places, CANDIDATES[DEFAULT])]
                divided += [groups.count(g) == 2 for g in range(3)]
            found.append(one(jobs, costs, likely, places, order))
        row = {"layout": name, "app": app, "share": share, "increase": increase, "form": form,
               "judge": judge, "guided": guided / repetitions,
               "divided": (divided / repetitions).tolist()}  # fmt: skip
        for method in found[0]:
            row[method] = float(np.mean([f[method][0] for f in found]))
            row[f"{method}: inside"] = float(np.mean([f[method][1] for f in found]))
        rows.append(row)
    return rows


def average(rows: list[dict], value: str, wanted: Callable = lambda row: True) -> float:
    """Average over the rows of each application, then over the applications."""
    by_app: dict = {}
    for row in rows:
        if wanted(row):
            by_app.setdefault(row["app"], []).append(row[value])
    return float(np.mean([np.mean(values) for values in by_app.values()]))


def decide(rows: list[dict]) -> dict:
    """Apply the rule for the choice."""
    useful = lambda row: row["judge"] != "random"
    random = lambda row: row["judge"] == "random"
    methods = ("v2", *CANDIDATES)
    helped = {m: average(rows, m, useful) for m in methods}
    harmed = {m: average(rows, m, random) for m in methods}
    safe = [c for c in CANDIDATES if harmed[c] <= (1 + ALLOWED) * harmed["v2"]]
    better = [c for c in safe if helped[c] <= (1 - NEEDED) * helped[DEFAULT]]
    if better:
        chosen = min(better, key=helped.get)
    else:
        chosen = DEFAULT if DEFAULT in safe else None
    return {"chosen": chosen, "useful": helped, "random": harmed}


def report(rows: list[dict], verdict: dict) -> str:
    methods = ("v2", *CANDIDATES)
    head = f"{'':<34}" + "".join(f"{m:>20}" for m in methods)
    line = lambda label, values: f"{label:<34}" + "".join(f"{100 * v:>19.2f}%" for v in values)
    lines = [f"CHOSEN: {verdict['chosen']}", "", "Average error, each application equally", head,
             line("right and partly right", verdict["useful"].values()),
             line("random", verdict["random"].values())]  # fmt: skip
    for judge in JUDGES:
        for increase in INCREASES:
            wanted = lambda row: row["judge"] == judge and row["increase"] == increase
            lines.append(line(f"  {judge}, +{increase:.0%}", [average(rows, m, wanted) for m in methods]))
    lines += ["", "Coverage of the 90% range", head]
    for judge in JUDGES:
        wanted = lambda row: row["judge"] == judge
        lines.append(line(judge, [average(rows, f"{m}: inside", wanted) for m in methods]))
    lines += ["", "Layout of B, by share of affected jobs, right", head]
    for row in rows:
        if row["layout"] == NAME_B and row["judge"] == "right" and row["form"] == "equal":
            label = f"  {row['share']:.0%} of jobs, +{row['increase']:.0%}"
            lines.append(line(label, [row[m] for m in methods]))
    lines += ["", "How often guidance exists, and small, medium and large jobs are divided (right)"]
    for name in dict.fromkeys(row["layout"] for row in rows):
        for share in SHARES:
            own = [r for r in rows if r["layout"] == name and r["share"] == share and r["judge"] == "right"]
            values = [np.mean([r["guided"] for r in own]), *np.mean([r["divided"] for r in own], axis=0)]
            lines.append(line(f"  {name[:24]} {share:.0%}", values))
    return "\n".join(lines)


def best_task(task: tuple) -> np.ndarray:
    jobs, changed, places, likely, repetitions = task
    found = []
    for r in range(repetitions):
        rng = np.random.default_rng([SEED, 99, r])
        base = changed[np.arange(len(jobs)), rng.integers(changed.shape[1], size=len(jobs))]
        costs = {j.key: int(c) for j, c in zip(jobs, base)}
        found.append([error for error, _ in one(jobs, costs, likely, places, rng).values()])
    return np.mean(found, axis=0)


def best_possible(cases: list, workers: int, repetitions: int = 1500) -> str:
    """Use labels from the actual costs of data already graded. No real judge could know them."""
    tasks, names = [], []
    for case in cases:
        if case.app not in ("telecom", "pr-agent", "paper-qa", "gptme"):
            continue
        jobs = [row[0] for row in case.estimates]
        s = np.array([j.simple_estimate for j in jobs], dtype=float)
        y = case.changed.mean(axis=1)
        for kind, value in (("increase", y / s), ("residual", y - np.polyval(np.polyfit(s, y, 1), s))):
            for share in (0.5, 0.3):
                limit = np.quantile(value, 1 - share)
                likely = {j.key for j, v in zip(jobs, value) if v > limit}
                tasks.append((jobs, case.changed, 30, likely, repetitions))
                names.append(f"{case.name[:34]:<36}{kind}, top {share:.0%}")
    found = evaluate.run_tasks(best_task, tasks, workers)
    head = f"{'Error of version 2, then ratios to it':<56}" + "".join(f"{m:>20}" for m in ("v2", *CANDIDATES))
    return "\n".join([head] + [
        f"{name:<56}{100 * row[0]:>19.2f}%" + "".join(f"{v / row[0]:>20.2f}" for v in row[1:])
        for name, row in zip(names, found)
    ])  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--repetitions", type=int, default=REPETITIONS)
    parser.add_argument("--workers", type=int, default=7)
    parser.add_argument("--best", action="store_true", help="only show the best possible result")
    options = parser.parse_args(argv)
    data = Path(validation.PROJECT) / "data"
    if options.best:
        text = best_possible(compare_v3.load_cases(data), options.workers)
        print(text)
        (data / "results" / "guided-best-possible.txt").write_text(text + "\n", encoding="utf-8")
        return 0
    found = layouts(compare_v3.load_cases(data))
    tasks = [(n, one, i, options.repetitions) for i in INCREASES for n, one in enumerate(found)]
    rows = [r for part in evaluate.run_tasks(play, tasks, options.workers) for r in part]
    verdict = decide(rows)
    text = report(rows, verdict)
    print(text)
    if options.repetitions == REPETITIONS:
        name = f"guided-simulation-{datetime.now():%Y%m%d-%H%M%S}"
        saved = {"repetitions": REPETITIONS, "seed": SEED, "verdict": verdict, "rows": rows}
        folder = data / "results"
        (folder / f"{name}.json").write_text(json.dumps(saved, indent=1), encoding="utf-8")
        (folder / f"{name}.txt").write_text(text + "\n", encoding="utf-8")
        print(f"\nSaved: data/results/{name}.json and .txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
