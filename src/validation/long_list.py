"""The long-list test of predictor v2 (docs/experiments/04-swe-bench/protocol.md): uv run python -m validation.long_list

--extract makes the small tables of token counts and --check reports on them;
both print counts only. --grade reads the locked records and grades them, once.
It makes no API calls and costs nothing.
"""

import argparse
import hashlib
import os
import sys
from collections import Counter
from datetime import datetime
from functools import partial
from pathlib import Path

from foresight import baseline, evaluate, list_prices, predictor, predictor_v2, trace
from foresight.importers import mini_swe
from foresight.list_prices import LIST_PRICES, LIST_PRICES_CHECKED_ON
from validation import __main__ as validation
from validation import holdout
from validation.comparisons import Listed

# Fixed in docs/experiments/04-swe-bench/protocol.md before any cost was seen. Do not change them.
ORIGINAL = "claude-4-5-opus-high"
CHANGED = (
    "claude-4-5-haiku-high", "claude-4-5-sonnet-high", "claude-4-6-opus", "deepseek-3-2-high",
    "gemini-3-flash-high", "gemini-3-pro-high", "glm-5-high", "gpt-5-2-high", "gpt-5-mini",
    "kimi-k2-5-high", "minimax-2-5-high",
)  # fmt: skip
MAX_JOBS = 100
FIXED = (50, 75, 150)
MIN_SHARED = 475
ACCURATE_PERCENT = 80  # Criterion 1: percent of repetitions within 10%...
ACCURATE_NEEDED = 8  # ...in at least this many comparisons.
HONEST_NEEDED = 9  # Criterion 2: the range holds the cost in 85%, in this many.
COUNT = 11
JOBS = 500  # Every version has one record for each job.

# The model name the records must give. The prices are in foresight/list_prices.py.
EXPECTED_MODELS = dict(
    zip(
        (ORIGINAL, *CHANGED),
        (
            "claude-opus-4-5-20251101", "claude-haiku-4-5-20251001", "claude-sonnet-4-5-20250929",
            "claude-opus-4-6", "deepseek/deepseek-v3.2", "gemini-3-flash-preview",
            "gemini-3-pro-preview", "z-ai/glm-5", "gpt-5.2-2025-12-11", "gpt-5-mini-2025-08-07",
            "moonshotai/kimi-k2.5", "minimax/minimax-m2.5",
        ),
    )
)  # fmt: skip

# Token problems that stop grading unless their exact count is listed here.
TOKEN_PROBLEMS = (*mini_swe.VIOLATIONS, "mismatched_jobs", "missing_response")
# {version: {name: count}}. Each entry must be explained in docs/experiments/04-swe-bench/protocol.md.
ACCEPTED: dict[str, dict[str, int]] = {
    "deepseek-3-2-high": {"reasoning_above_output": 6},
    "glm-5-high": {"reasoning_above_output": 817},
    "kimi-k2-5-high": {"reasoning_above_output": 399},
    "minimax-2-5-high": {"reasoning_above_output": 14},
    "gemini-3-flash-high": {"mismatched_jobs": 4},
    "gemini-3-pro-high": {"mismatched_jobs": 11},
}

# Set from the counts of --check, before grading. None refuses to grade.
# Changed version -> expected shared jobs.
SHARED_JOBS: dict[str, int] | None = dict.fromkeys(CHANGED, 500) | {
    "gemini-3-flash-high": 498,
    "gemini-3-pro-high": 491,
}

# Version 2 as tagged predictor-v2.
PREDICTOR_V2_SHA256 = "eabde45fabc8c8a6a53c749f7dcba93295f82c986708e1ec65db8a941fa3afc2"

METHODS = ("v2", "fixed 50", "fixed 75", "fixed 150", "normal", "v1", "simple", "average")
LABELS = {
    "v2": "v2, limit 100", "fixed 50": "v2, 50 jobs", "fixed 75": "v2, 75 jobs",
    "fixed 150": "v2, 150 jobs", "normal": "v2, normal limit", "v1": "version 1",
    "simple": "simple estimate", "average": "plain average",
}  # fmt: skip
player = partial(holdout.play, max_jobs=MAX_JOBS, fixed=FIXED, normal_limit=True)


def listed(version: str) -> Listed:
    return Listed(version, mini_swe.APP, "model", "mini-swe", ORIGINAL, version, (), 1, MIN_SHARED)


# --- Counts from the tables ---


