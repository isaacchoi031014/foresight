"""Runs jobs of an application, and keeps a record of every run.

Each run is a separate process with a minimal environment: it never sees the
user's variables or credentials. Its model requests go to the gateway. This
limits accidents, but it is not a security barrier: the process can still read
and write the user's files.

Records are kept in the table app_runs, in the ledger's database file.
"""

import fcntl
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from foresight import confine, tracing, versions
from foresight import ledger as ledger_module
from foresight.app_config import AppConfig, fill
from foresight.gateway import (
    BLOCKED,
    INVALID,
    REFUSED,
    SPENDING,
    STOPPED,
    TEMPORARY,
    Gateway,
    RunReport,
)
from foresight.prices import PRICES, cached_input_cost
from foresight.recorder import cache_lifetimes
from foresight.trace import Call, Trace

PLACEHOLDER_KEY = "placeholder"
MAX_WORKERS = 4
TAIL_CHARACTERS = 1_500
INTERRUPTED = "interrupted"
_ADDED_COLUMNS = (("result", "TEXT"), ("provider_seconds", "REAL NOT NULL DEFAULT 0"),
                  ("held_seconds", "REAL NOT NULL DEFAULT 0"))
_SQLITE_HEADER = b"SQLite format 3\x00"
_CACHE_COUNTS = ("cache_read_tokens", "cache_write_5m_tokens", "cache_write_1h_tokens")
MAX_RESULT_BYTES = 1_000_000  # An execution path is long (path_trace/).
RETRY_WAIT = 30  # Seconds before a job is repeated after a temporary failure.
# The reasons a response ends that do not mean something went wrong.
NORMAL_ENDINGS = ("end_turn", "tool_use")

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS app_runs (
    app TEXT NOT NULL,
    version TEXT NOT NULL,
    job_id TEXT NOT NULL,
    run_number INTEGER NOT NULL,
    commit_hash TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    exit_code INTEGER,
    timed_out INTEGER NOT NULL DEFAULT 0,
    problem TEXT,
    finished INTEGER NOT NULL DEFAULT 0,  -- A finished run is not repeated.
    requests INTEGER NOT NULL DEFAULT 0,
    request_keys TEXT NOT NULL DEFAULT '[]',
    output_tail TEXT NOT NULL DEFAULT '',
    counted INTEGER NOT NULL DEFAULT 0,  -- Every request was answered in full.
    cut_short INTEGER NOT NULL DEFAULT 1,  -- Another attempt is still due.
    temporary_failures INTEGER NOT NULL DEFAULT 0,
    first_problem TEXT,  -- Why the first attempt failed, if the job was repeated.
    result TEXT,  -- What the application wrote to result.json, if it did.
    provider_seconds REAL NOT NULL DEFAULT 0,  -- Waiting for answers, all attempts.
    held_seconds REAL NOT NULL DEFAULT 0,  -- Of that, for rate limits and outages.
    PRIMARY KEY (app, version, job_id, run_number)
)
"""


@dataclass(frozen=True)
class Run:
    """One saved run of one job."""

    app: str
    version: str  # The version's name and fingerprint, from AppConfig.label().
    job_id: str
    run_number: int
    commit_hash: str
    input_hash: str
    started_at: str
    ended_at: str | None = None
    exit_code: int | None = None
    timed_out: bool = False
    problem: str | None = None
    finished: bool = False
    requests: int = 0
    request_keys: tuple[str, ...] = ()
    output_tail: str = ""
    counted: bool = False
    cut_short: bool = True
    temporary_failures: int = 0
    first_problem: str | None = None
    result: str | None = None
    provider_seconds: float = 0.0
    held_seconds: float = 0.0


@dataclass(frozen=True)
class Batch:
    """What running a list of jobs gave."""

    runs: dict[str, Run]  # By job id: run now, or finished earlier.
    reused: tuple[str, ...]  # Jobs finished earlier, so not run again.
    not_started: tuple[str, ...]
    stopped: str | None  # Why jobs were left out or cut short, if any were.


@dataclass(frozen=True)
class SavedRun:
    """A saved run with its trace and what it really cost."""

    run: Run
    trace: Trace  # Completed requests only.
    uncertain: int  # Requests of this run that may have been charged, cost unknown.
    spent: int  # All money for this run, including uncertain reservations.
    used_cost: int  # What the trace costs: the billed cost, as if the job had run alone.
    billed_cost: int  # What the ledger recorded for the requests in the trace.
    succeeded: bool  # Counts, and the application had no problem.
    counts: bool  # The provider answered every request, so the cost is known.
    requests: tuple[dict, ...]  # What was sent, in the order of the trace.


class Runner:
    def __init__(
        self,
        config: AppConfig,
        gateway: Gateway,
        database: Path | str,
        *,
        apps_root: Path | str = versions.DEFAULT_ROOT,
        trace: bool = False,
        env_defaults: Mapping[str, str] | None = None,
    ):
        """env_defaults are settings for every job, which a version's own replace.

        With trace, a run's result is the list of functions it executed (tracing.py)."""
        self._trace = trace
        self._env_defaults = dict(env_defaults or {})
        self._config = config
        self._gateway = gateway
        self.database = Path(database)
        self.apps_root = apps_root
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._processes: set[subprocess.Popen] = set()

    def run_jobs(
        self, version_name: str, job_ids: list[str], *, run_number: int = 1,
        workers: int = MAX_WORKERS, input_hashes: Mapping[str, str] | None = None,
    ) -> Batch:
        """Run jobs on one version, several at once. Finished runs are not repeated.

        input_hashes are the checksums the inputs must still have, if given.
        """
        if not 1 <= workers <= MAX_WORKERS:
            raise ValueError(f"workers must be from 1 to {MAX_WORKERS}.")
        files = self._config.job_files()
        job_ids = list(dict.fromkeys(job_ids))  # Each job once.
        unknown = [job for job in job_ids if job not in files]
        if unknown:
            raise ValueError(f"No such jobs: {', '.join(unknown)}")
        label = self._config.label(version_name)
        hashes = {job: file_hash(files[job]) for job in job_ids}
        expected = input_hashes or {}
        edited = [job for job in job_ids if job in expected and expected[job] != hashes[job]]
        if edited:
            raise ValueError(
                f"These inputs changed since the original run: {', '.join(edited)}"
            )

        runs, reused = {}, []
        for job in job_ids:
            saved = find_run(self.database, self._config.name, label, job, run_number)
            if saved and saved.finished and saved.input_hash == hashes[job]:
                runs[job] = saved
                reused.append(job)
        waiting = [job for job in job_ids if job not in runs]
        if waiting and self._config.sandbox_profile and not confine.available():
            raise ValueError("sandbox-exec is missing, so the jobs cannot be confined.")
        if waiting and not self._stopped():
            source = versions.prepare(self._config, version_name, self.apps_root)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                try:
                    futures = {
                        pool.submit(
                            self._run_one, version_name, source, job, files[job], hashes[job],
                            run_number,
                        ): job
                        for job in waiting
                    }
                    pending = set(futures)
                    while pending:
                        try:
                            _, pending = wait(pending, timeout=0.2)
                        except KeyboardInterrupt:
                            self.interrupt()
                except BaseException:
                    self.interrupt()  # Otherwise the running jobs would carry on.
                    raise
            for future, job in futures.items():
                run = future.result()
                if run is not None:
                    runs[job] = run
        not_started = tuple(job for job in job_ids if job not in runs)
        cut_short = any(run.problem == INTERRUPTED for run in runs.values())
        # An interruption is reported even if every job had finished by then, so
        # that the caller starts nothing more.
        stopped = self._stopped() if not_started or cut_short or self._stop.is_set() else None
        blocked = [r.problem for r in runs.values() if (r.problem or "").startswith(BLOCKED)]
        if blocked and not stopped:
            stopped = blocked[0]
        return Batch(runs, tuple(reused), not_started, stopped)

    def interrupt(self) -> None:
        """Start no more jobs, and stop the running ones."""
        self._gateway.stop_paying(INTERRUPTED)
        with self._lock:
            self._stop.set()
            for process in self._processes:
                _kill_group(process)

    def _stopped(self) -> str | None:
        return INTERRUPTED if self._stop.is_set() else self._gateway.halted

    def _run_one(
        self, version_name: str, source: Path, job_id: str, input_file: Path,
        input_hash: str, run_number: int,
    ) -> Run | None:
        """Run one job and save it. Returns None if it was not started."""
        if self._stopped():
            return None
        arguments = (version_name, source, job_id, input_file, input_hash, run_number)
        run, temporary = self._attempt(*arguments)
        # Repeated once after a temporary failure. Answers already saved are reused.
        if temporary and run.cut_short and not self._stopped():
            if not self._stop.wait(RETRY_WAIT):
                run, _ = self._attempt(*arguments)
        return run

    def _attempt(
        self, version_name: str, source: Path, job_id: str, input_file: Path,
        input_hash: str, run_number: int,
    ) -> tuple[Run, bool]:
        """Run one job once. Return the run, and whether it failed temporarily."""
        config = self._config
        version = config.version(version_name)
        fields = {
            "app": config.name,
            "version": config.label(version_name),
            "job_id": job_id,
            "run_number": run_number,
            "commit_hash": version.commit,
            "input_hash": input_hash,
            "started_at": datetime.now(UTC).isoformat(),
        }
        earlier = find_run(self.database, config.name, fields["version"], job_id, run_number)
        if earlier and earlier.input_hash != input_hash:
            earlier = None
        failures = earlier.temporary_failures if earlier else 0
        first_problem = earlier.first_problem if earlier else None
        # A run whose cost is already known is repeated from saved answers only.
        free = bool(earlier and earlier.counted and not earlier.finished)
        fields |= {"temporary_failures": failures, "first_problem": first_problem}
        if not free:
            _save(self.database, Run(**fields))  # So that a crash leaves a trace of it.
        url = self._gateway.register(
            config.name, _ledger_version(fields["version"], input_hash), job_id, run_number,
            saved_only=free, max_output_tokens=config.max_output_tokens,
            max_requests=config.max_requests,
        )
        result = None
        exit_code, timed_out, tail, failure = None, False, "", None
        try:
            with _work_folder(self.database, fields) as work:
                copy = _copy_input(input_file, input_hash, work)
                exit_code, timed_out, tail = self._process(version.env, source, copy,
                                                           work, url)
                written = work / "output" / "result.json"
                if self._trace:
                    result = tracing.collect(work / "output", MAX_RESULT_BYTES)
                elif written.is_file() and not written.is_symlink():
                    with open(written, "rb") as file:
                        result = file.read(MAX_RESULT_BYTES).decode(errors="replace")
        except Exception as error:  # For example, the program does not exist.
            failure = f"could not run the job ({type(error).__name__}: {error})"
        report = self._gateway.close(url)

        # Why the run failed, most important reason first.
        if (report.problem or "").startswith(BLOCKED):
            problem = report.problem
        elif self._stop.is_set() and exit_code != 0:
            problem = INTERRUPTED
        elif failure:
            problem = failure
        elif report.problem:
            problem = report.problem
        elif report.over_limit:
            problem = f"stopped by the limit of {config.max_requests} requests"
        elif timed_out:
            problem = f"stopped by the time limit of {config.time_limit:g} seconds"
        elif exit_code != 0:
            problem = f"the application exited with code {exit_code}"
        elif not report.requests:
            problem = "no model request reached the gateway"
        else:
            problem = None
        interrupted = self._stop.is_set() and exit_code != 0
        outcome, temporary = _outcome(
            report, timed_out, interrupted, failure is not None, failures,
            stopping=self._gateway.halted is not None,
        )
        if free and not outcome["counted"]:
            return earlier, False  # What is known already stays.
        if temporary and not first_problem:
            fields["first_problem"] = problem
        run = Run(
            **fields | outcome,
            ended_at=datetime.now(UTC).isoformat(),
            exit_code=exit_code,
            timed_out=timed_out,
            problem=problem,
            requests=report.requests,
            request_keys=report.keys,
            output_tail=tail,
            result=result,
            provider_seconds=report.provider_seconds
            + (earlier.provider_seconds if earlier else 0),
            held_seconds=report.held_seconds + (earlier.held_seconds if earlier else 0),
        )
        _save(self.database, run)
        return run, temporary

    def _process(
        self, settings: dict, source: Path, input_file: Path, work: Path, url: str
    ) -> tuple[int | None, bool, str]:
        """Run the application once. Return its exit code, time-out and last output."""
        folders = {name: work / name for name in ("home", "tmp", "cwd", "output")}
        for folder in folders.values():
            folder.mkdir()
        places = {"source": source, "input": input_file, "output_dir": folders["output"]}
        profile = self._config.sandbox_profile
        places |= {"work": work, "port": url.split(":")[2].split("/")[0],
                   "config_dir": self._config.folder}
        if profile or any("{python}" in part for part in self._config.run):
            places["python"] = confine.python_folder(source)
        command = [fill(part, **places) for part in self._config.run]
        env = {"PATH": os.defpath}
        env |= self._env_defaults
        env |= {name: fill(value, source=source) for name, value in settings.items()}
        env |= {
            "HOME": str(folders["home"]),
            "TMPDIR": str(folders["tmp"]),
            "ANTHROPIC_BASE_URL": url,
            "ANTHROPIC_API_KEY": PLACEHOLDER_KEY,
            # Some libraries read .env files from parent folders, which may hold keys.
            "PYTHON_DOTENV_DISABLED": "1",
        }
        if self._trace:
            tracing.prepare(env, source, work)
        if profile:  # Raises an error rather than run the job unconfined.
            with tempfile.TemporaryDirectory(prefix="foresight-profile-") as folder:
                prefix = confine.prepare(profile, places, Path(folder))
                return self._spawn(prefix + command, env, folders["cwd"], work)
        return self._spawn(command, env, folders["cwd"], work)

    def _spawn(
        self, command: list[str], env: dict, cwd: Path, work: Path
    ) -> tuple[int | None, bool, str]:
        # Output goes to files: a pipe could be held open by a child process.
        with open(work / "stdout", "w+b") as out, open(work / "stderr", "w+b") as err:
            with self._lock:
                if self._stop.is_set():
                    return None, False, ""
                process = subprocess.Popen(
                    command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                    stdout=out, stderr=err, start_new_session=True,
                )
                self._processes.add(process)
            timed_out = False
            try:
                process.wait(timeout=self._config.time_limit)
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:
                with self._lock:
                    _kill_group(process)  # Also any child processes left behind.
                    self._processes.discard(process)
                process.wait()
            tail = "\n".join(_tail(file) for file in (out, err)).strip()
        return process.returncode, timed_out, tail


