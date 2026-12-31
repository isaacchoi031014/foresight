"""Shows spending, runs an external application, or predicts its cost.

    uv run python -m foresight
    uv run python -m foresight run --config FILE --version NAME
    uv run python -m foresight rehearse --config FILE --version NAME ...
    uv run python -m foresight predict --config FILE --original NAME --changed NAME
    uv run python -m foresight check --config FILE --original NAME --changed NAME
    uv run python -m foresight check --config FILE --base COMMIT --head COMMIT
    uv run python -m foresight report --config FILE --original NAME --changed NAME
    uv run python -m foresight report --config FILE --original NAME --head COMMIT
    uv run python -m foresight record --config FILE --commit COMMIT --paid ...
    uv run python -m foresight report --config FILE --recorded --head COMMIT --merge-base COMMIT

For the GitHub Action (action.yml and record/action.yml):

    python -m foresight seed --repository OWNER/NAME --pull-request N
    python -m foresight comment --config FILE --pull-request N --commit COMMIT --body FILE
    python -m foresight restore --workflow FILE-NAME --default-branch NAME
    python -m foresight export --output FILE
"""

import argparse
import contextlib
import hashlib
import json
import os
import re
import signal
import sqlite3
import sys
import tempfile
from fnmatch import fnmatchcase
from pathlib import Path

from foresight import app_config, check_report, github_artifact, github_comment, pr_report
from foresight import verdict, versions
from foresight import confine, recording
from foresight import ledger as ledger_module
from foresight.app_predict import predict, report_text
from foresight.check import (
    CHANGED,
    DEFAULT_JOBS,
    ENV_DEFAULTS,
    NO_CHANGE,
    check,
    recorded_runs,
    default_database as check_database,
)
from foresight.check_explain import explain
from foresight.gateway import LIVE, Gateway, blocked_request
from foresight.importers.ledger import ReadOnlyLedger
from foresight.ledger import HARD_LIMIT, Ledger
from foresight.prices import NANODOLLARS_PER_DOLLAR, format_dollars, from_dollars
from foresight.recorder import Recorder
from foresight.redact import without_secrets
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
# Exit codes of restore and export. The action files read them.
NOT_RESTORED, NO_DATABASE, EXPIRED, OLDER = 1, 3, 4, 5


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
    except sqlite3.DatabaseError as error:
        print(f"Error: a database cannot be read or used: {without_secrets(str(error))}")
        return 1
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
    _report_parser(commands, shared)
    _record_parser(commands)
    _github_parsers(commands)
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


def _report_parser(commands, shared) -> None:
    report = commands.add_parser("report", parents=[shared], help="check and predict, as a comment")
    report.add_argument("--original", help="a version of the configuration")
    report.add_argument("--recorded", action="store_true",
                        help="compare with the recorded costs, not with a version")  # fmt: skip
    changed = report.add_mutually_exclusive_group(required=True)
    changed.add_argument("--changed", help="a version of the configuration")
    changed.add_argument("--head", help="a full commit hash, with the original's settings")
    report.add_argument("--merge-base", help="with --head: the pull request's merge base")
    report.add_argument("--total-limit", metavar="DOLLARS",
                        help="with --recorded, in GitHub Actions only: the limit of the whole "
                             "database")  # fmt: skip
    report.add_argument("--record-problem",
                        help="with --recorded: why the record could not be restored")  # fmt: skip
    report.add_argument("--newer-record-expired", action="store_true",
                        help="with --recorded: say that the restored record is not the newest")  # fmt: skip
    report.add_argument("--allow-missing-database", action="store_true",
                        help="without --paid: go on although there is no database of runs")  # fmt: skip
    report.add_argument("--mode", choices=[pr_report.QUICK, pr_report.PRECISE],
                        default=pr_report.QUICK)  # fmt: skip
    report.add_argument("--jobs", type=int, default=DEFAULT_JOBS, help="how many to check")
    report.add_argument("--seed", type=int, help="decides which jobs are sampled")
    report.add_argument("--explain", action="store_true", help="also ask the AI for a reason")
    report.add_argument("--check-db", help="default: data/check.db")
    report.add_argument("--rehearsal-db", help="default: data/rehearsal.db")
    report.add_argument("--json", help="default: data/results/report.json")
    report.add_argument("--markdown", help="default: data/results/report.md")