def version_counts(table: dict) -> dict:
    """Counts of one version. No tokens and no costs."""
    entries = list(table.values())
    stored = sum(e["stored"] for e in entries)
    rejected = sum(e["rejected"] for e in entries)
    return {
        "jobs": len(entries),
        "jobs_without_requests": sum(not e["requests"] for e in entries),
        "exits": dict(sorted(Counter(e["exit_status"] for e in entries).items())),
        "stored_requests": stored,
        "reported_requests": sum(e["api_calls"] for e in entries),
        "rejected_answers": rejected,
        "rejected_share": rejected / (stored + rejected) if stored + rejected else 0.0,
        # Jobs whose own count differs from stored plus rejected, so a difference
        # that rejected answers explain is not a mismatch.
        "mismatched_jobs": sum(
            e["api_calls"] - e["stored"] != e["rejected"] for e in entries
        ),
        "failed_requests": sum(e["failed"] for e in entries),
        "missing_response": sum(e["missing_response"] for e in entries),
        **{name: sum(e[name] for e in entries) for name in mini_swe.MISSING},
        **{name: sum(e[name] for e in entries) for name in mini_swe.VIOLATIONS},
        "models": sorted({r[2] for e in entries for r in e["requests"]}),
    }


def shared_jobs(original: dict, changed: dict) -> tuple[list[str], int, int]:
    """Return the jobs with a request in both versions, and the jobs left out on each side."""
    first = {job for job, e in original.items() if e["requests"]}
    second = {job for job, e in changed.items() if e["requests"]}
    either = set(original) | set(changed)
    return sorted(first & second), len(either - first), len(either - second)


def settings_differences(original: dict, table: dict) -> dict[str, int]:
    """For each setting, how many jobs differ from the original's most common value."""
    differences = {}
    for name in mini_swe.SETTINGS:
        common = Counter(e["settings"][name] for e in original.values()).most_common(1)[0][0]
        differences[name] = sum(e["settings"][name] != common for e in table.values())
    return differences


def record_problems(tables: dict, jobs: int, accepted: dict) -> dict[str, str]:
    """Why the records of a version stop grading. Counts and names only."""
    problems = {}
    for version, table in tables.items():
        counts = version_counts(table)
        why = []
        if len(table) != jobs:
            why.append(f"the table has {len(table)} jobs, not {jobs}.")
        for name in TOKEN_PROBLEMS:
            if counts[name] and accepted.get(version, {}).get(name) != counts[name]:
                why.append(f"{name} {counts[name]} is not accepted.")
        if counts["models"] != [EXPECTED_MODELS[version]]:
            why.append(
                f"the records name {', '.join(counts['models']) or 'no model'}, not "
                f"{EXPECTED_MODELS[version]}."
            )
        if why:
            problems[version] = " ".join(why)
    return problems


def check_lines(tables: dict[str, dict], jobs_expected: int = JOBS) -> list[str]:
    """The report of --check. Counts only."""
    lines = []
    original = tables.get(ORIGINAL)
    for version in (ORIGINAL, *CHANGED):
        table = tables.get(version)
        if not table:
            lines.append(f"{version}: NO TABLE")
            continue
        counts = version_counts(table)
        unpriced = sorted(set(counts["models"]) - set(LIST_PRICES))
        wrong = "" if counts["jobs"] == jobs_expected else f" (NOT {jobs_expected} JOBS)"
        lines += [
            f"{version}: {counts['jobs']} jobs{wrong}, {counts['jobs_without_requests']} without "
            "requests",
            "  ended: " + ", ".join(f"{k} {v}" for k, v in counts["exits"].items()),
            f"  requests: stored {counts['stored_requests']}, reported "
            f"{counts['reported_requests']}, failed {counts['failed_requests']}; rejected answers "
            f"{counts['rejected_answers']} ({counts['rejected_share']:.2%} of requests); jobs "
            f"with mismatched counts {counts['mismatched_jobs']}; missing_response "
            f"{counts['missing_response']}",
            "  incomplete: " + ", ".join(f"{n} {counts[n]}" for n in mini_swe.MISSING),
            "  field violations: " + ", ".join(f"{n} {counts[n]}" for n in mini_swe.VIOLATIONS),
            f"  models: {', '.join(counts['models'])}",
        ]
        if counts["models"] != [EXPECTED_MODELS[version]]:
            lines.append(f"  NOT THE EXPECTED MODEL: {EXPECTED_MODELS[version]}")
        if unpriced:
            lines.append(f"  NO PRICE IS LISTED FOR: {', '.join(unpriced)}")
        if original:
            different = settings_differences(original, table)
            found = ", ".join(f"{k} in {v} jobs" for k, v in different.items() if v)
            lines.append(f"  settings differing from the original's: {found or 'none'}")
            if version != ORIGINAL:
                jobs, left_first, left_second = shared_jobs(original, table)
                enough = "" if len(jobs) >= MIN_SHARED else f" (FEWER THAN {MIN_SHARED})"
                lines.append(
                    f"  shared jobs {len(jobs)}{enough}; left out: {left_first} without a "
                    f"request in the original, {left_second} in this version"
                )
    return lines