def _outcome(
    report: RunReport, timed_out: bool, interrupted: bool, failed: bool, failures: int,
    *, stopping: bool = False,
) -> tuple[dict, bool]:
    """Decide whether a run counts, and whether the job should be run again.

    A run counts if the provider answered every request in full, whatever the
    application then did. A finished run is never repeated. Also says whether
    this attempt was a temporary failure.
    """
    kinds = report.unanswered
    counted = bool(report.keys) and not kinds and not interrupted and not failed
    temporary = (
        not counted
        and not interrupted
        and not failed
        and not kinds & {SPENDING, STOPPED, INVALID}
        and (TEMPORARY in kinds or (timed_out and not kinds))
    )
    # A failure while everything is being stopped does not use up the one repeat.
    failures += temporary and not stopping
    cut_short = not counted and bool(
        interrupted or failed or kinds & {SPENDING, STOPPED} or (temporary and failures < 2)
    )
    # A run that counts is still left unfinished if an answer came too late for
    # the application, because running it again costs nothing. Without a request,
    # or with a refused one, trying again is free too.
    # A job ended by a time or request limit counts and is not run again.
    ended_by_limit = timed_out or report.over_limit
    # A request refused by Foresight would be refused again, and running a job
    # that already got answers again may pay again.
    refused = kinds == {REFUSED} and bool(report.keys)
    finished = (counted and (not report.late or ended_by_limit)) or (
        not counted and not cut_short and (temporary or refused or INVALID in kinds)
    )
    outcome = {
        "counted": counted,
        "cut_short": cut_short,
        "finished": finished,
        "temporary_failures": failures,
    }
    return outcome, temporary


