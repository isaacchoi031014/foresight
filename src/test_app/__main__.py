"""Runs the jobs of one test application and shows what each one cost.

Examples:
    uv run python -m test_app --version original --jobs single-01 --experiment live-check
    uv run python -m test_app --app pipeline --version original --jobs pipeline-01 \
        --experiment live-check

The --app option chooses single_turn (the default), pipeline, chatbot or agent.
Without --paid, only saved answers are used and nothing is charged.
"""

import argparse
import sys

import anthropic

from foresight.ledger import DEFAULT_PATH, BudgetExceeded, Ledger
from foresight.prices import format_dollars, from_dollars
from foresight.recorder import CostAboveReservation, PaidCallsDisabled, Recorder, UncertainCost
from test_app import agent, chatbot, pipeline, single_turn
from test_app.common import INCOMPLETE
from test_app.versions import VERSIONS

APPS = {app.APP_TYPE: app for app in (single_turn, pipeline, chatbot, agent)}

# Errors that stop the run. Anything already saved stays saved.
STOPPING_ERRORS = (
    PaidCallsDisabled,
    BudgetExceeded,
    UncertainCost,
    CostAboveReservation,
    anthropic.AnthropicError,
)

# Labels for common reasons that an answer is not complete.
FLAGS = {
    "max_tokens": "CUT OFF",
    "model_context_window_exceeded": "CUT OFF",
    "refusal": "REFUSED",
}


def main(
    argv: list[str] | None = None,
    *,
    ledger: Ledger | None = None,
    client: anthropic.Anthropic | None = None,
) -> int:
    """Run the chosen jobs. Return 0 on success and 1 if the run stopped early.

    The ledger and client settings are for tests only.
    """
    args = _parse_arguments(argv)

    jobs = APPS[args.app].load_jobs()
    if args.jobs:
        by_id = {job.job_id: job for job in jobs}
        unknown = [job_id for job_id in args.jobs if job_id not in by_id]
        if unknown:
            print(f"Unknown job id: {', '.join(unknown)}", file=sys.stderr)
            return 1
        # dict.fromkeys removes repeated ids but keeps their order.
        jobs = [by_id[job_id] for job_id in dict.fromkeys(args.jobs)]

    own_ledger = ledger is None
    if own_ledger:
        if not args.paid and not DEFAULT_PATH.exists():
            print(
                "There are no saved answers yet. Add --paid and --approved-dollars "
                "to make paid calls.",
                file=sys.stderr,
            )
            return 1
        ledger = Ledger(DEFAULT_PATH)

    try:
        return _run_jobs(jobs, args, ledger, client)
    finally:
        if own_ledger:
            ledger.close()


def _parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m test_app", description=__doc__.split("\n")[0])
    parser.add_argument("--app", choices=APPS, default=single_turn.APP_TYPE)
    parser.add_argument("--version", required=True, choices=VERSIONS)
    parser.add_argument("--jobs", nargs="+", help="job ids to run (default: all)")
    parser.add_argument("--experiment", required=True, help="name the spending is recorded under")
    parser.add_argument("--paid", action="store_true", help="allow calls that cost money")
    parser.add_argument(
        "--approved-dollars", help="most the whole experiment may spend (needed with --paid)"
    )
    repeat = parser.add_mutually_exclusive_group()
    repeat.add_argument("--run-number", type=int, help="use a new number to repeat (default: 1)")
    repeat.add_argument(
        "--fresh",
        action="store_true",
        help="run the app again for new answers instead of using saved ones (needs --paid)",
    )
    args = parser.parse_args(argv)
    if args.fresh and not args.paid:
        parser.error("--fresh asks Claude for new answers, so it needs --paid.")
    if args.paid:
        if args.approved_dollars is None:
            parser.error("--paid needs --approved-dollars.")
        try:
            valid = from_dollars(args.approved_dollars) > 0
        except (ArithmeticError, ValueError):
            valid = False
        if not valid:
            parser.error("--approved-dollars must be a positive number, such as 0.10.")
    return args


def _run_jobs(
    jobs: (
        list[single_turn.Job] | list[pipeline.Job] | list[chatbot.Job] | list[agent.Job]
    ),
    args: argparse.Namespace,
    ledger: Ledger,
    client: anthropic.Anthropic | None,
) -> int:
    app = APPS[args.app]
    run_number = 1 if args.run_number is None else args.run_number
    if args.fresh:
        run_number = 1 + max(
            ledger.last_run_number(app_type=app.APP_TYPE, job_id=job.job_id)
            for job in jobs
        )
    print(f"Run number: {run_number}")
    total = finished = flagged = 0
    stopped_by = current_job = None
    used_before = ledger.amount_used(args.experiment)
    print(f"Already used by {args.experiment!r}: {format_dollars(used_before)}")
    try:
        recorder = Recorder(
            ledger,
            experiment=args.experiment,
            allow_paid_calls=args.paid,
            approved_dollars=args.approved_dollars,
            client=client,
        )
        for job in jobs:
            current_job = job.job_id
            answer, job_run = app.run(
                job, version=VERSIONS[args.version], recorder=recorder, run_number=run_number
            )
            flags = [
                FLAGS.get(reason, f"ENDED EARLY ({reason})")
                for reason in job_run.finish_reasons
                # "tool_use" is a normal middle step of an agent job.
                if reason not in ("end_turn", "tool_use")
            ]
            if job_run.unresolved_attempts:
                flags.append(
                    f"{job_run.unresolved_attempts} earlier attempt(s) may also have been charged"
                )
            line = (
                f"{job.job_id}  input {job_run.input_tokens}  output {job_run.output_tokens}"
                f"  cost {format_dollars(job_run.cost)}"
            )
            print("  ".join([line, *flags, *job_run.notes]))
            if len(jobs) == 1:
                print(f"\n{app.describe(job, answer)}\n")
            total += job_run.cost
            finished += 1
            # Drift is only a warning, but an incomplete job is flagged.
            flagged += bool(flags) or INCOMPLETE in job_run.notes
    except STOPPING_ERRORS as error:
        stopped_by = error
    except TypeError as error:
        # The Anthropic library reports a missing API key as a TypeError.
        if "authentication method" not in str(error):
            raise
        stopped_by = anthropic.AnthropicError("No API key found. Set ANTHROPIC_API_KEY.")

    print(f"Total for {finished} of {len(jobs)} jobs: {format_dollars(total)}")
    print(f"Flagged jobs: {flagged}")
    used_now = ledger.amount_used(args.experiment) - used_before
    print(f"Spent or held by this command: {format_dollars(used_now)}")
    if stopped_by is None:
        return 0

    where = f" at job {current_job}" if current_job else ""
    print(f"Run stopped{where}: {type(stopped_by).__name__}: {stopped_by}", file=sys.stderr)
    if isinstance(stopped_by, (UncertainCost, CostAboveReservation)):
        print("Find the cause before running this again; it could cost more.", file=sys.stderr)
    else:
        print(
            "Finished jobs are saved. Running the same command again continues from there."
            if not args.fresh
            else f"Finished jobs are saved. To continue, replace --fresh with "
            f"--run-number {run_number}.",
            file=sys.stderr,
        )
    if isinstance(stopped_by, PaidCallsDisabled):
        print("New answers also need --paid and --approved-dollars.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