def _record_parser(commands) -> None:
    record = commands.add_parser("record", help="measure every job once on a commit")
    record.add_argument("--config", required=True, help="the application's TOML file")
    record.add_argument("--commit", required=True, help="a full commit hash")
    record.add_argument("--workers", type=int, default=MAX_WORKERS)
    record.add_argument("--paid", action="store_true", help="allow real, paid requests")
    record.add_argument("--approved-dollars", help="the amount approved for this experiment")
    record.add_argument("--total-limit", metavar="DOLLARS",
                        help="in GitHub Actions only: the limit of the whole database")  # fmt: skip
    record.add_argument("--experiment", help="the name the spending is recorded under")
    record.add_argument("--new-database", action="store_true",
                        help="start the main database; refused if there is one")  # fmt: skip
    record.add_argument("--summary", help="a Markdown file to add a short summary to")
    record.set_defaults(simulated=False, db=None)


def _github_parsers(commands) -> None:
    seed = commands.add_parser("seed", help="print the seed of a pull request")
    comment = commands.add_parser("comment", help="put the report on a pull request")
    for one in (seed, comment):
        one.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY"),
                         help="owner/name; default: GITHUB_REPOSITORY")  # fmt: skip
        one.add_argument("--pull-request", type=int, required=True)
        one.set_defaults(simulated=False)
    comment.add_argument("--config", required=True, help="the application's TOML file")
    comment.add_argument("--commit", required=True, help="the commit that was measured")
    comment.add_argument("--body", required=True, help="the Markdown file that report wrote")
    comment.add_argument("--run-id", type=int, default=os.environ.get("GITHUB_RUN_ID"),
                         help="default: GITHUB_RUN_ID")  # fmt: skip

    restoring = commands.add_parser("restore", help="fetch the database of recorded costs")
    restoring.add_argument("--workflow", default=github_artifact.WORKFLOW,
                           help="the file name of the recording workflow")  # fmt: skip
    restoring.add_argument("--default-branch", required=True)
    restoring.add_argument("--recording", action="store_true",
                           help="for a new recording, which changes what is advised")  # fmt: skip
    restoring.set_defaults(simulated=False)
    export = commands.add_parser("export", help="copy the database, to be uploaded")
    export.add_argument("--output", required=True)
    export.set_defaults(simulated=False)


def _restore(args) -> int:
    """Put the recorded database in its place, and print one line about it.

    The token is read from GITHUB_TOKEN only.
    """
    try:
        found, said = github_artifact.restore(
            ledger_module.DEFAULT_PATH,
            repository=os.environ.get("GITHUB_REPOSITORY", ""),
            repository_id=int(os.environ.get("GITHUB_REPOSITORY_ID", "")),
            workflow=args.workflow, default_branch=args.default_branch,
            recording=args.recording,
            token=os.environ.get("GITHUB_TOKEN", ""),
            api=os.environ.get("GITHUB_API_URL") or github_comment.DEFAULT_API,
        )  # fmt: skip
        code = {"restored": 0, "older": OLDER, "none": NO_DATABASE, "expired": EXPIRED}[found]
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
        said, code = str(error), NOT_RESTORED
    print(" ".join(without_secrets(said).split())[:500])
    return code


def _export(args) -> int:
    output = Path(args.output)
    if output.exists():
        raise ValueError(f"The copy cannot be written over a file: {output}")
    if not github_artifact.save_copy(ledger_module.DEFAULT_PATH, output):
        print("There is no database with a request in it, so nothing is saved.")
        return NO_DATABASE
    if output.stat().st_size > github_artifact.MAX_BYTES:
        print(f"::warning::The database is larger than {github_artifact.MAX_BYTES} bytes and "
              "cannot be restored again.")  # fmt: skip
    print(f"Written: {output}")
    return 0