def find_run(
    database: Path, app: str, version: str, job_id: str, run_number: int, *,
    read_only: bool = False,
) -> Run | None:
    with closing(_connect(database, read_only)) as db:
        row = db.execute(
            "SELECT * FROM app_runs WHERE app = ? AND version = ? AND job_id = ?"
            " AND run_number = ?",
            (app, version, job_id, run_number),
        ).fetchone()
    if row is None:
        return None
    values = dict(row)
    values["request_keys"] = tuple(json.loads(values["request_keys"]))
    values["timed_out"] = bool(values["timed_out"])
    for name in ("finished", "counted", "cut_short"):
        values[name] = bool(values[name])
    return Run(**values)


def reopen_invalid(database: Path, run: Run) -> bool:
    """Let a job with a request refused as invalid be run again, after a correction."""
    problem = run.problem or ""
    refused = problem.startswith("Foresight refused the request") or problem in (
        "the provider answered HTTP 400", "the provider answered HTTP 413"
    )
    if not (refused and run.finished and not run.counted):
        return False
    _save(database, replace(run, finished=False, cut_short=True))
    return True


def forget_problem_runs(database: Path, app: str, version: str, run_number: int) -> None:
    """Drop the records of runs that went wrong, so that they are run again.

    Only for free runs: saved answers stay, and are used again. In the main database
    the record of a paid run must stay.
    """
    if is_main_database(database):
        raise ValueError("Records of the main database are never dropped.")
    with closing(_connect(database)) as db:
        db.execute(
            "DELETE FROM app_runs WHERE app = ? AND version = ? AND run_number = ?"
            " AND problem IS NOT NULL",
            (app, version, run_number),
        )


