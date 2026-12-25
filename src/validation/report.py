"""Writes the results of the validation as plain text."""

from foresight import evaluate
from foresight.evaluate import (
    APPROXIMATE_RANGE_SIZES,
    MAIN_SIZE,
    METHODS,
    ComparisonResult,
    Overall,
    failure_cases,
    meets_accuracy,
    meets_both,
    meets_coverage,
)
from foresight.prices import format_dollars

LABELS = {
    "foresight": "Foresight",
    "simple": "simple estimate",
    "random": "random sampling",
    "ungrouped": "no size groups",
}

# Counts from the records that the report shows for each side.
RECORD_COUNTS = {
    "successful_requests_without_tokens": "successful requests without tokens",
    "unmeasured_usage": "requests with unmeasured usage",
    "zero_input_calls": "zero-input requests",
    "zero_output_calls": "zero-output requests",
    "sessions_without_calls": "sessions without requests",
    "sessions_without_total": "sessions without a total",
    "total_tokens_differ": "sessions whose total differs",
    "other_model_calls": "requests to another model",
    "no_task_key": "sessions with no task key",
    "repeated_tasks": "repeated tasks",
}


def official_report(
    results: list[ComparisonResult],
    overall: Overall,
    records: dict[str, dict],
    *,
    seed: int,
    repetitions: int,
    leave_one_out: evaluate.LeaveOneOut | None,
    other_seeds: dict[int, tuple[list[ComparisonResult], Overall]],
) -> str:
    """Return the whole report."""
    lines = [
        *_overall(overall, seed, repetitions),
        *_table(results),
        *_failures(results),
        *_sizes(results),
        *_ranges(results),
        *_repeated_runs(results),
        *_job_ratios(results),
        *_records(results, records),
        *_checks(overall, leave_one_out, other_seeds),
    ]
    return "\n".join(lines)


def _overall(overall: Overall, seed: int, repetitions: int) -> list[str]:
    title = "Validation on independent data (docs/experiments/02-exgentic-tau2/protocol.md)"
    lines = [title, f"{repetitions} repetitions, seed {seed}."]
    if seed != evaluate.SEED or repetitions != evaluate.REPETITIONS:
        lines.append("NOT THE OFFICIAL RESULT: the official one uses 1,000 repetitions and seed 0.")
    if overall.passed is None:
        return [*lines, *_no_result(overall)]
    errors = _errors(overall.errors)
    lines += [
        "",
        f"OVERALL RESULT: {'PASS' if overall.passed else 'FAIL'}",
        f"1. Accuracy and honest range: {overall.met} of {evaluate.COMPARISONS} comparisons meet "
        f"both conditions (needs {evaluate.COMPARISONS_NEEDED}): "
        f"{'met' if overall.enough_met else 'NOT MET'}",
        "2. Improvement: average error, comparisons weighted equally (Foresight's must be smaller "
        f"than the simple estimate's and random sampling's): "
        f"{'met' if overall.improved else 'NOT MET'}",
        f"   {errors}",
        f"Foresight's error was smaller than the simple estimate's in "
        f"{overall.smaller_than_simple} of {evaluate.COMPARISONS} comparisons.",
    ]
    lines += _kinds(overall)
    lines += [f"LIMIT ON CLAIMS: {claim}" for claim in overall.claims]
    lines.append("A share within about 5 points of a threshold is inconclusive.")
    return lines


def _no_result(overall: Overall) -> list[str]:
    lines = ["", "OVERALL RESULT: NONE", *[f"  {r}" for r in overall.reasons]]
    if overall.graded:
        lines += [
            "",
            f"The figures below cover only the {overall.graded} comparison(s) that could be "
            "graded. They decide nothing.",
            f"Both conditions are met by {overall.met} of these {overall.graded}.",
            f"Average errors: {_errors(overall.errors)}",
            *_kinds(overall),
        ]
    return [*lines, *[f"LIMIT ON CLAIMS: {claim}" for claim in overall.claims]]


def _kinds(overall: Overall) -> list[str]:
    """Model changes and agent changes, shown separately."""
    return [
        f"{kind.capitalize()} changes: {figures['met']} of {figures['count']} meet both. "
        f"Average errors: {_errors(figures['errors'])}"
        for kind, figures in overall.by_kind.items()
        if figures["count"]
    ]


def _errors(errors: dict[str, float]) -> str:
    return ", ".join(f"{LABELS[m]} {errors[m]:.2%}" for m in METHODS)


def _table(results: list[ComparisonResult]) -> list[str]:
    row = "{:<34}{:>5}{:>9}{:>10}{:>6}{:>11}{:>9}{:>9}{:>9}"
    lines = [
        "",
        f"Each comparison, {MAIN_SIZE} sampled jobs (errors are averages)",
        row.format(
            "comparison", "jobs", "within10", "in range", "both", "Foresight", "simple",
            "random", "ungroup",
        ),
    ]
    for result in results:
        main = result.main
        if main is None:
            why = result.problem or result.sizes[MAIN_SIZE].problem
            lines.append(f"{result.name:<34}CANNOT BE GRADED: {why}")
            continue
        lines.append(
            row.format(
                result.name,
                result.jobs,
                f"{main.methods['foresight'].share_close:.1%}",
                _percent(main.coverage),
                "met" if meets_both(main) else "NO",
                *[f"{main.methods[m].error:.2%}" for m in METHODS],
            )
        )
    return lines


