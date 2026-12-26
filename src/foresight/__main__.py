"""Shows spending, runs an external application, or predicts its cost.

    uv run python -m foresight
    uv run python -m foresight run --config FILE --version NAME
    uv run python -m foresight rehearse --config FILE --version NAME ...
    uv run python -m foresight predict --config FILE --original NAME --changed NAME
    uv run python -m foresight check --config FILE --original NAME --changed NAME
    uv run python -m foresight check --config FILE --base COMMIT --head COMMIT
"""

import argparse
import json
import signal
import sqlite3
import sys
import tempfile
from pathlib import Path

from foresight import app_config, check_report, ledger as ledger_module, versions
from foresight.app_predict import predict, report_text
from foresight.check import CHANGED, DEFAULT_JOBS, NO_CHANGE, check, default_database as check_database
from foresight.check_explain import explain
from foresight.gateway import Gateway
from foresight.importers.ledger import ReadOnlyLedger
from foresight.ledger import HARD_LIMIT, Ledger
from foresight.prices import NANODOLLARS_PER_DOLLAR, format_dollars
from foresight.recorder import Recorder
from foresight.rehearsal import default_database, rehearse
from foresight.runner import (
    MAX_WORKERS,
    Runner,
    database_lock,
    is_database,
    is_main_database,
    same_file,
    saved_run,
)
from foresight.simulated import SimulatedClaude

SIMULATED = "SIMULATED: these costs are not real"


def main(argv: list[str] | None = None, *, apps_root: Path | str = versions.DEFAULT_ROOT) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        show_spending()
        return 0
    args = _parser().parse_args(argv)
    args.simulated = args.simulated or args.command == "rehearse"
    if args.simulated:
        print(SIMULATED)
    previous = signal.signal(signal.SIGTERM, _interrupt)  # Stop as for Ctrl-C.
    # A closed terminal too, unless the command was told to outlive it (nohup).
    hangup = signal.getsignal(signal.SIGHUP)
    if hangup != signal.SIG_IGN:
        signal.signal(signal.SIGHUP, _interrupt)
    try:
        return _command(args, apps_root)
    except (ValueError, versions.VersionError) as error:
        print(f"Error: {error}")
        return 2
    except KeyboardInterrupt:
        print("Interrupted.")
        return 130
    finally:
        signal.signal(signal.SIGTERM, previous)
        signal.signal(signal.SIGHUP, hangup)
        if args.simulated:
            print(SIMULATED)


def show_spending() -> None:
    used = 0
    if ledger_module.DEFAULT_PATH.exists():
        ledger = Ledger(ledger_module.DEFAULT_PATH)
        used = ledger.amount_used()
        ledger.close()
    print(f"Used or reserved: {format_dollars(used)}")
    print(f"Remaining:        {format_dollars(HARD_LIMIT - used)}")
    print(f"Hard limit:       {format_dollars(HARD_LIMIT)}")


def _parser() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--config", required=True, help="the application's TOML file")
    shared.add_argument("--run", type=int, default=1, help="run number; a new one repeats jobs")
    shared.add_argument("--workers", type=int, default=MAX_WORKERS)
    shared.add_argument("--paid", action="store_true", help="allow real, paid requests")
    shared.add_argument("--approved-dollars", help="the amount approved for this experiment")
    shared.add_argument("--experiment", help="the name the spending is recorded under")
    shared.add_argument("--simulated", action="store_true", help="use a stand-in provider")
    shared.add_argument("--db", help="database for --simulated; a new temporary one if not given")

    parser = argparse.ArgumentParser(prog="foresight")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", parents=[shared], help="run jobs on one version")
    run.add_argument("--version", required=True)
    run.add_argument("--jobs", nargs="+", help="job file names; all of them if not given")
    prediction = commands.add_parser("predict", parents=[shared], help="predict a change's cost")
    prediction.add_argument("--original", required=True)
    prediction.add_argument("--changed", required=True)
    prediction.add_argument("--seed", type=int, default=0, help="decides which jobs are sampled")
    prediction.add_argument("--no-rehearsal", action="store_true", help="do not rehearse")
    prediction.add_argument("--rehearsal-db", help="default: data/rehearsal.db")

    practice = commands.add_parser("rehearse", help="see what versions would send, at no cost")
    practice.add_argument("--config", required=True)
    practice.add_argument("--version", required=True, nargs="+")
    practice.add_argument("--jobs", nargs="+", help="job file names; all of them if not given")
    practice.add_argument("--workers", type=int, default=MAX_WORKERS)
    practice.add_argument("--rehearsal-db", help="default: data/rehearsal.db")
    practice.set_defaults(simulated=False)
    _check_parser(commands)
    return parser


