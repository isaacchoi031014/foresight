"""The holdout test of predictor v2 (docs/experiments/03-holdout/protocol.md): uv run python -m validation.holdout

Without a flag, only the comparisons and their files are checked. --grade reads
the locked records and grades them, once. --open grades the open records with
the same code, to try out the program. It makes no API calls and costs nothing.
"""

import argparse
import hashlib
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

from foresight import evaluate, predictor, predictor_v2
from foresight.list_prices import LIST_PRICES, LIST_PRICES_CHECKED_ON
from foresight.predictor_v2 import (
    StepRun,
    _close_enough,
    _enough_jobs,
    estimate,
    run_adaptively,
    sample_at,
    sampling_order,
)
from validation import __main__ as validation
from validation import report as validation_report
from validation.comparisons import (
    COMPARISONS,
    DEEPSEEK,
    GPT_4_1,
    GPT_4_1_MINI,
    KIMI,
    O4_MINI,
    SONNET_3_7,
    Listed,
)
from validation.load import load

# Fixed in docs/experiments/03-holdout/protocol.md before any result was seen. Do not change them.
MAX_JOBS = 75
REPETITIONS = 1000
SEEDS = (0, 1, 2)  # Only seed 0 decides.
CLOSE = 0.10  # A whole-list error of at most this is close.
RELIABLE_PERCENT = 85  # Criterion 1: percent of success reports that are close.
COVERAGE_PERCENT = 85  # Criterion 2: percent of repetitions with the cost in the range...
HONEST_NEEDED = 7  # ...in at least this many comparisons.
USEFUL_PERCENT = 50  # Criterion 3: success in MORE than this percent of repetitions...
USEFUL_NEEDED = 4  # ...in at least this many comparisons.
NO_DIFFERENCE = 0.005
INCONCLUSIVE = 0.05  # A share this near to its threshold is inconclusive.
RULE_DIFFERENCE = 0.05  # How much more often success reports must be close, to support the rule.
COUNT = 8
ALLOWED_STOPS = ("target reached", "job limit", "end of the list")

FIXED = (30, 50, 75)  # 75 is also "always run 75 jobs and always report success".
METHODS = ("v2", "fixed 30", "fixed 50", "fixed 75", "v1", "v1 30", "simple", "average")
RANGED = ("v2", "fixed 30", "fixed 50", "fixed 75")  # The methods of version 2.
UNRANGED = ("v1", "v1 30", "simple", "average")  # No range or success report is graded.
LABELS = {
    "v2": "version 2", "fixed 30": "v2, 30 jobs", "fixed 50": "v2, 50 jobs",
    "fixed 75": "v2, 75 jobs", "v1": "version 1", "v1 30": "v1, 30 jobs",
    "simple": "simple estimate", "average": "plain average",
}  # fmt: skip

# The stream of random numbers for the sampling order. evaluate.py uses 0 to 6.
ORDER = 10

# --- The 8 comparisons ---


def _exgentic(short: str, kind: str, changed: str, models: tuple = ()) -> Listed:
    return Listed(
        f"swebench: {short}", "swebench", kind, "exgentic",
        f"tool_calling / {DEEPSEEK}", changed, models, 1, 80,
    )  # fmt: skip


def _tau2_file(model: str, app: str, setup: str) -> str:
    return f"{model}_{app}_{setup}_{GPT_4_1}_4trials.json"


def _tau2(short: str, kind: str, changed: str, models: tuple = ()) -> Listed:
    original = _tau2_file(GPT_4_1, "telecom", "default")
    return Listed(
        f"telecom: {short}", "telecom", kind, "tau2", original, changed, models, 4, 80
    )


WORKFLOW_FILE = _tau2_file(GPT_4_1, "telecom-workflow", "default")
# This file calls its application "telecom-workflow". It is the telecom
# application with another policy, so it is treated as "telecom" here only.
DOMAINS = {WORKFLOW_FILE: "telecom-workflow"}