def _comment(args) -> int:
    """Create or update the comment. The token is read from GITHUB_TOKEN only."""
    if not args.repository or args.run_id is None:
        raise ValueError("Give --repository and --run-id.")
    config = app_config.load(args.config, versions_required=False)
    try:
        report = Path(args.body).read_text(encoding="utf-8")
    except OSError as error:
        raise ValueError(f"Cannot read the report: {without_secrets(str(error))}") from None
    try:
        done = github_comment.publish(
            report, name=config.name, repository=args.repository, number=args.pull_request,
            commit=args.commit, run_id=args.run_id,
            token=os.environ.get("GITHUB_TOKEN", ""),
            api=os.environ.get("GITHUB_API_URL") or github_comment.DEFAULT_API,
        )  # fmt: skip
    except github_comment.GitHubUnavailable as error:
        print(f"The comment was not written: {error}")
        return 1
    skipped = "left as it is, because a later run reported a newer commit"
    print(f"Comment {skipped if done == 'skipped' else done}.")
    return 0


def _in_actions() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def _total_limit(args) -> int | None:
    """Check --total-limit, which only a customer's GitHub Actions workflow may use."""
    given = args.total_limit
    if given is None:
        return None
    if not _in_actions():
        raise ValueError("--total-limit is only for GitHub Actions. The limit here is "
                         f"{format_dollars(HARD_LIMIT)}.")  # fmt: skip
    if not args.paid:
        raise ValueError("--total-limit needs --paid.")
    # The same rule as for max-dollars in record/action.yml.
    number = r"[0-9]+([.][0-9]*)?|[.][0-9]+"
    limit = from_dollars(given) if re.fullmatch(number, given) else 0
    if limit <= 0:
        raise ValueError("--total-limit (total-dollars) must be a number of dollars above zero, "
                         "such as 100.")  # fmt: skip
    return limit


def _recorder(args, config, total_limit: int | None = None) -> tuple[Recorder, Ledger]:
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
    database = ledger_module.DEFAULT_PATH
    # Only record has this option, and it refuses it if the database exists.
    new = getattr(args, "new_database", False)
    if not database.exists() and not new:
        # A new, empty ledger would forget all earlier spending.
        if args.paid or not getattr(args, "allow_missing_database", False):
            raise ValueError(f"The main database is missing: {database}")
        print("There is no database of recorded runs. Nothing can be paid or predicted.")
        database = Path(tempfile.mkdtemp(prefix="foresight-none-")) / "empty.db"
    if args.paid and not new and not _has_requests(ledger_module.DEFAULT_PATH):
        raise ValueError(
            f"{ledger_module.DEFAULT_PATH} has no recorded request, so it does not hold the "
            "earlier spending. Restore the real ledger before paying for anything."
        )
    ledger = Ledger(database, total_limit=total_limit)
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
    del result["sent_new"], result["sent_any"]  # Only the report uses them.
    for file, text in ((json_file, json.dumps(result, indent=1)),
                       (markdown_file, check_report.markdown(result))):  # fmt: skip
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    print(check_report.screen_text(result))
    print(f"Written: {json_file} and {markdown_file}")
    return 0 if result["verdict"] in (CHANGED, NO_CHANGE) else 1


