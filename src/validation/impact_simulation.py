"""Checks version 6 of the predictor on recorded pairs of runs, with planted effects. Free.

Two recorded runs of the same version stand for the time before and after a change that
does not affect a job. The cost of affected jobs is multiplied by a planted effect.

    uv run python -m validation.impact_simulation
"""

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import numpy as np

import validation.__main__ as validation
from foresight import evaluate, predictor_v2, predictor_v6
from validation import compare_v3

PLACES = 30
SHARE = 1 / 3  # Of affected jobs.
EFFECTS = (0.6, 1.0, 1.3, 2.0)
# What the labels say: everything right; one affected job in five missed; or right labels,
# while the others become 20% more expensive too.
CASES = ("right", "missed", "everyone")
MISSED, HIDDEN = 0.2, 1.2
REPETITIONS = 400


def play(task: tuple) -> dict:
    number, name, runs, effect, case, repetitions = task
    rows = []
    for r in range(repetitions):
        rng = np.random.default_rng([number, EFFECTS.index(effect), CASES.index(case), r])
        # Two different runs, chosen for each job on its own as in the experiment.
        pairs = [rng.permutation(len(runs))[:2] for _ in runs[0]]
        jobs = [runs[a][i] for i, (a, _) in enumerate(pairs)]
        later = [runs[b][i] for i, (_, b) in enumerate(pairs)]
        keys = [job.key for job in jobs]
        affected = [keys[i] for i in rng.permutation(len(keys))[: round(SHARE * len(keys))]]
        factor = dict.fromkeys(keys, HIDDEN if case == "everyone" else 1.0)
        factor |= dict.fromkeys(affected, effect)
        costs = {job.key: max(1, round(job.original_cost * factor[job.key])) for job in later}
        labels = affected[round(MISSED * len(affected)) :] if case == "missed" else affected
        total, seed = sum(costs.values()), rng.integers(2**32)
        order = predictor_v2.sampling_order(jobs, np.random.default_rng(seed))
        sample = {key: costs[key] for key in predictor_v2.sample_at(order, PLACES)}
        found = predictor_v6.run(jobs, set(labels), PLACES,
                                 lambda chosen: {k: costs[k] for k in chosen},
                                 np.random.default_rng(seed))  # fmt: skip
        row = []
        for measured, result in (
            (sample, predictor_v2.estimate(jobs, sample)), (found.measured, found.estimate)
        ):  # fmt: skip
            unseen = total - sum(measured.values())
            inside = result.low is not None and result.low <= unseen <= result.high
            row += [abs(result.remaining - unseen) / total, inside]
        rows.append([*row, found.way == predictor_v6.NOT_TRUSTED])
    return dict(zip(("v2", "v2 range", "v6", "v6 range", "not trusted"),
                    np.mean(rows, axis=0).tolist()))  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m validation.impact_simulation")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    parser.add_argument("--repetitions", type=int, default=REPETITIONS)
    chosen = parser.parse_args(argv)
    cases = compare_v3.load_cases(validation.PROJECT / "data")
    layouts = {}
    for case in cases:
        # The simple estimates belong to another model, so the recorded cost replaces them.
        runs = [[replace(row[r], simple_estimate=row[r].original_cost) for row in case.estimates] for r in range(len(case.estimates[0]))]
        if case.source == "open" and len(runs) > 1 and len(runs[0]) >= 50:
            # Several comparisons share an original, which counts once.
            layouts.setdefault(tuple(job.original_cost for job in runs[0]), (case.name, runs))
    if not layouts:
        raise evaluate.Ungradable("No recorded original has two runs.")
    print(f"{len(layouts)} originals with repeated runs:", *(name for name, _ in layouts.values()))
    tasks = [
        (n, name, runs, effect, case, chosen.repetitions)
        for n, (name, runs) in enumerate(layouts.values())
        for effect in EFFECTS
        for case in CASES
    ]
    with ProcessPoolExecutor(chosen.workers) as pool:
        found = list(pool.map(play, tasks))
    print("data     labels    effect  error v2   v6     range right v2   v6   checks failed")
    rows = []
    for (_, name, _, effect, case, _), m in zip(tasks, found):
        rows.append({"data": name, "labels": case, "effect": effect} | m)
        print(f"{name.split(':')[0]:8} {case:9} x{effect:<5} {m['v2']:7.2%} {m['v6']:7.2%}     "
              f"{m['v2 range']:7.1%} {m['v6 range']:7.1%}   {m['not trusted']:.1%}")  # fmt: skip
    target = validation.PROJECT / "data" / "results" / "impact-simulation.json"
    target.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