def _failures(results: list[ComparisonResult]) -> list[str]:
    cases = failure_cases(results)
    lines = ["", f"Failure cases (a condition missed): {len(cases)}"]
    for name, why in cases.items():
        lines += [f"  {name}", *[f"    {sentence}" for sentence in why]]
    return lines


def _sizes(results: list[ComparisonResult]) -> list[str]:
    graded = [r for r in results if r.problem is None]
    sizes = sorted({size for r in graded for size in r.sizes})
    row = "    {:<17}{:>9}{:>9}{:>10}{:>14}"
    lines = [
        "",
        "All methods at every sample size. Sample cost is the average cost of running the sample.",
        "Each method is graded on the jobs it did not sample.",
    ]
    for size in sizes:
        label = "approximate range" if size in APPROXIMATE_RANGE_SIZES else "90% range"
        lines += ["", f"{size} sampled jobs"]
        complete = []
        for result in graded:
            found = result.sizes[size]
            if found.problem:
                lines.append(f"  {result.name}: not available, {found.problem}")
                continue
            complete.append(found)
            lines += [
                f"  {result.name}: {label} held the actual cost in {_percent(found.coverage)}",
                row.format("method", "error", "median", "within10", "sample cost"),
                *_method_rows(row, found.methods),
            ]
        if complete:
            lines.append(f"  Average over {len(complete)} comparisons:")
            for method in METHODS:
                scores = [r.methods[method] for r in complete]
                lines.append(
                    f"    {LABELS[method]:<17}error {_mean(s.error for s in scores):.2%}, within "
                    f"10% {_mean(s.share_close for s in scores):.1%}, sample cost "
                    f"{format_dollars(round(_mean(s.sample_cost for s in scores)))}"
                )
    return lines


def _method_rows(row: str, methods: dict) -> list[str]:
    return [
        row.format(
            LABELS[m],
            f"{methods[m].error:.2%}",
            f"{methods[m].median_error:.2%}",
            f"{methods[m].share_close:.1%}",
            format_dollars(round(methods[m].sample_cost)),
        )
        for m in METHODS
    ]


def _ranges(results: list[ComparisonResult]) -> list[str]:
    lines = ["", f"Foresight's range with {MAIN_SIZE} samples (width as a share of the actual cost)"]
    for result in results:
        main = result.main
        if main and main.coverage is not None:
            lines.append(
                f"  {result.name}: width median {main.width_median:.1%}, 95th percentile "
                f"{main.width_p95:.1%}; actual above {main.above:.1%}, below {main.below:.1%}"
            )
    return lines


def _repeated_runs(results: list[ComparisonResult]) -> list[str]:
    repeated = [r for r in results if r.main and r.main.perfect]
    if not repeated:
        return []
    lines = [
        "",
        f"Comparisons with repeated runs, {MAIN_SIZE} samples (none of this decides anything)",
        "Perfect knowledge: a prediction that already knows the average cost of each unseen job.",
    ]
    for result in repeated:
        main = result.main
        mean = main.mean_methods["foresight"]
        lines += [
            f"  {result.name}",
            f"    Perfect knowledge: error {main.perfect.error:.2%}, within 10% "
            f"{main.perfect.share_close:.1%}",
            f"    Against the average of the runs: Foresight error {mean.error:.2%}, within 10% "
            f"{mean.share_close:.1%}, range held it {_percent(main.mean_coverage)}",
            "      "
            + ", ".join(f"{LABELS[m]} error {main.mean_methods[m].error:.2%}" for m in METHODS),
        ]
        if result.pairings:
            lines.append("    Whole trials paired (original/changed: within10, in range, ratio)")
            lines += [
                f"      {p.original_run}/{p.changed_run}: "
                f"{p.result.methods['foresight'].share_close:.1%}, {_percent(p.result.coverage)}, "
                f"{p.cost_ratio:.3f}"
                for p in result.pairings
            ]
    return lines


def _job_ratios(results: list[ComparisonResult]) -> list[str]:
    lines = ["", "Largest cost ratios of single jobs (changed / original, runs averaged)"]
    for result in results:
        if result.problem is None:
            top = ", ".join(f"{job} {ratio:.2f}" for job, ratio in result.largest_ratios)
            lines.append(f"  {result.name}: {top} (middle job {result.median_ratio:.2f})")
    return lines