def _record(args, apps_root) -> int:
    """Run every job once on one commit, and keep the runs in the main database."""
    if not (args.paid and args.approved_dollars and args.experiment):
        raise ValueError("record measures real costs. Give --paid, --approved-dollars and "
                         "--experiment.")  # fmt: skip
    total_limit = _total_limit(args)
    if not 1 <= args.workers <= MAX_WORKERS:
        raise ValueError(f"--workers must be from 1 to {MAX_WORKERS}.")
    database = ledger_module.DEFAULT_PATH
    if args.new_database and database.exists():
        raise ValueError(f"--new-database is refused, because there is a database: {database}")
    config = app_config.load(args.config, versions_required=False)
    config = recording.with_recorded(config, args.commit)
    config.job_files()
    if config.sandbox_profile and not confine.available():
        raise ValueError(confine.UNAVAILABLE)
    # Before a database is started: a commit that cannot be installed leaves none behind.
    versions.prepare(config, recording.RECORDED, apps_root)
    recorder, ledger = _recorder(args, config, total_limit)
    try:
        used = ledger.amount_used(args.experiment)
        with database_lock(ledger.path), Gateway(recorder, **LIVE) as gateway:
            runner = Runner(config, gateway, ledger.path, apps_root=apps_root,
                            env_defaults=ENV_DEFAULTS)  # fmt: skip
            batch = recording.record(config, runner, workers=args.workers)
            # The batch names no reason if paying stopped after every job had started.
            stopped = batch.stopped or gateway.halted
        counted = ledger.amount_used(args.experiment)
        spent = counted - used
    finally:
        ledger.close()
        if not _has_requests(ledger.path):
            print(f"No request was sent. {ledger.path} holds no spending, so it cannot be "
                  "used for another paid run: move it away before starting again.")  # fmt: skip
    usable = recorded_runs(config, recording.RECORDED, ledger.path)
    total = len(config.job_files())
    found = next((one for one in recording.records(config.name, ledger.path)
                  if one.label == config.label(recording.RECORDED)), None)  # fmt: skip
    for job, run in sorted(batch.runs.items()):
        if job not in usable or run.problem:
            print(f"{job}: {run.problem or 'did not finish'}")
    print(f"Recorded at {args.commit}: {len(usable)} of {total} jobs have a usable cost.")
    print(f"Newly spent: {format_dollars(spent)}. All runs of this recording: "
          f"{format_dollars(found.spent if found else 0)}.")  # fmt: skip
    early = bool(stopped or batch.not_started)
    if early:
        print(f"THE RECORDING STOPPED EARLY: {stopped}. "
              f"{len(batch.not_started)} jobs were not started.")  # fmt: skip
    limit = from_dollars(args.approved_dollars)
    missing = [job for job in config.job_files() if job not in usable]
    lost = len(recording.never_run_again(
        config, config.label(recording.RECORDED), ledger.path, missing
    ))  # fmt: skip
    completable = recording.covers(total - lost, total)
    advice = _money_limit(stopped, counted, limit, ledger.total_limit, completable=completable)
    advice += _again(len(usable), total, lost, stopped)
    for line in advice:
        print(line)
    if args.summary:
        _summarize(Path(args.summary), [
            f"Commit: `{args.commit}`",
            f"Jobs with a usable cost: {len(usable)} of {total}",
            f"Newly spent: {format_dollars(spent)}",
            f"All runs of this recording: {format_dollars(found.spent if found else 0)}",
            f"Used of the dollar limit: {format_dollars(counted)} of {format_dollars(limit)}",
            f"Stopped early: {'yes' if early else 'no'}",
            *([f"Reason: {check_report.quoted(stopped, 300)}"] if stopped else []),
            *advice,
        ])  # fmt: skip
    if not recording.covers(len(usable), total):
        print("It cannot be used yet: more than 80% of the jobs need a usable cost.")
        return 1
    return 1 if early else 0


def _money_limit(
    stopped: str | None, counted: int, limit: int, total_limit: int, *, completable: bool = True
) -> list[str]:
    """Say what a stop by the spending limit means. counted is what the limit counts.

    If the recording cannot be completed, starting it again is not advised here.
    """
    blocked = blocked_request(stopped)
    if not blocked:
        return []
    total, request = blocked
    lines = ["The money limit stopped it, possibly long before all of it was spent: every "
             "request first reserves its highest possible price, and up to 4 jobs run at once."]  # fmt: skip
    rounding = from_dollars("0.0001")  # The message that was read rounds to this.
    if total:
        lines.append(f"It was the {format_dollars(total_limit)} limit of the whole database. A "
                     "higher dollar limit alone does not help.")  # fmt: skip
        if _in_actions() and completable:
            lines.append("To go on, raise total-dollars in the recording workflow, then start "
                         "again with the same commit. The pull request workflow needs the same "
                         "or a higher total-dollars.")  # fmt: skip
            if request is not None and counted + request + rounding > limit:
                lines.append("max-dollars must be raised too, to at least "
                             f"{format_dollars(counted + request + rounding)}.")  # fmt: skip
        elif _in_actions():
            lines.append("A new recording needs a higher total-dollars in the recording "
                         "workflow, and the pull request workflow the same or a higher one.")  # fmt: skip
    elif not completable:
        lines.append("A new recording may need a higher max-dollars.")
    elif request is not None and counted + request + rounding <= limit:
        lines.append("Starting again with the same limit can go on, because the refused request, "
                     f"of up to {format_dollars(request)}, fits now. It may stop again.")  # fmt: skip
    elif request is not None and counted + request > limit + rounding:
        lines.append(f"A higher limit is needed: the refused request can cost up to "
                     f"{format_dollars(request)}, so the limit must be at least "
                     f"{format_dollars(counted + request + rounding)}.")  # fmt: skip
    else:
        lines.append("Whether the same limit is enough to go on is not known.")
    return lines