HOLDOUT = (
    _exgentic("model Kimi K2.5", "model", f"tool_calling / {KIMI}", ((DEEPSEEK, KIMI),)),
    _exgentic("agent openai_solo", "agent", f"openai_solo / {DEEPSEEK}"),
    _exgentic("agent smolagents_code", "agent", f"smolagents_code / {DEEPSEEK}"),
    _tau2(
        "model Claude 3.7 Sonnet", "model",
        _tau2_file(SONNET_3_7, "telecom", "default"), ((GPT_4_1, SONNET_3_7),),
    ),  # fmt: skip
    _tau2(
        "model GPT-4.1 mini", "model",
        _tau2_file(GPT_4_1_MINI, "telecom", "base"), ((GPT_4_1, GPT_4_1_MINI),),
    ),  # fmt: skip
    _tau2(
        "model o4-mini", "model",
        _tau2_file(O4_MINI, "telecom", "default"), ((GPT_4_1, O4_MINI),),
    ),  # fmt: skip
    _tau2("policy telecom-workflow", "policy", WORKFLOW_FILE),
    _tau2("agent op", "agent", _tau2_file(GPT_4_1, "telecom", "op")),
)

# The numbers of shared jobs, fixed before grading, in the order of HOLDOUT.
SHARED_JOBS = dict(zip((i.name for i in HOLDOUT), (98, 100, 100, 114, 114, 114, 114, 114)))

# --- Grading ---


def play(
    task: tuple, *, max_jobs: int = MAX_JOBS, fixed: tuple = FIXED, normal_limit: bool = False
) -> dict[str, dict[str, np.ndarray]]:
    """Play every repetition of one comparison. Return numbers per method and repetition.

    normal_limit also runs version 2 with its own job limit (the method "normal").
    """
    jobs, seed, repetitions = task
    # The same streams as evaluate.simulate, so the drawn runs are the same.
    original_picks = evaluate.run_picks(seed, jobs, evaluate.ORIGINAL_RUNS, repetitions)
    changed_picks = evaluate.run_picks(seed, jobs, evaluate.CHANGED_RUNS, repetitions)
    out = {}
    for r in range(repetitions):
        estimates = [jobs.estimates[i][run] for i, run in enumerate(original_picks[r])]
        changed = jobs.changed[np.arange(jobs.count), changed_picks[r]]
        costs = {job.key: int(cost) for job, cost in zip(estimates, changed)}
        found = _one_repetition(
            jobs.app, estimates, costs, seed, r,
            max_jobs=max_jobs, fixed=fixed, normal_limit=normal_limit,
        )  # fmt: skip
        for method, values in found.items():
            arrays = out.setdefault(method, {name: np.zeros(repetitions) for name in values})
            for name, value in values.items():
                arrays[name][r] = value
    return out


def _one_repetition(
    app: str,
    estimates: list,
    costs: dict,
    seed: int,
    r: int,
    *,
    max_jobs: int = MAX_JOBS,
    fixed: tuple = FIXED,
    normal_limit: bool = False,
) -> dict:
    """Run version 2 once, and give every other method the same sampling order."""
    total = sum(costs.values())

    # The stream depends on the application, not on the comparison.
    def order_stream():
        return evaluate.stream(seed, app, ORDER, r)

    def adaptive(**limit) -> tuple[dict, predictor_v2.Result]:
        measured = {}

        def run(keys):
            found = {key: costs[key] for key in keys}
            measured.update(found)
            return StepRun(found)

        result = run_adaptively(estimates, run, order_stream(), **limit)
        if result.stop_reason not in ALLOWED_STOPS:
            raise RuntimeError(f"Version 2 stopped for an unexpected reason: {result.stop_reason}")
        return measured, result

    measured, result = adaptive(max_jobs=max_jobs)

    def figures(sample: dict, remaining: float, low=None, high=None, success=False) -> dict:
        run_total = sum(sample.values())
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
        }

    def plain(sample: dict) -> list:
        return [job for job in estimates if job.key not in sample]

    def version_1(sample: dict) -> dict:
        # No range is needed, so nothing is drawn.
        old = predictor.predict(estimates, sample, order_stream(), draws=0)
        return figures(sample, old.remaining)

    found = {"v2": figures(measured, result.remaining, result.low, result.high, result.reached)}
    order = sampling_order(estimates, order_stream())  # The order of the adaptive run.
    samples = {
        count: {key: costs[key] for key in sample_at(order, min(count, len(costs)))}
        for count in fixed
    }
    for count, sample in samples.items():
        one = estimate(estimates, sample)
        success = _enough_jobs(len(sample), len(costs)) and _close_enough(one, sum(sample.values()))
        found[f"fixed {count}"] = figures(sample, one.remaining, one.low, one.high, success)
    found["v1"] = version_1(measured)
    if 30 in samples:
        found["v1 30"] = version_1(samples[30])
    found["simple"] = figures(measured, sum(job.simple_estimate for job in plain(measured)))
    found["average"] = figures(
        measured, sum(measured.values()) / len(measured) * len(plain(measured))
    )
    if normal_limit:
        sample, own = adaptive()
        found["normal"] = figures(sample, own.remaining, own.low, own.high, own.reached)
    return found