def _records(results: list[ComparisonResult], records: dict[str, dict]) -> list[str]:
    lines = ["", "Records: runs that ended early, failed requests and unmatched jobs"]
    for result in results:
        graded = f"{result.jobs} jobs, {result.runs} run(s) each"
        lines.append(f"  {result.name}: {'cannot be graded' if result.problem else graded}")
        record = records.get(result.name, {})
        for side in ("original", "changed"):
            if side not in record:
                continue
            found = record[side]
            early = ", ".join(f"{k} {v}" for k, v in found["ended_early"].items()) or "none"
            failed = found.get("failed_requests", "not recorded")
            lines.append(f"    {side}: ended early: {early}; failed requests: {failed}")
            counts = [
                f"{label} {found[key]}" for key, label in RECORD_COUNTS.items() if key in found
            ]
            lines.append(f"      {'; '.join(counts)}")
        if "only_original" in record:
            lines.append(
                f"    unmatched: {record['only_original']} only in the original, "
                f"{record['only_changed']} only in the changed version"
            )
    return lines


def _checks(overall, leave_one_out, other_seeds) -> list[str]:
    lines = ["", "Leave-one-out check"]
    if leave_one_out is None:
        lines.append("  Not run.")
    elif leave_one_out.passed is None:
        lines.append("  Not run, because there is no overall result.")
    else:
        lines += [
            f"  Each of {leave_one_out.removals} jobs was removed in turn. Comparisons meeting "
            f"both conditions: {leave_one_out.met_lowest} to {leave_one_out.met_highest}.",
            f"  Removals that change the overall result: {len(leave_one_out.changed_by)}"
            + (" (THE RESULT IS FRAGILE)" if leave_one_out.fragile else ""),
            *[f"    {job}" for job in leave_one_out.changed_by],
            "  Removing a job also redraws the random samples, so 'fragile' can partly be chance.",
        ]
        if leave_one_out.not_judged_without:
            lines.append(f"  Not judged without: {', '.join(leave_one_out.not_judged_without)}")
    lines += ["", "Other seeds (they do not change the official result)"]
    if not other_seeds:
        lines.append("  Not run.")
    for seed, (results, other) in other_seeds.items():
        verdict = {True: "PASS", False: "FAIL", None: "NONE"}[other.passed]
        if other.passed is None:
            lines.append(f"  Seed {seed}: {verdict}")
        else:
            lines.append(f"  Seed {seed}: {verdict}, {other.met} comparisons meet both conditions")
            lines.append(f"    {_errors(other.errors)}")
        lines += [
            f"    {r.name}: within10 {r.main.methods['foresight'].share_close:.1%}"
            f"{'' if meets_accuracy(r.main) else ' (NO)'}, in range {_percent(r.main.coverage)}"
            f"{'' if meets_coverage(r.main) else ' (NO)'}"
            for r in results
            if r.main
        ]
    return lines


def stress_report(results, *, seed: int, repetitions: int, list_repetitions: int) -> str:
    """Show the stress tests as plain text."""
    lines = [
        "Stress tests (not pass criteria)",
        f"Seed {seed}. Errors and shares: {MAIN_SIZE} sampled jobs, {repetitions} repetitions.",
        f"'Needed' is the smallest of 10 to 300 sampled jobs that is within 10% in 80% of "
        f"{list_repetitions} simulated lists of 1,000 jobs. Fewer repetitions than the main test "
        "are used to save time, so it is approximate; it is reported only. The lists are copies "
        "of at most 114 real jobs. 'Needed' checks only the 10% condition: the 90% range may "
        "still be unreliable at that size.",
    ]
    row = "  {:<42}{:>10}{:>9}{:>9}{:>9}{:>9}{:>15}"
    case = None
    for found in results:
        if found.case != case:
            case = found.case
            lines += [
                "",
                case,
                row.format(
                    "situation", "Foresight", "within10", "in range", "simple", "random", "needed"
                ),
            ]
        result = found.result
        if result.problem:
            lines.append(f"  {found.situation}: {result.problem}")
            continue
        lines.append(
            row.format(
                found.situation,
                f"{result.methods['foresight'].error:.2%}",
                f"{result.methods['foresight'].share_close:.1%}",
                _percent(result.coverage),
                f"{result.methods['simple'].error:.2%}",
                f"{result.methods['random'].error:.2%}",
                found.needed or "more than 300",
            )
        )
    return "\n".join(lines)


def check_report(comparisons, ready, problems, records) -> str:
    """Show what was loaded. Counts only: no tokens, costs or errors."""
    lines = ["Check of the records (counts only)"]
    for comparison in comparisons:
        name = comparison.name
        record = records[name]
        if name in problems:
            lines.append(f"{name}: CANNOT BE GRADED: {problems[name]}")
        else:
            jobs = ready[name]
            lines.append(f"{name}: complete, {jobs.count} jobs, {jobs.runs} run(s) each")
        for side in ("original", "changed"):
            if side in record:
                lines.append(f"  {side}: " + ", ".join(f"{k}={v}" for k, v in record[side].items()))
        if "only_original" in record:
            lines.append(
                f"  unmatched: only original {record['only_original']}, "
                f"only changed {record['only_changed']}"
            )
    lines.append(f"Complete: {len(ready)} of {len(comparisons)}")
    return "\n".join(lines)


def _percent(share: float | None) -> str:
    return "none" if share is None else f"{share:.1%}"


def _mean(values) -> float:
    values = list(values)
    return sum(values) / len(values)