def _again(usable: int, total: int, lost: int, stopped: str | None) -> list[str]:
    """Say what starting a recording again can do. lost jobs are never run again."""
    lines = []
    blocked = blocked_request(stopped)
    if lost:
        lines.append(f"{lost} of {total} jobs ended without a usable cost, and starting again for "
                     "this commit does not run them.")  # fmt: skip
    if not recording.covers(total - lost, total):
        lines.append("Starting again cannot make this recording usable. Fix what the log says "
                     "about these jobs, or wait for the provider to recover, then record a newer "
                     "commit of the default branch. That runs and pays for every job again.")  # fmt: skip
    elif total - usable > lost and not (blocked and blocked[0]):  # Not at the total limit.
        if not blocked:
            lines.append("If the log names a problem with the application or its configuration, "
                         "fix that first and record the new commit instead.")  # fmt: skip
        lines.append("To continue, start again with the same commit. Only jobs that are not "
                     "finished are run. The dollar limit counts for all starts together.")  # fmt: skip
    return lines


def _summarize(file: Path, facts: list[str]) -> None:
    """Add what a recording did to a Markdown file, the summary of a workflow run."""
    with contextlib.suppress(OSError):  # The same facts are in the log.
        with open(file, "a", encoding="utf-8") as out:
            out.write("\n".join(["### Foresight recording", "", *(f"- {f}" for f in facts)]) + "\n")