def summarise(out: dict) -> dict[str, dict]:
    """Turn the numbers of every repetition into the figures that are reported."""
    summary = {}
    for method, values in out.items():
        success = values["success"] == 1
        close = values["error"] <= CLOSE + evaluate.ROUNDING
        figures = {
            "repetitions": len(close),
            "jobs": float(values["jobs"].mean()),
            "measured_share": float(values["share"].mean()),
            "error": float(values["error"].mean()),
            "close": int(close.sum()),
            "unseen_error": float(values["unseen_error"].mean()),
        }
        if method not in UNRANGED:
            widths = values["width"][~np.isnan(values["width"])]
            figures |= {
                "successes": int(success.sum()),
                "right": int((success & close).sum()),
                "inside": int(values["inside"].sum()),
                "above": float(values["above"].mean()),
                "below": float(values["below"].mean()),
                "width": float(np.median(widths)) if len(widths) else None,
            }
        summary[method] = figures
    return summary


def _reliable(right: int, successes: int) -> bool:
    # Whole numbers, so that exactly 85% counts.
    return successes > 0 and 100 * right >= RELIABLE_PERCENT * successes


def _honest(figures: dict) -> bool:
    return 100 * figures["inside"] >= COVERAGE_PERCENT * figures["repetitions"]


def _useful(figures: dict) -> bool:
    return 100 * figures["successes"] > USEFUL_PERCENT * figures["repetitions"]


def judge(summaries: list[dict]) -> dict:
    """Apply the four criteria of docs/experiments/03-holdout/protocol.md to the summaries of all comparisons."""
    successes = sum(s["v2"]["successes"] for s in summaries)
    right = sum(s["v2"]["right"] for s in summaries)
    honest = sum(_honest(s["v2"]) for s in summaries)
    useful = sum(_useful(s["v2"]) for s in summaries)
    errors = {m: sum(s[m]["error"] for s in summaries) / len(summaries) for m in METHODS}
    met = {
        "1": _reliable(right, successes),
        "2": honest >= HONEST_NEEDED,
        "3": useful >= USEFUL_NEEDED,
        "4": errors["v2"] < errors["simple"] - evaluate.ROUNDING,
    }

    def unclear(one: str, other: str) -> bool:
        return abs(errors[one] - errors[other]) < NO_DIFFERENCE - evaluate.ROUNDING

    close = sum(s["v2"]["close"] for s in summaries)
    repetitions = sum(s["v2"]["repetitions"] for s in summaries)
    others = repetitions - successes
    with_success = right / successes if successes else None
    without_success = (close - right) / others if others else None
    return {
        "comparisons": len(summaries),
        # The criteria were written for 8 comparisons, so other lists get no verdict.
        "passed": all(met.values()) if len(summaries) == COUNT else None,
        "met": met,
        "successes": successes,
        "right": right,
        "honest": honest,
        "useful": useful,
        "errors": errors,
        "close_with_success": with_success,
        "close_without_success": without_success,
        "stopping_rule": _stopping_rule(summaries, with_success, without_success),
        "close_always_75": sum(s["fixed 75"]["close"] for s in summaries) / repetitions,
        "no_clear_difference": {
            "v2 and the plain average": unclear("v2", "average"),
            "version 2 and version 1, same sampled jobs": unclear("v2", "v1"),
            "version 2 and version 1, 30 jobs": unclear("fixed 30", "v1 30"),
        },
    }