def _check_parser(commands) -> None:
    checking = commands.add_parser("check", help="see whether a change alters what is sent")
    checking.add_argument("--config", required=True, help="the application's TOML file")
    checking.add_argument("--original", help="a version of the configuration")
    checking.add_argument("--changed", help="a version of the configuration")
    checking.add_argument("--base", help="a full commit hash, instead of --original")
    checking.add_argument("--head", help="a full commit hash, instead of --changed")
    checking.add_argument("--recorded", help="with --base: the version whose answers to replay")
    checking.add_argument("--jobs", type=int, default=DEFAULT_JOBS, help="how many to test")
    checking.add_argument("--check-db", help="default: data/check.db")
    checking.add_argument("--json", help="default: data/results/check.json")
    checking.add_argument("--markdown", help="default: data/results/check.md")
    checking.add_argument("--explain", action="store_true", help="also ask the AI for a reason")
    checking.add_argument("--paid", action="store_true", help="allow real, paid requests")
    checking.add_argument("--approved-dollars", help="the amount approved for this experiment")
    checking.add_argument("--experiment", help="the name the spending is recorded under")
    checking.set_defaults(simulated=False, db=None)


def _recorder(args, config) -> tuple[Recorder, Ledger]:
    """Set up the spending guard for the chosen mode."""
    if args.approved_dollars:
        try:
            amount = float(args.approved_dollars)
        except ValueError:
            amount = -1.0
        if not 0 <= amount < float("inf"):
            raise ValueError("--approved-dollars must be a number of dollars.")
    if args.simulated:
        if args.paid:
            raise ValueError("--simulated and --paid cannot be used together.")
        if args.db:
            database = Path(args.db).resolve()
        else:
            database = Path(tempfile.mkdtemp(prefix="foresight-sim-")) / "simulated.db"
        if is_main_database(database):
            raise ValueError("Simulated runs cannot use the main database.")
        print(f"Database: {database}")
        ledger = Ledger(database)
        recorder = Recorder(
            ledger,
            experiment=args.experiment or "simulated",
            allow_paid_calls=True,
            approved_dollars=args.approved_dollars or HARD_LIMIT / NANODOLLARS_PER_DOLLAR,
            client=SimulatedClaude(reply=config.simulated_reply),
        )
        return recorder, ledger
    if args.db:
        raise ValueError("--db is only for --simulated.")
    if args.paid and not (args.approved_dollars and args.experiment):
        raise ValueError("--paid needs --approved-dollars and --experiment.")
    if not ledger_module.DEFAULT_PATH.exists():
        # A new, empty ledger would forget all earlier spending.
        raise ValueError(f"The main database is missing: {ledger_module.DEFAULT_PATH}")
    if args.paid and not _has_requests(ledger_module.DEFAULT_PATH):
        raise ValueError(
            f"{ledger_module.DEFAULT_PATH} has no recorded request, so it does not hold the "
            "earlier spending. Restore the real ledger before paying for anything."
        )
    ledger = Ledger(ledger_module.DEFAULT_PATH)
    recorder = Recorder(
        ledger,
        experiment=args.experiment or "saved-only",
        allow_paid_calls=args.paid,
        approved_dollars=args.approved_dollars,
    )
    return recorder, ledger


def _has_requests(database: Path) -> bool:
    """Say whether a ledger has any recorded request. It is only read."""
    try:
        ledger = ReadOnlyLedger(database)
        try:
            return ledger._db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] > 0
        finally:
            ledger.close()
    except sqlite3.Error:
        return False