def _report(args, apps_root) -> int:
    """Check the change, predict its cost if something may differ, and write one comment."""
    if args.simulated or args.db:
        raise ValueError("report has no simulated mode. Without --paid it pays nothing.")
    if not 1 <= args.workers <= MAX_WORKERS:
        raise ValueError(f"--workers must be from 1 to {MAX_WORKERS}.")
    if args.seed is not None and args.seed < 0:
        raise ValueError("--seed cannot be negative.")
    if args.recorded:
        if args.original or args.changed or not (args.head and args.merge_base):
            raise ValueError("--recorded needs --head and --merge-base, and no version.")
        if args.run != 1:
            raise ValueError("--recorded compares with run 1 only.")
    elif not args.original:
        raise ValueError("Give --original or --recorded.")
    if args.total_limit is not None and not args.recorded:
        raise ValueError("--total-limit is only for --recorded.")
    total_limit = _total_limit(args)
    if (args.record_problem is not None or args.newer_record_expired) and not args.recorded:
        raise ValueError("--record-problem and --newer-record-expired are only for --recorded.")
    config = app_config.load(args.config, versions_required=not args.recorded)
    if args.merge_base is not None:
        if not args.head:
            raise ValueError("--merge-base is only for --head.")
        if not app_config.is_commit(args.merge_base):
            raise ValueError("--merge-base must be a full 40-character commit hash.")
    then = None
    if args.recorded:
        # The merge base has its own [env], so that a change of it is measured.
        then = recording.at_commit(config, Path(args.config), args.merge_base)
        env = config.shared_env if then.env is None else then.env
        config = config.with_commits({recording.MERGE_BASE: args.merge_base}, env=env)
        config = config.with_commits({recording.HEAD: args.head})
        args.original, args.changed = recording.MERGE_BASE, recording.HEAD
    elif args.head:
        if args.original == "head":
            raise ValueError("The original version cannot be named head here.")
        settings = config.version(args.original).env
        config = config.with_commits({"head": args.head}, env=settings)
        args.changed = "head"
    folder = ledger_module.DEFAULT_PATH.parent / "results"
    json_file = Path(args.json or folder / "report.json")
    markdown_file = Path(args.markdown or folder / "report.md")
    _check_outputs(json_file, markdown_file, Path(args.check_db or check_database()),
                   Path(args.rehearsal_db or default_database()))  # fmt: skip
    _check_writable(json_file, markdown_file)
    # The same jobs for every run of one version, and others for the next one.
    seed = args.seed
    if seed is None:
        seed = int(hashlib.sha256(config.label(args.changed).encode()).hexdigest()[:8], 16)

    pull_request = _pull_request(args, config, then) if args.head else None
    info, replayed = None, None
    if args.recorded:
        main = ledger_module.DEFAULT_PATH
        if not (main.exists() and _has_requests(main)):
            # Without a record there is nothing to pay for. This is no wrong use.
            args.paid, args.allow_missing_database = False, True
        # With [jobs] moved, the changed files do not show which jobs it changed.
        changed_jobs = None if then.jobs_moved else pull_request["changed_jobs"]
        config, info = recording.select(
            config, main, then=then, env=config.version(recording.MERGE_BASE).env,
            changed_jobs=None if changed_jobs is None else {Path(f).name for f in changed_jobs},
            all_jobs_checked=not pull_request["unchecked"],
        )  # fmt: skip
        if args.record_problem is not None and info["refusal"] == recording.NO_RECORD:
            info = info | {"refusal": recording.NOT_RESTORED, "problem": args.record_problem}
        info = info | {"newer_expired": args.newer_record_expired}
        # The check replays the record's answers if it was made with these settings.
        fits = info.get("settings_fit") and info["refusal"] != recording.UNPRICED
        replayed = recording.RECORDED if fits else None
    no_records = (not args.recorded and args.allow_missing_database and not args.paid
                  and not ledger_module.DEFAULT_PATH.exists())  # fmt: skip
    # Set up first, so that wrong payment options are reported before any work.
    recorder, ledger = _recorder(args, config, total_limit)
    checked = report = problem = failure = None
    # Taken before anything can be paid. Other commands record under other names.
    used = ledger.amount_used(recorder.experiment)
    used_in_total = ledger.amount_used()  # What the restored database holds.
    advice = ""
    if args.paid and _in_actions():
        advice = pr_report.total_advice(used_in_total, from_dollars(args.approved_dollars))
    try:
        if args.paid and not args.recorded and not recorded_runs(
            config, args.original, ledger.path, args.run
        ):
            raise ValueError(
                f"No job has a saved run of {args.original!r} that counts (run {args.run}). "
                "Run the original version first. Nothing was run."
            )
        checked = check(
            config, args.original, args.changed, jobs=args.jobs, database=args.check_db,
            apps_root=apps_root, workers=args.workers, say=print, recorded_version=replayed,
        )  # fmt: skip
        # A version that fails in every job would only look cheap, at a price.
        broken = pr_report.changed_always_fails(checked)
        inputs, refused = None, None
        may_sample = checked["verdict"] != NO_CHANGE or args.explain
        errors = [error for job in checked["jobs"].values() for error in job["errors"]]
        unpriced = (recording.new_model(config, errors)
                    if args.recorded and may_sample else None)  # fmt: skip
        if unpriced:
            refused = recording.NEW_MODEL
            info = info | unpriced | {"refusal": refused}
            if unpriced["model"] is None:  # The gateway's refusal quotes the value.
                value = repr(config.version(recording.HEAD).env[unpriced["setting"]])
                for job in checked["jobs"].values():
                    job["errors"] = [e.replace(value, "'...'") for e in job["errors"]]
        elif args.recorded and not broken and may_sample:
            if info["refusal"] is None:
                info, inputs = recording.confirm(
                    config, info, ledger.path, seed=seed,
                    quick_jobs=pr_report.QUICK_JOBS if args.mode == pr_report.QUICK else None,
                    check_database=args.check_db, rehearsal_database=args.rehearsal_db,
                    apps_root=apps_root, workers=args.workers, say=print,
                )  # fmt: skip
            refused = info["refusal"]
            if refused:
                info = recording.locate(config, info, apps_root)
        # Nothing at all is paid if the cost cannot be predicted.
        if args.explain and not checked["problem"] and not broken and not refused:
            repository = Path(apps_root) / config.name / "source.git"
            checked["ai"] = explain(recorder, config, checked, repository)
        expected = (checked.get("ai") or {}).get("expects_change") is True
        sample = not broken and (checked["verdict"] != NO_CHANGE or expected)
        if refused and (sample or unpriced and checked["verdict"] != NO_CHANGE):
            problem = f"no prediction: {refused}"
        elif sample and no_records:
            problem = "there are no recorded runs"
        elif sample and args.paid and used_in_total >= ledger.total_limit:
            problem = (f"The {format_dollars(ledger.total_limit)} limit of the whole database "
                       "was already used before this run.")  # fmt: skip
            problem += f" {advice}" if advice else ""
        elif sample:
            try:
                with database_lock(ledger.path), Gateway(recorder, **LIVE) as gateway:
                    runner = Runner(
                        config, gateway, ledger.path, apps_root=apps_root,
                        env_defaults=ENV_DEFAULTS if args.recorded else None,
                    )  # fmt: skip
                    report = predict(
                        config, runner, inputs=inputs, changed=args.changed, run_number=args.run,
                        original=recording.RECORDED if args.recorded else args.original,
                        workers=args.workers, seed=seed, rehearsal_database=args.rehearsal_db,
                        max_jobs=pr_report.QUICK_JOBS if args.mode == pr_report.QUICK else None,
                    )  # fmt: skip
            except (ValueError, RuntimeError, OSError, sqlite3.Error) as error:
                problem = f"{type(error).__name__}: {without_secrets(str(error))[:500]}"
    except BaseException as error:  # Also Ctrl-C: what was spent must still be written.
        failure = error
        problem = f"{type(error).__name__}: {without_secrets(str(error))[:500]}"
        raise
    finally:
        spent = ledger.amount_used(recorder.experiment) - used
        ledger.close()
        # A ValueError before the check has a result is wrong use: there is nothing to write.
        if checked is not None or not isinstance(failure, ValueError):
            if checked is None:
                result = verdict.NO_RESULT
                comment = pr_report.unfinished(
                    config.name, args.original, args.changed, problem, spent
                )
            else:
                checked["warnings"] = check_report.warnings(checked)
                checked["paths"] = {job: sorted(f) for job, f in checked["paths"].items()}
                if report is not None:
                    result = pr_report.judged(report).result
                elif problem or pr_report.changed_always_fails(checked):
                    result = verdict.NO_RESULT
                else:
                    result = NO_CHANGE
                comment = pr_report.markdown(
                    checked, report, problem, args.mode,
                    spent=spent, seed=seed, seed_by_hand=args.seed is not None,
                    pull_request=pull_request, no_records=no_records,
                    settings=sorted(config.version(args.changed).env),
                    recorded=info if problem or report else None,
                    total_limit=ledger.total_limit, total_advice=advice,
                )  # fmt: skip
            record = {"result": result, "mode": args.mode, "seed": seed, "problem": problem,
                      "newly_spent": spent, "check": checked, "cost": report,
                      "pull_request": pull_request, "recorded": info}  # fmt: skip
            written = _write(comment, pr_report.cleaned(record), json_file, markdown_file)
    return 1 if result == verdict.NO_RESULT or not written else 0