def _stopping_rule(summaries: list[dict], with_success, without_success) -> dict:
    """Are success reports more often close, over all comparisons and within each one?"""
    pooled = None
    if with_success is not None and without_success is not None:
        pooled = with_success - without_success
    total = weights = 0
    for summary in summaries:
        f = summary["v2"]
        others = f["repetitions"] - f["successes"]
        if f["successes"] and others:  # Only then can the two be compared.
            difference = f["right"] / f["successes"] - (f["close"] - f["right"]) / others
            total += f["successes"] * difference
            weights += f["successes"]
    within = total / weights if weights else None
    needed = RULE_DIFFERENCE - evaluate.ROUNDING
    supported = within is not None and pooled >= needed and within >= needed
    return {"pooled": pooled, "within": within, "supported": supported}


# --- Report ---


def record_lines(listed: list, records: dict, jobs: dict, problems: dict) -> list[str]:
    """Counts from the records of each side, written as in the validation report."""
    results = []
    for item in listed:
        found = jobs.get(item.name)
        results.append(
            evaluate.ComparisonResult(
                item.name, item.app, item.kind, problem=problems.get(item.name),
                jobs=found.count if found else 0, runs=found.runs if found else 0,
            )  # fmt: skip
        )
    lines = validation_report._records(results, records)
    return [*lines, "  Failed requests are counted as free."]


def report(found: dict[int, dict], listed: list, jobs: dict, is_open: bool) -> str:
    """Return the report. found maps a seed to its summaries and judgement."""
    official = found[SEEDS[0]]
    verdict = official["judgement"]
    pairs = list(zip(listed, official["summaries"]))
    lines = ["Holdout test of predictor v2 (docs/experiments/03-holdout/protocol.md)"]
    if is_open:
        lines = [
            "OPEN DATA, NOT A HOLDOUT. This only tries out the holdout program.",
            "Version 2 was developed on these records, so the figures are optimistic.",
        ]
    passed = {True: "PASS", False: "FAIL", None: "no verdict (not the 8 comparisons)"}
    lines += ["", f"OVERALL RESULT: {passed[verdict['passed']]}", *_criteria(verdict)]
    lines += _claims(verdict, pairs)
    lines += _tables(pairs, jobs)
    lines += _groups(pairs)
    lines += ["", "Other seeds (they do not change the result)"]
    for seed in SEEDS[1:]:
        lines += [f"  Seed {seed}:", *[f"  {line}" for line in _criteria(found[seed]["judgement"])]]
    lines += [
        "",
        "Limits",
        "- Only short lists are tested: up to about three quarters of the jobs are run.",
        "- Version 2 cannot adapt for telecom: with 114 jobs it always runs exactly 75 jobs.",
        "- 'Usefulness' only means that success is reported often; at most about half of the",
        "  jobs are saved.",
        "- The comparisons share two originals and their jobs, and the repetitions reuse them.",
        "  The evidence is closer to two applications than to 8 independent tests.",
        "- Some models and agents also appear in the open data.",
        "- The whole-list error includes measured costs, so it is easier than the not-run error.",
        "- Criterion 4 is easy, because the simple estimate was poor on the open data.",
        "- A pass would not show that the formula is better.",
        "- If version 2 is changed because of this result, these records are no longer a holdout.",
    ]
    return "\n".join(lines)


def _criteria(verdict: dict) -> list[str]:
    word = {key: "met" if met else "NOT MET" for key, met in verdict["met"].items()}
    count = verdict["comparisons"]
    share = verdict["right"] / verdict["successes"] if verdict["successes"] else None
    errors = verdict["errors"]
    return [
        f"1. Reliable reports: {verdict['right']} of {verdict['successes']} success reports "
        f"({_percent(share)}{_near(share, RELIABLE_PERCENT)}) were within 10% (needs 85%): "
        f"{word['1']}",
        f"2. Honest range: {verdict['honest']} of {count} comparisons hold the cost in 85% "
        f"(needs {HONEST_NEEDED} of {COUNT}): {word['2']}",
        f"3. Usefulness: {verdict['useful']} of {count} comparisons report success in more than "
        f"half (needs {USEFUL_NEEDED} of {COUNT}): {word['3']}",
        f"4. Improvement: average whole-list error {_percent(errors['v2'])}, simple estimate "
        f"{_percent(errors['simple'])}: {word['4']}",
    ]