def _check(args, apps_root) -> int:
    names, commits = (args.original, args.changed), (args.base, args.head)
    if not (all(names) and not any(commits) or all(commits) and not any(names)):
        raise ValueError("Give --original and --changed, or --base and --head.")
    if args.recorded and not args.base:
        raise ValueError("--recorded is only for --base and --head.")
    if args.paid and not args.explain:
        raise ValueError("--paid is only for --explain. The check itself is free.")
    config = app_config.load(args.config, versions_required=not args.base)
    recorded = None
    if args.base:
        # The recorded version is one of the file's, so it is named before any is added.
        recorded = args.recorded or "original"
        if args.recorded:
            config.version(args.recorded)
        kept = config.versions.get(recorded)
        config = config.with_commits({"base": args.base, "head": args.head})
        if recorded in ("base", "head"):
            if kept:
                raise ValueError("The recorded version cannot be named base or head here.")
            recorded = None
        if recorded not in config.versions:
            recorded = None
        original, changed = "base", "head"
    else:
        original, changed = names
    folder = ledger_module.DEFAULT_PATH.parent / "results"
    json_file = Path(args.json or folder / "check.json")
    markdown_file = Path(args.markdown or folder / "check.md")
    _check_outputs(json_file, markdown_file, Path(args.check_db or check_database()))
    # Set up first, so that wrong payment options are reported before any work.
    recorder, ledger = _recorder(args, config) if args.explain else (None, None)
    try:
        result = check(
            config, original, changed, jobs=args.jobs, recorded_version=recorded or original,
            database=args.check_db, apps_root=apps_root, say=print,
        )  # fmt: skip
        if recorder and not result["problem"]:
            repository = Path(apps_root) / config.name / "source.git"
            result["ai"] = explain(recorder, config, result, repository)
    finally:
        if ledger:
            ledger.close()
    result["warnings"] = check_report.warnings(result)
    result["paths"] = {job: sorted(found) for job, found in result["paths"].items()}
    for file, text in ((json_file, json.dumps(result, indent=1)),
                       (markdown_file, check_report.markdown(result))):  # fmt: skip
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    print(check_report.screen_text(result))
    print(f"Written: {json_file} and {markdown_file}")
    return 0 if result["verdict"] in (CHANGED, NO_CHANGE) else 1


def _check_outputs(json_file: Path, markdown_file: Path, checking: Path) -> None:
    """Refuse a report that would overwrite a database, or the other report."""
    for file in (json_file, markdown_file):
        if is_main_database(file) or same_file(file, checking):
            raise ValueError(f"The report cannot be written over a database: {file}")
        if file.exists() and (not file.is_file() or is_database(file)):
            raise ValueError(f"The report cannot be written over a database or folder: {file}")
    if same_file(json_file, markdown_file):
        raise ValueError("--json and --markdown cannot be the same file.")


def _command(args, apps_root) -> int:
    if args.command == "check":
        return _check(args, apps_root)
    config = app_config.load(args.config)
    files = config.job_files()
    if args.command == "rehearse":
        return _rehearse(args, config, args.jobs or list(files), apps_root)
    recorder, ledger = _recorder(args, config)
    try:
        with database_lock(ledger.path), Gateway(recorder) as gateway:
            runner = Runner(config, gateway, ledger.path, apps_root=apps_root)
            if args.command == "predict":
                report = predict(
                    config, runner, original=args.original, changed=args.changed,
                    run_number=args.run, workers=args.workers, seed=args.seed,
                    use_rehearsal=not args.no_rehearsal, rehearsal_database=args.rehearsal_db,
                )
                print(report_text(report))
                return 0 if report["predicted_total"] is not None else 1
            batch = runner.run_jobs(
                args.version, args.jobs or list(files), run_number=args.run,
                workers=args.workers,
            )
        return _show_runs(runner, batch)
    finally:
        ledger.close()


def _rehearse(args, config, jobs: list[str], apps_root) -> int:
    database = args.rehearsal_db or default_database()
    print(f"Database: {database}")
    found = rehearse(
        config, args.version, jobs, database=database, apps_root=apps_root, workers=args.workers
    )
    failed = 0
    for name, runs in found.items():
        requests = [len(saved.requests) for saved in runs.values() if saved.counts]
        print(
            f"{name}: {len(runs)} jobs, {len(requests)} rehearsed, "
            f"{sum(count == 1 for count in requests)} of them with one request"
        )
        for job, saved in sorted(runs.items()):
            failed += not saved.counts
            if not saved.counts or saved.run.problem:
                print(f"  {job}: {saved.run.problem}")
    return 1 if failed else 0


def _show_runs(runner: Runner, batch) -> int:
    failed = 0
    total = 0
    for job, run in batch.runs.items():
        saved = saved_run(runner.database, run)
        total += saved.spent
        note = " (finished earlier)" if job in batch.reused else ""
        print(
            f"{job}: {run.problem or 'ok'}{note}, {run.requests} request(s), "
            f"{format_dollars(saved.spent)}"
        )
        if run.problem:
            failed += 1
            if run.output_tail:
                print("  last output: " + run.output_tail[-500:].replace("\n", "\n  "))
    print(f"Total for these runs: {format_dollars(total)}")
    if batch.stopped:
        print(f"Stopped: {batch.stopped}")
    if batch.not_started:
        print(f"Not started: {', '.join(batch.not_started)}")
    return 1 if failed or batch.not_started else 0


def _interrupt(*_) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    sys.exit(main())