def _pull_request(args, config, then=None) -> dict:
    """Say what the comparison of a pull request's head with the original leaves out."""
    found = {"merge_base": args.merge_base, "changed_files": None, "unchecked": False}
    if args.recorded:
        old, new = (config.version(n).env for n in (recording.MERGE_BASE, recording.HEAD))
        found["changed_settings"] = sorted(
            name for name in old.keys() | new.keys() if old.get(name) != new.get(name)
        )
        found["changed_jobs"] = None
    compared = args.merge_base and versions.compared_files(config.folder, args.merge_base, args.head)
    if not compared:
        return found
    top, differ, tracked = compared
    given = Path(args.config).absolute()
    given = given.parent.resolve() / given.name
    if given.resolve() not in tracked:
        return found
    # Each file as named and, if that is or passes a link, the file that it leads to.
    named = [given, *config.named_files]
    folders = {config.named_jobs_folder, config.jobs_folder}
    jobs = list(config.jobs_folder.glob(config.jobs_pattern))
    watched = {*named, *jobs, *(file.resolve() for file in [*named, *jobs]), *folders}
    watched |= {file for file in differ
                if file.parent in folders and fnmatchcase(file.name, config.jobs_pattern)}  # fmt: skip
    if then and then.only_settings_differ:
        # The merge base ran with its own [env], so this change of the file is measured.
        watched -= {given, given.resolve()}
    found["changed_files"] = sorted(str(file.relative_to(top)) for file in differ & watched)
    # A recording depends on the jobs and on the rest, the settings, in different ways.
    inputs = folders | set(jobs) | {file.resolve() for file in jobs}
    of_jobs = {file for file in differ & watched if file in inputs
               or (file.parent in folders and fnmatchcase(file.name, config.jobs_pattern))}  # fmt: skip
    if args.recorded:
        found["changed_jobs"] = sorted(str(file.relative_to(top)) for file in of_jobs)
    # Outside the repository or not committed: no commit can show a change.
    found["unchecked"] = not config.jobs_folder.is_relative_to(top) or any(
        file.resolve() not in tracked for file in [*named, *jobs]
    )
    return found