def _claims(verdict: dict, pairs: list) -> list[str]:
    """What the report may and may not say (docs/experiments/03-holdout/protocol.md, "Limits on claims")."""
    lines = [
        "",
        "Within 10%: repetitions with a success report "
        f"{_percent(verdict['close_with_success'])}, without one "
        f"{_percent(verdict['close_without_success'])}; always running 75 jobs and always "
        f"reporting success {_percent(verdict['close_always_75'])}.",
        *_rule_lines(verdict["stopping_rule"], pairs),
        "Average whole-list errors: "
        + ", ".join(f"{LABELS[m]} {_percent(verdict['errors'][m])}" for m in METHODS),
    ]
    lines += [
        f"There is no clear difference between {what} (less than 0.5 points)."
        for what, unclear in verdict["no_clear_difference"].items()
        if unclear
    ]
    for item, summary in pairs:
        f = summary["v2"]
        if f["successes"] and not _reliable(f["right"], f["successes"]):
            lines.append(
                f"NOT RELIABLE: in {item.name}, only {f['right']} of {f['successes']} success "
                "reports were right. They must not be called reliable."
            )
    for app in sorted({item.app for item, _ in pairs}):
        chosen = [summary["v2"] for item, summary in pairs if item.app == app]
        useful = sum(_useful(f) for f in chosen)
        line = f"Usefulness, {app}: {useful} of {len(chosen)} comparisons meet criterion 3."
        if not useful:
            line += " Usefulness must not be claimed for this application."
        lines.append(line)
    return lines


def _rule_lines(rule: dict, pairs: list) -> list[str]:
    lines = ["Within 10% in each comparison, with and without a success report:"]
    for item, summary in pairs:
        f = summary["v2"]
        others = f["repetitions"] - f["successes"]
        with_it = f["right"] / f["successes"] if f["successes"] else None
        without = (f["close"] - f["right"]) / others if others else None
        lines.append(
            f"  {item.name}: with {_percent(with_it)} of {f['successes']}, without "
            f"{_percent(without)} of {others}"
        )
    needed = f"(both must be at least {100 * RULE_DIFFERENCE:.0f} points)"
    pooled = _points(rule["pooled"])
    if rule["within"] is None:
        lines.append(
            f"Difference over all comparisons together: {pooled}. No comparison had both "
            "outcomes, so this could not be tested within comparisons."
        )
    else:
        lines.append(
            f"Difference over all comparisons together: {pooled}; within comparisons: "
            f"{_points(rule['within'])} {needed}."
        )
    word = "SUPPORTED" if rule["supported"] else "NOT SUPPORTED"
    lines.append(f"The stopping rule is {word} by this test.")
    return lines


def _points(difference: float | None) -> str:
    return "none" if difference is None else f"{100 * difference:+.1f} points"


TABLE_ROW = "  {:<16}{:>5}{:>9}{:>7}{:>8}{:>9}{:>9}{:>8}{:>9}{:>7}{:>7}{:>7}"
TABLE_HEADER = TABLE_ROW.format(
    "method", "jobs", "measured", "error", "within", "not-run", "success", "right",
    "in range", "width", "above", "below",
)  # fmt: skip


def _table_row(label: str, f: dict) -> str:
    """One method of one comparison. Methods without a range leave those columns empty."""
    extra = [""] * 6
    if "successes" in f:
        right = f["right"] / f["successes"] if f["successes"] else None
        shares = [f[n] / f["repetitions"] for n in ("successes", "inside")]
        extra = [
            _percent(shares[0]), _percent(right), _percent(shares[1]),
            *[_percent(f[n]) for n in ("width", "above", "below")],
        ]  # fmt: skip
    return TABLE_ROW.format(
        label, f"{f['jobs']:.0f}", _percent(f["measured_share"]), _percent(f["error"]),
        _percent(f["close"] / f["repetitions"]), _percent(f["unseen_error"]), *extra,
    )  # fmt: skip