def same_file(first: Path | str, second: Path | str) -> bool:
    """Say whether two paths lead to the same file, however they are written."""
    first, second = Path(first).resolve(), Path(second).resolve()
    if str(first).casefold() == str(second).casefold():
        return True
    return first.exists() and second.exists() and first.samefile(second)


def is_main_database(path: Path | str) -> bool:
    return same_file(path, ledger_module.DEFAULT_PATH)


def is_database(path: Path) -> bool:
    """Say whether an existing file starts like a SQLite database."""
    with open(path, "rb") as file:
        return file.read(len(_SQLITE_HEADER)) == _SQLITE_HEADER


def saved_job_ids(database: Path, app: str, version_name: str) -> set[str]:
    """Return the jobs with a run of a version, under any fingerprint. Only reads."""
    start = f"{version_name}@"
    with closing(_connect(database, read_only=True)) as db:
        rows = db.execute(
            "SELECT DISTINCT job_id FROM app_runs WHERE app = ? AND substr(version, 1, ?) = ?",
            (app, len(start), start),
        ).fetchall()
    return {row["job_id"] for row in rows}


def saved_run(database: Path, run: Run, *, read_only: bool = False) -> SavedRun:
    """Turn a saved run into a trace, with the money it cost."""
    version = _ledger_version(run.version, run.input_hash)
    where = (run.app, version, run.job_id, run.run_number)
    with closing(_connect(database, read_only)) as db:
        rows = db.execute(
            "SELECT * FROM requests WHERE app_type = ? AND app_version = ? AND job_id = ?"
            " AND run_number = ? ORDER BY step, id",
            where,
        ).fetchall()
    completed = {row["request_key"]: row for row in reversed(rows) if row["status"] == "completed"}
    used = sorted(
        (completed[key] for key in run.request_keys if key in completed),
        key=lambda row: (row["step"], row["id"]),
    )
    calls = tuple(
        Call(
            model=row["request_model"],
            input_tokens=row["usage_input_tokens"],
            output_tokens=row["usage_output_tokens"],
            order=order,
            call_id=json.loads(row["response_json"]).get("id"),
            **{name: (row[name] if name in row.keys() else 0) or 0 for name in _CACHE_COUNTS},
        )
        for order, row in enumerate(used, start=1)
    )
    calls, extra = _as_if_alone(calls, used)
    unsure = [row for row in rows if row["status"] in ("uncertain", "reserved")]
    spent = sum(row["cost_nanodollars"] for row in rows if row["status"] == "completed")
    spent += sum(row["reserved_nanodollars"] for row in unsure)
    unusual = [
        reason for row in used
        if (reason := json.loads(row["response_json"]).get("stop_reason")) not in NORMAL_ENDINGS
    ]
    ended_early = run.problem or (str(unusual[0]) if unusual else None)
    if not run.counted and ended_early is None:
        ended_early = "did not finish"
    trace = Trace(run.app, run.version, run.job_id, run.run_number, calls, ended_early)
    counts = run.counted and bool(calls) and len(calls) == len(run.request_keys)
    billed = sum(row["cost_nanodollars"] for row in used)
    requests = tuple(json.loads(row["request_json"]) for row in used)
    succeeded = counts and run.problem is None
    return SavedRun(
        run, trace, len(unsure), spent, billed + extra, billed, succeeded, counts, requests
    )