def _write(comment: str, record: dict, json_file: Path, markdown_file: Path) -> bool:
    """Print the comment and write both files. Say whether both files were written.

    One output that fails does not stop the others. Nothing is raised: a write error
    must not look like wrong use, and UnicodeEncodeError is a ValueError.
    """
    _show(comment)  # First, so that it is seen if no file can be written.
    written, failed = [], []
    for file, content in ((json_file, lambda: json.dumps(record, indent=1)),
                          (markdown_file, lambda: comment)):  # fmt: skip
        try:
            file.write_text(content(), encoding="utf-8")
            written.append(str(file))
        except Exception as error:
            failed.append(f"{file} ({type(error).__name__}: {without_secrets(str(error))})")
    if written:
        _show(f"Written: {' and '.join(written)}")
    if failed:
        _show(f"Not written: {' and '.join(failed)}", sys.stderr)
    return not failed


def _show(text: str, stream=None) -> None:
    """Print. A screen that fails changes neither the files nor the exit code."""
    with contextlib.suppress(Exception):
        print(text, file=stream)


def _check_writable(*files: Path) -> None:
    """Refuse outputs that could not be written, before anything is paid."""
    for file in files:
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=file.parent):
                pass
            if file.exists():
                with open(file, "a"):
                    pass
        except OSError as error:
            raise ValueError(f"The report cannot be written: {file} ({error})") from None


def _check_outputs(json_file: Path, markdown_file: Path, *databases: Path) -> None:
    """Refuse a report that would overwrite a database, or the other report."""
    for file in (json_file, markdown_file):
        if is_main_database(file) or any(same_file(file, database) for database in databases):
            raise ValueError(f"The report cannot be written over a database: {file}")
        if file.exists() and (not file.is_file() or is_database(file)):
            raise ValueError(f"The report cannot be written over a database or folder: {file}")
    if same_file(json_file, markdown_file):
        raise ValueError("--json and --markdown cannot be the same file.")


def _command(args, apps_root) -> int:
    if args.command == "check":
        return _check(args, apps_root)
    if args.command == "report":
        return _report(args, apps_root)
    if args.command == "record":
        return _record(args, apps_root)
    if args.command == "seed":
        if not args.repository:
            raise ValueError("Give --repository.")
        print(github_comment.pull_request_seed(args.repository, args.pull_request))
        return 0
    if args.command == "comment":
        return _comment(args)
    if args.command == "restore":
        return _restore(args)
    if args.command == "export":
        return _export(args)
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