def _tables(pairs: list, jobs: dict) -> list[str]:
    lines = [
        "",
        "Each comparison (seed 0). error = whole list; within = share of repetitions within 10%;",
        "not-run = error for the jobs not run only; right = success reports within 10%;",
        "in range, above, below = the 90% range of the jobs not run; width = the median width",
        "of that range, as a share of the actual cost of the jobs not run.",
    ]
    for item, summary in pairs:
        lines += ["", f"{item.name} ({item.kind}, {jobs[item.name]} jobs)", TABLE_HEADER]
        lines += [_table_row(LABELS[method], summary[method]) for method in METHODS]
        f = summary["v2"]
        unsure = [
            name
            for name, share, threshold in (
                ("in range", f["inside"] / f["repetitions"], COVERAGE_PERCENT),
                ("success", f["successes"] / f["repetitions"], USEFUL_PERCENT),
                ("right", f["right"] / f["successes"] if f["successes"] else None,
                 RELIABLE_PERCENT),
            )
            if _near(share, threshold)
        ]  # fmt: skip
        if unsure:
            lines.append(f"  Inconclusive (within 5 points of the threshold): {', '.join(unsure)}")
    return lines


def _groups(pairs: list) -> list[str]:
    """Results for each application and each kind of change."""
    lines = ["", "Averages by application and by kind of change (seed 0, comparisons equal)"]
    groups = [("application", a) for a in sorted({item.app for item, _ in pairs})]
    groups += [("kind", kind) for kind in ("model", "agent", "policy")]
    for field, value in groups:
        chosen = [
            summary
            for item, summary in pairs
            if (item.app if field == "application" else item.kind) == value
        ]
        if not chosen:
            continue

        def mean(method: str, name: str, share: bool = False) -> str:
            values = [s[method][name] / (s[method]["repetitions"] if share else 1) for s in chosen]
            return _percent(sum(values) / len(values))

        lines.append(
            f"  {value} ({len(chosen)}): error {mean('v2', 'error')}, not-run error "
            f"{mean('v2', 'unseen_error')}, within 10% {mean('v2', 'close', True)}, success "
            f"{mean('v2', 'successes', True)}, in range {mean('v2', 'inside', True)}; errors of "
            f"simple estimate {mean('simple', 'error')}, plain average {mean('average', 'error')}, "
            f"version 1 {mean('v1', 'error')}"
        )
    return lines


def _near(share: float | None, percent: int) -> str:
    near = share is not None and abs(share - percent / 100) <= INCONCLUSIVE + evaluate.ROUNDING
    return ", inconclusive" if near else ""


def _percent(share: float | None) -> str:
    return "none" if share is None else f"{share:.1%}"


# --- Command ---