# --- Grading ---


def prepare(tables: dict[str, dict], version: str, min_jobs: int) -> evaluate.Jobs:
    """Price one comparison. Raise evaluate.Ungradable with the reason, without figures."""
    original, changed = tables[ORIGINAL], tables[version]
    for name, table in ((ORIGINAL, original), (version, changed)):
        for problem in mini_swe.MISSING:
            count = sum(e[problem] for e in table.values())
            if count:
                raise evaluate.Ungradable(f"{count} request(s) of {name}: {problem}.")
    first = mini_swe.traces(original, ORIGINAL, allow_locked=True)
    second = mini_swe.traces(changed, version, allow_locked=True)
    old = sorted({c.model for t in first for c in t.calls})
    new = sorted({c.model for t in second for c in t.calls})
    if len(new) != 1:
        raise evaluate.Ungradable(f"{version} names several models or none: {', '.join(new)}.")
    comparison = evaluate.Comparison(
        name=version,
        app=mini_swe.APP,
        kind="model",
        original=tuple(first),
        changed=tuple(second),
        model_changes={model: new[0] for model in old},
        min_jobs=min_jobs,
    )
    return evaluate.prepare(comparison, LIST_PRICES, allow_locked=True)


def judge(summaries: list[dict]) -> dict:
    """Apply the three criteria of docs/experiments/04-swe-bench/protocol.md to the summaries of all comparisons."""

    def accurate(f: dict) -> bool:
        return 100 * f["close"] >= ACCURATE_PERCENT * f["repetitions"]

    def near(share: float, percent: int) -> bool:
        return bool(holdout._near(share, percent))

    main = [s["v2"] for s in summaries]
    count = len(summaries)
    errors = {m: sum(s[m]["error"] for s in summaries) / count for m in METHODS}
    unseen = {m: sum(s[m]["unseen_error"] for s in summaries) / count for m in METHODS}
    good = sum(accurate(f) for f in main)
    honest = sum(holdout._honest(f) for f in main)
    # Comparisons that meet a condition by more than 5 points.
    clearly_good = sum(
        accurate(f) and not near(f["close"] / f["repetitions"], ACCURATE_PERCENT) for f in main
    )
    clearly_honest = sum(
        holdout._honest(f)
        and not near(f["inside"] / f["repetitions"], holdout.COVERAGE_PERCENT)
        for f in main
    )
    met = {
        "1": good >= ACCURATE_NEEDED,
        "2": honest >= HONEST_NEEDED,
        "3": errors["v2"] < errors["simple"] - evaluate.ROUNDING,
    }
    # The criteria were written for 11 comparisons.
    passed = all(met.values()) if count == COUNT else None
    # The stopping rule is judged on the results with the normal limit.
    normal = [{"v2": s["normal"]} for s in summaries]
    successes = sum(s["v2"]["successes"] for s in normal)
    right = sum(s["v2"]["right"] for s in normal)
    others = sum(s["v2"]["repetitions"] for s in normal) - successes
    close = sum(s["v2"]["close"] for s in normal)
    rule = holdout._stopping_rule(
        normal,
        right / successes if successes else None,
        (close - right) / others if others else None,
    )
    # The same figures for the main run, for information. They change no claim.
    successes = sum(f["successes"] for f in main)
    right = sum(f["right"] for f in main)
    others = sum(f["repetitions"] for f in main) - successes
    close = sum(f["close"] for f in main)
    main_rule = holdout._stopping_rule(
        [{"v2": f} for f in main],
        right / successes if successes else None,
        (close - right) / others if others else None,
    )
    return {
        "comparisons": count,
        "passed": passed,
        "narrow": bool(passed)
        and (clearly_good < ACCURATE_NEEDED or clearly_honest < HONEST_NEEDED),
        "met": met,
        "accurate": good,
        "honest": honest,
        "clearly_good": clearly_good,
        "clearly_honest": clearly_honest,
        "smaller_than_simple": sum(
            s["v2"]["error"] < s["simple"]["error"] - evaluate.ROUNDING for s in summaries
        ),
        "errors": errors,
        "unseen_errors": unseen,
        "stopping_rule": rule,
        "main_run_rule": main_rule,
    }