def _as_if_alone(calls: tuple[Call, ...], rows: list) -> tuple[tuple[Call, ...], int]:
    """Price what the first request read from the cache as if it had written it.

    Another job wrote that text shortly before. Without this, a job's cost would
    depend on which job ran before it. Returns the calls and the added cost.
    """
    if not calls or not calls[0].cache_read_tokens:
        return calls, 0
    first, read = calls[0], calls[0].cache_read_tokens
    hour = "1h" in cache_lifetimes(json.loads(rows[0]["request_json"]))
    name = "cache_write_1h_tokens" if hour else "cache_write_5m_tokens"
    price = PRICES[first.model][0]
    written = cached_input_cost(price, 0, 0 if hour else read, read if hour else 0)
    changed = replace(first, cache_read_tokens=0, **{name: getattr(first, name) + read})
    return (changed, *calls[1:]), written - cached_input_cost(price, read, 0, 0)


def _ledger_version(version: str, input_hash: str) -> str:
    """Name a version in the ledger, so that a job with a new input starts afresh."""
    return f"{version}/{input_hash[:12]}"


@contextmanager
def database_lock(database: Path):
    """Let only one command at a time run jobs with this database.

    Two at once could both pay for the same request.
    """
    with open(f"{database}.lock", "a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(f"Another Foresight command is using {database}.") from None
        yield  # Closing the file releases the lock.


def saved_traces(database: Path, runs: list[Run]) -> list[Trace]:
    """Return the trace of each saved run."""
    return [saved_run(database, run).trace for run in runs]


def _connect(database: Path, read_only: bool = False) -> sqlite3.Connection:
    # Each use has its own connection, because threads must not share one.
    if read_only:  # SQLite itself then refuses every write.
        address = f"{Path(database).resolve().as_uri()}?mode=ro"
        db = sqlite3.connect(address, uri=True, timeout=30, isolation_level=None)
    else:
        db = sqlite3.connect(database, timeout=30, isolation_level=None)
        db.execute(_CREATE_TABLE)
        columns = {row[1] for row in db.execute("PRAGMA table_info(app_runs)")}
        for name, kind in _ADDED_COLUMNS:  # For a table made before they existed.
            if name not in columns:
                db.execute(f"ALTER TABLE app_runs ADD COLUMN {name} {kind}")
    db.row_factory = sqlite3.Row
    return db


def _save(database: Path, run: Run) -> None:
    values = asdict(run)
    values["request_keys"] = json.dumps(values["request_keys"])
    names = ", ".join(values)
    marks = ", ".join("?" * len(values))
    with closing(_connect(database)) as db:
        db.execute(
            f"INSERT OR REPLACE INTO app_runs ({names}) VALUES ({marks})", tuple(values.values())
        )


@contextmanager
def _work_folder(database: Path, fields: dict):
    """A temporary folder that has the same path every time a run is repeated.

    Applications may mention their paths in prompts, and a changed path would
    make a repeated run pay again.
    """
    key = [str(database.resolve())]
    key += [fields[name] for name in ("app", "version", "job_id", "run_number")]
    name = "foresight-" + hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]
    path = Path(tempfile.gettempdir()).resolve() / name
    # One left by a crash. database_lock() means no other command is using it.
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(mode=0o700)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _copy_input(input_file: Path, input_hash: str, work: Path) -> Path:
    """Give the run its own copy of the input, and check that it is the expected one.

    The file could otherwise be edited between the checksum and the reading.
    """
    copy = work / "input" / input_file.name
    copy.parent.mkdir()
    shutil.copyfile(input_file, copy)
    if file_hash(copy) != input_hash:
        raise ValueError("the input file changed while the jobs were running")
    return copy


def _kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # Every process of the group has already ended.


def _tail(file) -> str:
    size = file.seek(0, os.SEEK_END)
    file.seek(max(0, size - TAIL_CHARACTERS))
    return file.read().decode(errors="replace")


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
