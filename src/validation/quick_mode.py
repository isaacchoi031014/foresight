"""Prints the figures behind the quick mode (docs/predictor/v2/quick-mode.md).

An exploration on costs that were already saved: it pays nothing, writes nothing
and takes about a minute. Each case is repeated 200 times with verdict.judge.

    uv run python -m validation.quick_mode
"""

import json
import math
from concurrent.futures import ProcessPoolExecutor

import numpy as np

import validation.__main__ as validation
from foresight import verdict
from foresight.predictor import JobEstimate
from foresight.predictor_v2 import estimate, sample_at, sampling_order
from validation import compare_v3, impact_costs

REPETITIONS = 200
FACTORS = (1.0, 1.2, 1.3, 1.5)  # The average change that costs are scaled to.
COMMANDS = "PR-Agent three commands"
RESULTS = (verdict.CLEAR_INCREASE, verdict.POSSIBLE_INCREASE, verdict.NO_CLEAR_CHANGE)


def load_cases() -> list[tuple]:
    """Return (name, same version?, old costs, simple estimates, new costs): jobs x runs."""
    cases, seen = [], set()
    for case in compare_v3.load_cases(validation.PROJECT / "data"):
        old = np.array([[e.original_cost for e in row] for row in case.estimates], float)
        simple = np.array([[e.simple_estimate for e in row] for row in case.estimates], float)
        cases.append((case.name, False, old, simple, case.changed.astype(float)))
        if old.shape[1] > 1 and old.tobytes() not in seen:  # Two runs of one version.
            seen.add(old.tobytes())
            cases.append((case.name, True, old, old, old))
    setup = impact_costs.Setup(validation.PROJECT)
    answers = validation.PROJECT / "data" / "impact-benchmark" / "answers.json"
    comparisons = impact_costs.load(setup, json.loads(answers.read_text(encoding="utf-8")))[0]
    jobs = next(c for c in comparisons if c.name == "N").jobs
    old = np.array([job.before for job in jobs], float)
    return [*cases, (COMMANDS, True, old, old, old)]


def repeat(task: tuple) -> dict:
    """Sample one case. size None means the recorded list, ran the sample."""
    (name, same, old, simple, new), size, ran, seed = task
    rng = np.random.default_rng([seed, size or 0, ran])
    count, runs = old.shape
    truth = new.mean() / old.mean()  # What the average of the recorded runs says.
    found = {factor: [] for factor in FACTORS}
    for _ in range(REPETITIONS):
        rows = np.arange(count) if size is None else rng.integers(count, size=size)
        first = rng.integers(runs, size=len(rows))
        if same:  # The "change" is another run of the same version.
            second = (first + rng.integers(1, runs, size=len(rows))) % runs
        else:
            second = rng.integers(new.shape[1], size=len(rows))
        o, s, y = old[rows, first], simple[rows, first], new[rows, second]
        jobs = [JobEstimate("a", f"{i:04}", int(a), int(b), False)
                for i, (a, b) in enumerate(zip(o, s))]  # fmt: skip
        keys = [job.key for job in jobs]
        if ran < len(jobs):
            keys = sample_at(sampling_order(jobs, rng), ran)
        rows_run = np.array([int(key[1]) for key in keys])
        measured = {key: int(y[int(key[1])]) for key in keys}
        unseen = estimate(jobs, measured)
        for factor in FACTORS:
            scale = factor if factor == 1 else factor / truth
            point, low, high = (scale * (sum(measured.values()) + rest)
                                for rest in (unseen.remaining, unseen.low, unseen.high))  # fmt: skip
            pairs = list(zip(o[rows_run], scale * y[rows_run]))
            real = scale * y.sum()
            found[factor].append((
                verdict.judge(o.sum(), point, low, high, pairs).result,
                abs(point / real - 1),
                low - 1e-9 * real <= real <= high + 1e-9 * real,
            ))  # fmt: skip
    return found


def shares(found: list[dict], factor: float) -> dict:
    """Average the shares of each result over cases."""
    results = [[one[0] for one in case[factor]] for case in found]
    mean = lambda names: np.mean([np.mean([r in names for r in case]) for case in results])
    return {
        "clear": mean(RESULTS[:1]),
        "possible": mean(RESULTS[1:2]),
        "clear or possible": mean(RESULTS[:2]),
        "no clear": mean(RESULTS[2:]),
        "decrease": mean((verdict.CLEAR_DECREASE, verdict.POSSIBLE_DECREASE)),
    }


def percent(share: float) -> str:
    """Round halves up, as in the design document."""
    return f"{math.floor(100 * share + 0.5 + 1e-9)}%"


def main() -> None:
    cases = load_cases()
    # The seed of a case is its place in the list, so the figures repeat exactly.
    settings = [(None, 30), (25, 30), (600, 30), (600, 100)]
    tasks = [(case, size, ran, i) for i, case in enumerate(cases) for size, ran in settings]
    with ProcessPoolExecutor() as pool:
        found = list(pool.map(repeat, tasks))
    pick = lambda same, size, ran: [
        (task[0][0], result) for task, result in zip(tasks, found)
        if task[0][1] == same and task[1:3] == (size, ran)
    ]  # fmt: skip

    print("A change that is not there: list of 600, 30 jobs run")
    for name, result in pick(True, 600, 30):
        s = shares([result], 1.0)
        print(f"  {name[:40]:42}clear increase {percent(s['clear'])}, "
              f"possible {percent(s['possible'])}, no clear change {percent(s['no clear'])}, "
              f"decrease {percent(s['decrease'])}")  # fmt: skip
    for size, label in ((25, "lists of 25"), (None, "original lists")):
        most = max(shares([r], 1.0)["clear"] for _, r in pick(True, size, 30))
        print(f"  Highest false clear increase on {label}: {most:.1%}")

    for ran in (30, 100):
        print(f"\nAn increase that is there: list of 600, {ran} jobs run")
        for same, label in ((True, "Same version, scaled"), (False, "Recorded changes, scaled")):
            results = [r for _, r in pick(same, 600, ran)]
            for factor in FACTORS[1:]:
                s = shares(results, factor)
                print(f"  {label} ({len(results)} cases), +{factor - 1:.0%}: "
                      f"clear {percent(s['clear'])}, "
                      f"clear or possible {percent(s['clear or possible'])}, "
                      f"no clear change {percent(s['no clear'])}, "
                      f"decrease {s['decrease']:.1%}")  # fmt: skip
        results = [r for _, r in pick(False, 600, ran)]
        errors = [np.mean([one[1] for one in r[1.2]]) for r in results]
        covered = [np.mean([one[2] for one in r[1.2]]) for r in results]
        print(f"  Recorded changes: average error {percent(np.mean(errors))}, in the range "
              f"{percent(np.mean(covered))} on average and {percent(min(covered))} at worst")  # fmt: skip


if __name__ == "__main__":
    main()
