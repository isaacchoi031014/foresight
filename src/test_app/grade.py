"""Grades Foresight, using saved answers only.

Examples:
    uv run python -m test_app.grade
    uv run python -m test_app.grade --version combined-change

Without --version, the no-change control and all six changed versions are graded,
which gives the overall result. Nothing is ever charged. Counting tokens for the
simple estimate is free, but needs an API key the first time.
"""

import argparse
import os
import sys
import time

import anthropic

from foresight.grader import (
    CHANGED_VERSIONS,
    DEFAULT_SEED,
    Grade,
    JobResult,
    format_overall,
    format_report,
    format_sensitivity,
    grade_versions,
    judge_overall,
    leave_one_out,
)
from foresight.ledger import DEFAULT_PATH, Ledger
from foresight.predictor import JobEstimate
from foresight.recorder import PaidCallsDisabled, Recorder
from test_app.__main__ import APPS
from test_app.common import DRIFT, flag_reasons
from test_app.estimate import CountTokens, EstimateError, TokenCounter, estimate
from test_app.versions import VERSIONS

ALL = "all"
CONTROL = "original"  # The no-change control.


def main(
    argv: list[str] | None = None,
    *,
    ledger: Ledger | None = None,
    count_tokens: CountTokens | None = None,
    workers: int | None = None,
) -> int:
    """Print the grade. Return 1 if what was asked for cannot be judged.

    A FAIL is a result, so it returns 0. The ledger, count_tokens and workers
    settings are for tests only.
    """
    parser = argparse.ArgumentParser(
        prog="python -m test_app.grade", description=__doc__.split("\n")[0]
    )
    parser.add_argument("--version", default=ALL, choices=[ALL, *VERSIONS])
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help="choose other random samples"
    )
    parser.add_argument(
        "--skip-leave-one-out", action="store_true", help="skip the slower check of single jobs"
    )
    args = parser.parse_args(argv)
    if args.seed < 0:
        parser.error("--seed cannot be negative.")
    names = [CONTROL, *CHANGED_VERSIONS] if args.version == ALL else [args.version]
    workers = workers or os.cpu_count() or 1

    started = time.perf_counter()
    own_ledger = ledger is None
    if own_ledger:
        if not DEFAULT_PATH.exists():
            print("There are no saved answers yet.", file=sys.stderr)
            return 1
        ledger = Ledger(DEFAULT_PATH)
    own_counter = count_tokens is None
    if own_counter:
        count_tokens = TokenCounter()
    try:
        results = _collect(names, ledger, count_tokens)
        extra_runs = _extra_runs(ledger)
    finally:
        if own_ledger:
            ledger.close()
        if own_counter:
            count_tokens.close()
    if results is None:
        return 1

    try:
        grades = grade_versions(results, seed=args.seed, workers=workers)
    except ValueError as error:
        print(f"Cannot grade: {error}", file=sys.stderr)
        return 1
    judged = _print_report(args.version, grades)
    if extra_runs:
        print(
            "\nExtra runs (a run number above 1, on some version) are saved for these jobs. "
            "They were not used; only run 1 is graded."
        )
        for job in extra_runs:
            print(f"  {job}")

    checked = {name: rows for name, rows in results.items() if name != CONTROL}
    if checked and judged and not args.skip_leave_one_out:
        sensitivity = leave_one_out(checked, seed=args.seed, workers=workers)
        print(f"\n{format_sensitivity(sensitivity)}")
    print(f"\nGrading took {time.perf_counter() - started:.0f} seconds.")
    return 0 if judged else 1


def _print_report(asked: str, grades: dict[str, Grade]) -> bool:
    """Print the grades. Say whether what was asked for could be judged."""
    control = grades.get(CONTROL)
    if control and not control.no_change:
        print("The no-change control changed a request, so something is wrong.", file=sys.stderr)
        return False
    if control and (control.no_change.predicted_change or control.no_change.actual_change):
        # For example, a price was edited after the answers were saved.
        print(
            "The no-change control did not predict a change of exactly $0, so something is wrong.",
            file=sys.stderr,
        )
        return False
    if asked != ALL:
        print(format_report(grades[asked], asked))
        return asked == CONTROL or grades[asked].passed is not None

    changed = {name: grades[name] for name in CHANGED_VERSIONS}
    print(format_overall(changed))
    if control and control.seed != DEFAULT_SEED:
        print(f"Only seed {DEFAULT_SEED} decides the result. This is seed {control.seed}.")
    for name, grade in grades.items():
        print(f"\n{'=' * 72}\n")
        # The original's flags are the same for every version, so show them once.
        print(format_report(grade, name, show_original_flags=name == CONTROL))
    scores = {name: grade.main_scores for name, grade in changed.items()}
    return judge_overall(scores).passed is not None


def _collect(
    names: list[str], ledger: Ledger, count_tokens: CountTokens
) -> dict[str, list[JobResult]] | None:
    """Return every job's results on each version, or None after saying why not."""
    # Paid calls are off, so only saved answers can be used.
    recorder = Recorder(ledger, experiment="grade")

    # First check that every job is recorded, on the original and on each version.
    runs = []
    missing = []
    needed = list(dict.fromkeys(["original", *names]))
    for app in APPS.values():
        for job in app.load_jobs():
            job_runs = {}
            for name in needed:
                try:
                    _, job_runs[name] = app.run(job, version=VERSIONS[name], recorder=recorder)
                except PaidCallsDisabled:
                    missing.append(f"{job.job_id} on {name}")
            runs.append((app, job, job_runs))
    if missing:
        print(f"Cannot grade: {len(missing)} job run(s) are not recorded yet.", file=sys.stderr)
        for item in missing:
            print(f"  {item}", file=sys.stderr)
        return None

    results = {name: [] for name in names}
    for name in names:
        for app, job, job_runs in runs:
            try:
                simple = estimate(app, job, VERSIONS[name], recorder, count_tokens)
            except EstimateError as error:
                print(f"Cannot estimate {job.job_id} on {name}: {error}", file=sys.stderr)
                return None
            except (anthropic.AnthropicError, TypeError) as error:
                # The library reports a missing API key as a TypeError.
                if isinstance(error, TypeError) and "authentication method" not in str(error):
                    raise
                print(f"Token counting failed at {job.job_id} on {name}: {error}", file=sys.stderr)
                return None
            original, changed = job_runs["original"], job_runs[name]
            results[name].append(
                JobResult(
                    JobEstimate(
                        app.APP_TYPE, job.job_id, original.cost, simple.cost, simple.unchanged
                    ),
                    changed.cost,
                    original_flags=tuple(flag_reasons(original)),
                    flags=tuple(flag_reasons(changed)),
                    drifted=any(note.startswith(DRIFT) for note in changed.notes),
                )
            )
    return results


def _extra_runs(ledger: Ledger) -> list[str]:
    """Return the jobs that have saved runs beyond the first."""
    return [
        f"{app.APP_TYPE}/{job.job_id}"
        for app in APPS.values()
        for job in app.load_jobs()
        if ledger.last_run_number(app_type=app.APP_TYPE, job_id=job.job_id) > 1
    ]


if __name__ == "__main__":
    sys.exit(main())