# --- Report ---


def _criteria(verdict: dict) -> list[str]:
    word = {key: "met" if met else "NOT MET" for key, met in verdict["met"].items()}
    count, errors = verdict["comparisons"], verdict["errors"]
    unseen = verdict["unseen_errors"]
    return [
        f"1. Accuracy: {verdict['accurate']} of {count} comparisons are within 10% in 80% "
        f"(needs {ACCURATE_NEEDED} of {COUNT}), {verdict['clearly_good']} by more than 5 "
        f"points: {word['1']}",
        f"2. Honest range: {verdict['honest']} of {count} comparisons hold the cost in 85% "
        f"(needs {HONEST_NEEDED} of {COUNT}), {verdict['clearly_honest']} by more than 5 "
        f"points: {word['2']}",
        f"3. Improvement: average whole-list error {holdout._percent(errors['v2'])} (jobs not "
        f"run {holdout._percent(unseen['v2'])}), simple estimate "
        f"{holdout._percent(errors['simple'])} (jobs not run "
        f"{holdout._percent(unseen['simple'])}): {word['3']}",
    ]


def _verdict(verdict: dict) -> list[str]:
    """The verdict, and for a narrow pass what made it narrow."""
    if verdict["passed"] is None:
        return ["no verdict (not the 11 comparisons)"]
    if not verdict["passed"]:
        return ["FAIL"]
    if not verdict["narrow"]:
        return ["PASS"]
    count = verdict["comparisons"]
    lines = [
        f"PASS (narrow). Accuracy: {verdict['accurate']} of {count} comparisons met the "
        f"condition, {verdict['clearly_good']} of them by more than 5 points "
        f"({ACCURATE_NEEDED} needed for a clear pass). Range: {verdict['honest']} of {count} "
        f"met it, {verdict['clearly_honest']} by more than 5 points ({HONEST_NEEDED} needed)."
    ]
    if verdict["clearly_honest"] < HONEST_NEEDED:
        lines.append(
            "For the range, 'by more than 5 points' means above 90%, which is what a correct "
            "90% range achieves on average. A narrow result here is therefore expected even "
            "from a range that works as intended. It means that this test cannot clearly "
            "separate 90% from 85%, not that the range is faulty."
        )
        if verdict["clearly_good"] >= ACCURATE_NEEDED:
            lines.append("The accuracy criterion was met clearly.")
    return lines


def _just_below(pairs: list) -> list[str]:
    """For a FAIL: the comparisons that miss a threshold by 5 points or less."""
    lines = []
    for item, summary in pairs:
        f = summary["v2"]
        for label, count, percent in (
            ("within 10%", f["close"], ACCURATE_PERCENT),
            ("in range", f["inside"], holdout.COVERAGE_PERCENT),
        ):
            share = count / f["repetitions"]
            if 100 * count < percent * f["repetitions"] and holdout._near(share, percent):
                lines.append(
                    f"  {item.name}: {label} {holdout._percent(share)} (needs {percent}%)"
                )
    if not lines:
        return []
    return ["Below a threshold by 5 points or less (the result remains a FAIL):", *lines]


def _compared(errors: dict, unseen: dict, other: str) -> str:
    """Say which had the smaller average error, or that the difference is not clear."""
    difference = errors["v2"] - errors[other]
    not_run = (
        f" Not-run error: version 2 {holdout._percent(unseen['v2'])}, {LABELS[other]} "
        f"{holdout._percent(unseen[other])}."
    )
    if abs(difference) < holdout.NO_DIFFERENCE - evaluate.ROUNDING:
        return (
            f"Version 2 and {LABELS[other]}: no clear difference (less than 0.5 points)."
            + not_run
        )
    smaller = "version 2" if difference < 0 else LABELS[other]
    return (
        f"Version 2 and {LABELS[other]}: {smaller} had the smaller average error "
        f"({holdout._points(abs(difference)).lstrip('+')} apart)." + not_run
    )