def main(
    argv: list[str] | None = None,
    *,
    listed: tuple | None = None,
    data: Path = validation.PROJECT / "data",
    repetitions: int = REPETITIONS,
    shared_jobs: dict = SHARED_JOBS,
) -> int:
    """The arguments after argv can be changed by the tests only."""
    parser = argparse.ArgumentParser(prog="validation.holdout", description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--grade", action="store_true", help="read and grade the holdout, once")
    group.add_argument("--open", action="store_true", help="grade the open records instead")
    parser.add_argument("--workers", type=int, default=4, help="at most 4")
    args = parser.parse_args(argv)
    if listed is None:
        listed = COMPARISONS if args.open else HOLDOUT
    listed = list(listed)

    missing = _missing_files(data / "external", listed)
    if not args.grade and not args.open:
        print("Check only. Nothing in the records was read.")
        for item in listed:
            absent = missing.get(item.name)
            state = f"MISSING: {', '.join(absent)}" if absent else "present"
            print(f"  {item.name} ({item.kind}): files {state}")
            print(f"    original: {item.original}\n    changed:  {item.changed}")
        print(
            "Versions, gradability and job counts need the locked records to be read. "
            "Only --grade does that."
        )
        return 1 if missing else 0

    if args.grade and list((data / "results").glob("holdout-*")):
        _say("Stopped: a holdout result already exists. The holdout can be used only once.")
        return 1
    if missing:
        _say(f"Stopped: files are missing for {', '.join(missing)}.")
        return 1
    digest = hashlib.sha256(Path(predictor.__file__).read_bytes()).hexdigest()
    if digest != validation.PREDICTOR_V1_SHA256:
        _say("Stopped: predictor.py is not the version tagged predictor-v1.")
        return 1
    if any(item.source == "exgentic" for item in listed):
        revision = data / "external" / "exgentic-v2" / "REVISION"
        if revision.read_text(encoding="utf-8").strip() != validation.EXGENTIC_REVISION:
            _say(f"Stopped: {revision} is not the revision in docs/experiments/02-exgentic-tau2/protocol.md.")
            return 1
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ.setdefault(name, "1")

    ready, problems, records = _prepare(data / "external", listed, allow_locked=args.grade)
    for name, jobs in ready.items():
        if name in shared_jobs and jobs.count != shared_jobs[name]:
            problems[name] = f"{jobs.count} jobs are shared, not {shared_jobs[name]} as expected."
    if problems:
        # Before anything is graded, so that no cost or error is seen.
        print("Nothing was graded. These comparisons cannot be graded:")
        print("\n".join(f"  {name}: {why}" for name, why in problems.items()))
        print("\n".join(record_lines(listed, records, ready, problems)))
        return 1

    chosen = [ready[item.name] for item in listed]
    found = grade_seeds(chosen, play, judge, repetitions, args.workers)

    counts = {name: jobs.count for name, jobs in ready.items()}
    text = report(found, listed, counts, args.open)
    text += "\n" + "\n".join(record_lines(listed, records, ready, problems))
    complete = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "open_data": args.open,
        "seed": SEEDS[0],
        "repetitions": repetitions,
        "max_jobs": MAX_JOBS,
        "list_prices_checked_on": LIST_PRICES_CHECKED_ON,
        "sources": validation._sources(data / "external", listed),
        "code_sha256": code_sha256(predictor_v2.__file__, __file__, evaluate.__file__),
        "records": records,
        "comparisons": [{"name": i.name, "kind": i.kind, "jobs": counts[i.name]} for i in listed],
        "seeds": found,
    }
    # Saved before it is shown.
    name = "open-holdout-code" if args.open else "holdout"
    validation._save(data / "results", name, complete, text)
    print(text)
    return 0


def grade_seeds(jobs: list, player, judging, repetitions: int, workers: int) -> dict:
    """Play every comparison with every seed, using at most 4 processes, and judge."""
    tasks = [(one, seed, repetitions) for seed in SEEDS for one in jobs]
    workers = max(1, min(workers, 4))
    played = iter(evaluate.run_tasks(player, tasks, workers, validation._progress("Grading")))
    found = {}
    for seed in SEEDS:
        summaries = [summarise(next(played)) for _ in jobs]
        found[seed] = {"summaries": summaries, "judgement": judging(summaries)}
    return found


def code_sha256(*paths: str) -> dict[str, str]:
    return {Path(path).name: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in paths}


def _missing_files(external: Path, listed: list) -> dict[str, list[str]]:
    """Return the comparisons whose record files are not there, without reading them."""
    missing = {}
    for item in listed:
        if item.source == "tau2":
            paths = [external / "tau2" / name for name in (item.original, item.changed)]
            absent = [path.name for path in paths if not path.is_file()]
        else:
            folder = external / "exgentic-v2"
            absent = [] if list(folder.glob("*.parquet")) else ["Parquet files"]
            absent += [] if (folder / "REVISION").is_file() else ["REVISION"]
        if absent:
            missing[item.name] = absent
    return missing


def _prepare(external: Path, listed: list, *, allow_locked: bool) -> tuple[dict, dict, dict]:
    """Load and price every comparison.

    Return the gradable ones, why the others are not, and the counts of all.
    """
    comparisons, records = load(external, listed, allow_locked=allow_locked, domains=DOMAINS)
    ready, problems = {}, {}
    for comparison in comparisons:
        # The unmatched jobs of each side. load gives them only for Exgentic.
        first = {t.job_id for t in comparison.original}
        second = {t.job_id for t in comparison.changed}
        if first and second:
            record = records[comparison.name]
            record.setdefault("only_original", len(first - second))
            record.setdefault("only_changed", len(second - first))
        try:
            ready[comparison.name] = evaluate.prepare(
                comparison, LIST_PRICES, allow_locked=allow_locked
            )
        except evaluate.Ungradable as error:
            problems[comparison.name] = str(error)
    return ready, problems, records


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


if __name__ == "__main__":
    sys.exit(main())