def report(found: dict, names: list[str], counts: dict) -> str:
    """Return the report. found maps a seed to its summaries and judgement."""
    official = found[holdout.SEEDS[0]]
    verdict, errors = official["judgement"], official["judgement"]["errors"]
    pairs = [(listed(n), s) for n, s in zip(names, official["summaries"])]
    unseen = verdict["unseen_errors"]
    lines = [
        "Long-list test of predictor v2 (docs/experiments/04-swe-bench/protocol.md)",
        "Rejected answers (no token counts stored) are left out, for the sampled jobs and the",
        "actual cost alike: only recorded requests are counted.",
        "",
        "OVERALL RESULT: " + "\n".join(_verdict(verdict)),
        *_criteria(verdict),
        *(_just_below(pairs) if verdict["passed"] is False else []),
        f"Version 2 had the smaller error than the simple estimate in "
        f"{verdict['smaller_than_simple']} of {verdict['comparisons']} comparisons.",
        _compared(errors, unseen, "average"),
        _compared(errors, unseen, "v1"),
        "A pass would not show that the formula is better.",
        "",
        "Average errors over the comparisons (seed 0):",
        f"  {'method':<18}{'whole list':>12}{'not run':>10}",
        *[
            f"  {LABELS[m]:<18}{holdout._percent(errors[m]):>12}{holdout._percent(unseen[m]):>10}"
            for m in METHODS
        ],
        "",
        "The stopping rule, with the normal limit:",
        *holdout._rule_lines(
            verdict["stopping_rule"], [(item, {"v2": s["normal"]}) for item, s in pairs]
        ),
    ]
    for item, summary in pairs:
        f = summary["normal"]
        if f["successes"] and not holdout._reliable(f["right"], f["successes"]):
            lines.append(
                f"NOT RELIABLE: in {item.name}, only {f['right']} of {f['successes']} success "
                "reports were right (normal limit)."
            )
    if not verdict["stopping_rule"]["supported"]:
        lines.append(
            "Without a success report, version 2 runs about 400 of 500 jobs, so those predictions "
            "are expected to be close. This comparison could hardly support the rule, and "
            "'not supported' is not evidence that the rule fails."
        )
    lines += [
        "",
        "For information only, the same comparison for the main 100-job run. It cannot change "
        "the claim.",
        # Without the last line, which says whether the rule is supported.
        *holdout._rule_lines(
            verdict["main_run_rule"], [(item, {"v2": s["v2"]}) for item, s in pairs]
        )[:-1],
    ]
    lines += [
        "",
        "Each comparison (seed 0). error = whole list; within = share of repetitions within 10%;",
        "not-run = error for the jobs not run only; right = success reports within 10%;",
        "in range, above, below = the 90% range of the jobs not run; width = the median width",
        "of that range, as a share of the actual cost of the jobs not run.",
    ]
    for item, summary in pairs:
        lines += ["", f"{item.name} ({counts[item.name]} jobs)", holdout.TABLE_HEADER]
        lines += [holdout._table_row(LABELS[m], summary[m]) for m in METHODS]
        f = summary["v2"]
        unsure = [
            label
            for label, share, percent in (
                ("within 10%", f["close"] / f["repetitions"], ACCURATE_PERCENT),
                ("in range", f["inside"] / f["repetitions"], holdout.COVERAGE_PERCENT),
            )
            if holdout._near(share, percent)
        ]
        if unsure:
            lines.append(f"  Inconclusive (within 5 points of the threshold): {', '.join(unsure)}")
    lines += ["", "Other seeds (they do not change the result)"]
    for seed in holdout.SEEDS[1:]:
        verdict = found[seed]["judgement"]
        lines += [f"  Seed {seed}: " + "\n    ".join(_verdict(verdict))]
        lines += [f"  {line}" for line in _criteria(verdict)]
    lines += [
        "",
        "Limits",
        "- Only changes of model are tested, and only one coding agent.",
        "- Criterion 3 is easy.",
        "- The evidence is closer to one application than to 11 independent tests.",
        "- Rejected answers are left out, so recorded costs are too low.",
        "- The MiniMax M2.5 price is from an unofficial source.",
        "- The plain average uses version 2's sample, which is balanced across size groups.",
        "- Jobs were stopped at $3 as counted by the agent, or at 250 requests, so very",
        "  expensive jobs are cut off and the test is probably easier than real applications.",
        "- The comparisons share one original, the same jobs and mostly the same samples.",
        "- Each job was run once. The result concerns lists of about 500 jobs, not 1,000.",
        "- SWE-bench tasks were also part of the holdout test, with other agents.",
        "- List prices ignore the cheaper price of repeated text (caching).",
    ]
    return "\n".join(lines)


# --- Command ---


def main(
    argv: list[str] | None = None,
    *,
    data: Path = validation.PROJECT / "data",
    repetitions: int = holdout.REPETITIONS,
    expected: dict | None = None,
    min_jobs: int = MIN_SHARED,
    jobs: int = JOBS,
    accepted: dict | None = None,
) -> int:
    """The arguments after argv can be changed by the tests only."""
    parser = argparse.ArgumentParser(prog="validation.long_list", description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--extract", action="store_true", help="make the tables, print counts")
    group.add_argument("--check", action="store_true", help="print counts from the tables")
    group.add_argument("--grade", action="store_true", help="grade the locked records, once")
    parser.add_argument("--workers", type=int, default=4, help="at most 4")
    args = parser.parse_args(argv)
    expected = SHARED_JOBS if expected is None else expected
    accepted = ACCEPTED if accepted is None else accepted
    raw, folder = data / "external" / "mini-swe", data / "external" / "mini-swe-tokens"
    versions = (ORIGINAL, *CHANGED)

    if args.grade:
        refusal = None
        if list((data / "results").glob("long-list-*")):
            refusal = "a long-list result already exists. The records can be graded only once."
        elif expected is None or set(expected) != set(CHANGED):
            refusal = "SHARED_JOBS is not set for the 11 comparisons."
        elif _sha256(predictor.__file__) != validation.PREDICTOR_V1_SHA256:
            refusal = "predictor.py is not the version tagged predictor-v1."
        elif _sha256(predictor_v2.__file__) != PREDICTOR_V2_SHA256:
            refusal = "predictor_v2.py is not the version tagged predictor-v2."
        elif absent := [v for v in versions if not (folder / f"{v}.json").is_file()]:
            refusal = f"there is no table for {', '.join(absent)}. Run --extract."
        if refusal:
            _say(f"Stopped: {refusal}")
            return 1
    if args.extract:
        for version in versions:
            done = mini_swe.extract_version(raw / version, folder, args.workers)
            print(f"{version}: {done}")
    tables = {
        v: mini_swe.load_table(folder, v) for v in versions if (folder / f"{v}.json").is_file()
    }
    if not args.grade:
        print("\n".join(check_lines(tables, jobs)))
        return 0 if len(tables) == len(versions) else 1

    ready, problems = {}, record_problems(tables, jobs, accepted)
    # Nothing is priced if the records of any version already stop the grading.
    for version in () if problems else CHANGED:
        try:
            ready[version] = prepare(tables, version, min_jobs)
            if ready[version].count != expected[version]:
                problems[version] = (
                    f"{ready[version].count} jobs are shared, not {expected[version]} as expected."
                )
        except evaluate.Ungradable as error:
            problems[version] = str(error)
    if problems:
        # Before anything is graded, so that no cost or error is seen.
        print("Nothing was graded. These comparisons cannot be graded:")
        print("\n".join(f"  {name}: {why}" for name, why in problems.items()))
        print("\n".join(check_lines(tables, jobs)))
        return 1

    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ.setdefault(name, "1")
    names = list(CHANGED)
    found = holdout.grade_seeds(
        [ready[n] for n in names], player, judge, repetitions, args.workers
    )
    counts = {name: ready[name].count for name in names}
    text = report(found, names, counts)
    text += "\n\nRecords (counts)\n" + "\n".join(check_lines(tables, jobs))
    complete = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "seed": holdout.SEEDS[0],
        "repetitions": repetitions,
        "max_jobs": MAX_JOBS,
        "rejected_answers": "recorded requests only",
        "list_prices_checked_on": LIST_PRICES_CHECKED_ON,
        # The tables hold the SHA-256 of every raw file.
        "tables_sha256": {v: _sha256(folder / f"{v}.json") for v in versions},
        "accepted_token_problems": accepted,
        "code_sha256": holdout.code_sha256(
            predictor_v2.__file__, __file__, holdout.__file__, evaluate.__file__, mini_swe.__file__,
            list_prices.__file__, baseline.__file__, trace.__file__, predictor.__file__,
        ),  # fmt: skip
        "records": {v: version_counts(t) for v, t in tables.items()},
        "comparisons": counts,
        "seeds": found,
    }
    validation._save(data / "results", "long-list", complete, text)  # Saved before it is shown.
    print(text)
    return 0


def _sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


if __name__ == "__main__":
    sys.exit(main())
