"""Records what every job costs on one commit, and says whether that record still applies.

The design is in docs/architecture/github-action.md, "Recorded costs". A record is
the runs of the version named "recorded" in the main database. A pull request uses
it only if the jobs that it would pay for send the same to the model on the recorded
commit and on the merge base. Finding that out costs nothing: recorded answers are
replayed.
"""

import hashlib
import json
import os
import re
import sqlite3
import tomllib
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from foresight import check, recorded, versions
from foresight.app_config import AppConfig, ConfigError, _settings
from foresight.app_predict import Inputs, prepare
from foresight.compare import Outcome, rules, unusable
from foresight.predictor_v2 import sample_at, sampling_order
from foresight.prices import NO_PRICE, PRICES
from foresight.redact import without_secrets
from foresight.runner import MAX_WORKERS, Batch, Runner, file_hash, find_run

# Names of versions. Every one has the shared settings of the configuration.
RECORDED, MERGE_BASE, HEAD = "recorded", "merge-base", "head"
EXTRA_JOBS = 10  # The most expensive jobs outside the sample that are tested too.
# Why a pull request gets no prediction.
NO_RECORD, SETTINGS, INCOMPLETE, LIST_CHANGED = "none", "settings", "incomplete", "list"
OUTDATED, UNCONFIRMED, UNPRICED = "outdated", "unconfirmed", "unpriced"
NEW_MODEL = "new model"  # The pull request sets a model without a listed price.
NOT_RESTORED = "not restored"  # There may be a record, but it could not be fetched.
_MODEL_NAME = re.compile(r"(anthropic/)?claude-[A-Za-z0-9._-]+")

# The jobs that a recording set out to run, so that an added job can be told from a
# missing one.
_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS recordings (
    app TEXT NOT NULL,
    version TEXT NOT NULL,
    job_id TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    PRIMARY KEY (app, version, job_id)
)
"""
_SPENT = """
SELECT COALESCE(SUM(CASE status
    WHEN 'completed' THEN cost_nanodollars
    WHEN 'rejected' THEN 0
    ELSE reserved_nanodollars END), 0)
FROM requests WHERE app_type = ? AND substr(app_version, 1, ?) = ?
"""


@dataclass(frozen=True)
class Record:
    commit: str
    label: str  # The version's name and fingerprint, from AppConfig.label().
    first: str  # When its oldest and newest runs started.
    last: str
    jobs_run: int
    spent: int
    listed: dict[str, str]  # Job -> checksum of its input, as the recording listed them.


def with_recorded(config: AppConfig, commit: str, env: dict | None = None) -> AppConfig:
    """Add the version that a recording of this commit runs, with env or else [env]."""
    if RECORDED in config.versions:
        raise ValueError(f"The version name {RECORDED!r} is reserved for recorded costs.")
    return config.with_commits({RECORDED: commit}, env=env)


@dataclass(frozen=True)
class AtCommit:
    """What the configuration file said at the merge base."""

    env: dict[str, str] | None  # Its [env] table. None if it could not be read.
    # The configuration with that file's [env], commands and fingerprint files, which
    # is what a record's label depends on. None if not all of these could be read.
    config: AppConfig | None
    only_settings_differ: bool  # Nothing but [env] or [versions] differs from now.
    jobs_moved: bool = False  # The [jobs] table differs from now.


def at_commit(config: AppConfig, file: Path, commit: str) -> AtCommit:
    """Read the configuration file as it was at a commit, with git. file is its path."""
    file = file.absolute()
    file = file.parent.resolve() / file.name
    unknown = AtCommit(None, None, False)
    text = versions.read_at(file, commit)
    try:
        then = tomllib.loads(text.decode()) if text is not None else None
        now = tomllib.loads(file.read_text(encoding="utf-8"))
        env = None if then is None else _settings(then.get("env", {}), "env")
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ConfigError):
        return unknown
    if env is None:
        return unknown

    def rest(data: dict) -> str:  # As text, so that 1 and true are not the same.
        kept = {k: v for k, v in data.items() if k not in ("env", "versions")}
        return json.dumps(kept, sort_keys=True, default=str)

    return AtCommit(env, _config_then(config, then, env, commit), rest(then) == rest(now),
                    then.get("jobs") != now.get("jobs"))  # fmt: skip


def new_model(config: AppConfig, errors: list[str]) -> dict | None:
    """Find a setting that the pull request sets to a model without a listed price.

    errors are those of the free check's jobs. A setting is named only if a job of
    the head version was refused because no price is listed for its value: a value
    that only looks like a model's name may be, for example, a file's name.
    Returns the setting's name, and the model if the value is a model's name. Other
    values of settings are never shown.
    """
    refusals = [e for e in errors if e.startswith("changed: ") and NO_PRICE in e]
    old, new = config.version(MERGE_BASE).env, config.version(HEAD).env
    for name, value in new.items():
        if value == old.get(name):
            continue
        quotes = {f"{NO_PRICE} {model!r}" for model in (value, value.removeprefix("anthropic/"))}
        if any(quote in refusal for quote in quotes for refusal in refusals):
            return {"setting": name, "model": value if _MODEL_NAME.fullmatch(value) else None}
    return None


def _config_then(config: AppConfig, data: dict, env: dict, commit: str) -> AppConfig | None:
    try:
        listed = list(data.get("fingerprint_files", []))
        listed += [data["sandbox_profile"]] if "sandbox_profile" in data else []
        fingerprint = []
        for path in {Path(os.path.normpath(config.folder / name)) for name in listed}:
            content = versions.read_at(path, commit)
            if content is None:
                return None
            name = str(path.relative_to(config.folder, walk_up=True))
            fingerprint.append((name, hashlib.sha256(content).hexdigest()))
        fingerprint += [(key, data[key]) for key in ("max_output_tokens", "max_requests_per_job")
                        if data.get(key) is not None]  # fmt: skip
        return replace(config, install=tuple(data["install"]), run=tuple(data["run"]),
                       shared_env=env, fingerprint=tuple(sorted(fingerprint)))  # fmt: skip
    except (KeyError, TypeError, ValueError):
        return None


def record(config: AppConfig, runner: Runner, *, workers: int = MAX_WORKERS) -> Batch:
    """Run every job once on the version "recorded", in a random order.

    The order depends on the commit only. If the recording stops early, the finished
    jobs are then not only those that come first by name, and a second start takes
    them in the same order. Finished jobs are not run again.
    """
    files = config.job_files()
    label = config.label(RECORDED)
    hashes = [(config.name, label, job, file_hash(path)) for job, path in files.items()]
    with closing(sqlite3.connect(runner.database, timeout=30)) as db, db:
        db.execute(_CREATE_TABLE)
        db.execute("DELETE FROM recordings WHERE app = ? AND version = ?", (config.name, label))
        db.executemany("INSERT INTO recordings VALUES (?, ?, ?, ?)", hashes)
    digest = hashlib.sha256(config.version(RECORDED).commit.encode()).hexdigest()
    order = np.random.default_rng(int(digest[:16], 16)).permutation(len(files))
    names = sorted(files)
    return runner.run_jobs(RECORDED, [names[i] for i in order], workers=workers)


def records(app: str, database: Path) -> list[Record]:
    """Return every record of an application, the newest first. Only reads."""
    if not database.exists():
        return []
    address = f"{database.resolve().as_uri()}?mode=ro"
    start = f"{RECORDED}@"
    with closing(sqlite3.connect(address, uri=True, timeout=30)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
        if not {"app_runs", "requests"} <= tables:
            return []
        rows = db.execute(
            "SELECT version, commit_hash, MIN(started_at), MAX(started_at), COUNT(*)"
            " FROM app_runs WHERE app = ? AND run_number = 1 AND substr(version, 1, ?) = ?"
            " GROUP BY version, commit_hash",
            (app, len(start), start),
        ).fetchall()
        found = []
        for label, commit, first, last, count in rows:
            listed = {}
            if "recordings" in tables:
                listed = dict(db.execute(
                    "SELECT job_id, input_hash FROM recordings WHERE app = ? AND version = ?",
                    (app, label),
                ))  # fmt: skip
            spent = db.execute(_SPENT, (app, len(label) + 1, f"{label}/")).fetchone()[0]
            found.append(Record(commit, label, first, last, count, spent, listed))
    return sorted(found, key=lambda one: (one.last, one.commit), reverse=True)


def select(
    config: AppConfig, database: Path, *, then: AtCommit, env: dict, changed_jobs: set | None,
    all_jobs_checked: bool,
) -> tuple[AppConfig, dict]:  # fmt: skip
    """Take steps 2 to 4 of the design: find a record that can be used.

    env are the settings of the merge base, which a record must have been made with.
    changed_jobs are the jobs that the pull request added or changed, None if not known.
    Returns the configuration, with the record's version if there is a record, and
    what is known about it. Its "refusal" is None if the record passes these steps.
    It is the newest that does. Otherwise it is the newest that was made with the
    current settings, if any.
    """
    found = records(config.name, database)
    if not found:
        return config, {"refusal": NO_RECORD, "records": 0}
    best = None
    for one in found:
        own = with_recorded(config, one.commit, env)
        fits = own.label(RECORDED) == one.label
        if fits:
            info = _describe(own, one, database, changed_jobs, all_jobs_checked)
        else:
            # Whether the pull request changes what a record must have been made with:
            # if so, a new recording on the default branch cannot fit it. Also whether
            # the merge base already differed from the record.
            cause = also = None
            if then.config:
                before = then.config.with_commits({RECORDED: one.commit}).label(RECORDED)
                cause, also = before != own.label(RECORDED), before != one.label
            info = _basics(one) | {"refusal": SETTINGS, "by_pull_request": cause,
                                   "also_changed_elsewhere": also}  # fmt: skip
        info |= {"records": len(found), "settings_fit": fits}
        if info["refusal"] is None:
            return own, info
        if best is None or (fits and not best[1]["settings_fit"]):
            best = own, info
    return best


def locate(config: AppConfig, info: dict, apps_root: Path | str) -> dict:
    """Add whether the record is from before the merge base, where the reason depends on it."""
    if info["refusal"] not in (SETTINGS, LIST_CHANGED, OUTDATED):
        return info
    merge_base = config.version(MERGE_BASE).commit
    before = versions.is_ancestor(config, info["commit"], merge_base, apps_root)
    return info | {"recorded_before_merge_base": before}


def _basics(one: Record) -> dict:
    day = datetime.fromisoformat(one.first).date()
    return {
        "commit": one.commit,
        "recorded_on": day.isoformat(),
        "days_ago": max(0, (datetime.now(UTC).date() - day).days),
        "jobs_recorded": one.jobs_run,
        "spent": one.spent,
    }


def _describe(
    config: AppConfig, one: Record, database: Path, changed_jobs: set | None,
    all_jobs_checked: bool,
) -> dict:  # fmt: skip
    """Say how many of the current jobs the record covers, and why if too few."""
    files = config.job_files()
    try:
        usable = check.recorded_runs(config, RECORDED, database)
        models = {call.model for saved in usable.values() for call in saved.trace.calls}
    except KeyError as error:  # Pricing a cached answer needs the model's price.
        usable, models = {}, {error.args[0]}
    if unpriced := sorted(models - set(PRICES)):
        return _basics(one) | {"refusal": UNPRICED, "model": unpriced[0]}
    added = [job for job, path in files.items()
             if job not in usable and one.listed.get(job) != file_hash(path)]  # fmt: skip
    missing = [job for job in files if job not in usable and job not in added]
    finished = len(never_run_again(config, one.label, database, missing))
    refusal = None
    if not covers(len(usable), len(files)):
        refusal = LIST_CHANGED if added and len(added) >= len(missing) else INCOMPLETE
    # Whether a new recording on the default branch could not help the pull request:
    # it cannot cover the jobs that the pull request adds or changes. Or the record
    # would cover enough without them.
    cause = None
    if changed_jobs is not None:
        rest = set(files) - changed_jobs
        cannot = not covers(len(rest), len(files))
        cause = cannot or covers(len(rest & set(usable)), len(rest))
        if refusal and cannot:  # Starting the recording again would not help either.
            refusal = LIST_CHANGED
        if not cause and not all_jobs_checked:
            cause = None
    return _basics(one) | {
        "refusal": refusal,
        "jobs": len(files),
        "usable": len(usable),
        "added_or_changed": len(added),
        "resumable": covers(len(files) - finished, len(files)),
        "by_pull_request": cause if refusal == LIST_CHANGED else None,
    }


def never_run_again(config: AppConfig, label: str, database: Path, jobs: list[str]) -> list[str]:
    """Return those of the jobs that are finished, so that no second start runs them."""
    files = config.job_files()
    found = []
    for job in jobs:
        run = find_run(database, config.name, label, job, 1, read_only=True)
        if run and run.finished and run.input_hash == file_hash(files[job]):
            found.append(job)
    return found


def covers(usable: int, jobs: int) -> bool:
    """Say whether more than 80% of the jobs have a usable cost."""
    return 5 * usable > 4 * jobs


def confirm(
    config: AppConfig,
    info: dict,
    database: Path,
    *,
    quick_jobs: int | None,
    seed: int,
    check_database: Path | str | None = None,
    rehearsal_database: Path | str | None = None,
    apps_root: Path | str = versions.DEFAULT_ROOT,
    workers: int = MAX_WORKERS,
    say=lambda text: None,
) -> tuple[dict, Inputs | None]:
    """Take step 5: test the jobs that would be paid for on the recorded commit and M.

    quick_jobs is the size of the sample in quick mode, and None in precise mode.
    Returns the information with what the test showed, and what the prediction must
    be given so that it samples these jobs. That is None if it must not run.
    """
    commit, merge_base = info["commit"], config.version(MERGE_BASE).commit
    try:
        inputs = prepare(
            config, database, original=RECORDED, changed=HEAD, workers=workers,
            rehearsal_database=rehearsal_database, apps_root=apps_root,
            rehearsal_original=MERGE_BASE,
        )  # fmt: skip
        costs = {job.job_id: job.original_cost for job in inputs.estimates}
        tested, sample = _tested(inputs, costs, quick_jobs, seed)
        say(f"Testing {len(tested)} jobs on the recorded commit and the merge base.")
        found = _replay(
            config, tested, inputs, database, same_commit=commit == merge_base,
            check_database=check_database, apps_root=apps_root, workers=workers, say=say,
        )  # fmt: skip
        info = info | found | {"sample": sample}

        def too_much(jobs: list[str]) -> bool:
            unknown = sum(costs[job] for job in found["undecided"] if job in jobs)
            return 10 * unknown > sum(costs[job] for job in jobs)

        if found["changed"]:
            info["refusal"] = OUTDATED
        elif too_much(tested) or too_much(sample):
            info["refusal"] = UNCONFIRMED
    except (ValueError, KeyError, RuntimeError, OSError, sqlite3.Error) as error:
        problem = without_secrets(f"{type(error).__name__}: {error}")[:500]
        return info | {"refusal": UNCONFIRMED, "problem": problem}, None
    return info, None if info["refusal"] else inputs


def _tested(
    inputs: Inputs, costs: dict, quick_jobs: int | None, seed: int
) -> tuple[list[str], list[str]]:
    """Return the jobs to test, and those of the paid sample, which is known in advance.

    Tested are the sample and the most expensive other jobs. A list that these could
    cover, and any list in precise mode, is tested whole.
    """
    if quick_jobs is None:  # Precise mode may run any job.
        return sorted(costs), sorted(costs)
    # As run_adaptively() does it, with the same estimates and the same seed.
    order = sampling_order(inputs.estimates, np.random.default_rng(seed))
    sample = {job for _, job in sample_at(order, min(quick_jobs, len(costs)))}
    if len(costs) <= quick_jobs + EXTRA_JOBS:
        return sorted(costs), sorted(sample)
    others = sorted(set(costs) - sample, key=lambda job: (-costs[job], job))
    return sorted(sample | set(others[:EXTRA_JOBS])), sorted(sample)


def _replay(
    config: AppConfig, tested: list[str], inputs: Inputs, database: Path, *,
    same_commit: bool, check_database, apps_root, workers: int, say,
) -> dict:  # fmt: skip
    """Replay the recorded answers to the recorded commit and the merge base."""
    for name in (RECORDED, MERGE_BASE):
        versions.prepare(config, name, apps_root)
    originals = inputs.originals
    keys = {job: originals[job].run.request_keys for job in tested}
    # If both are one commit, the second run is the first one again, and reused.
    names = (RECORDED, RECORDED if same_commit else MERGE_BASE)
    [runs] = check._run(
        config, names, tested, check.REPLAY, recorded.answers(database, config.name, keys),
        database=Path(check_database or check.default_database()).resolve(),
        apps_root=apps_root, workers=workers, say=say,
    )  # fmt: skip

    # What was stored, wherever the folder of the recorded commit then was.
    folder = rf"[^\s\"'`:=()]*/{re.escape(config.name)}/{config.version(RECORDED).commit}"
    using = ((re.compile(folder), "<source>"),
             *rules(str(Path(apps_root).resolve()), clock=False, ids=False))  # fmt: skip
    changed, undecided, varying, failing, packages = [], [], [], [], []
    for job in tested:
        before, after = check._of(runs, job)
        saved = originals[job]
        stored = check._outcome({job: saved}, using).requests[job]
        # A job whose own runs differ says nothing about the packages.
        if len({one.requests[job] for one in before}) == 1 and before[0].requests[job] != stored:
            packages.append(job)
        if same_commit:  # There is nothing to confirm, only the packages to look at.
            continue
        verdict = check.judge(before, after, job)
        if verdict["verdict"] == check.SAME:
            continue
        if verdict["verdict"] == check.CHANGED:
            changed.append(job)
        elif verdict["reason"] == check.VARIES and _once_same(before, after, job):
            varying.append(job)
        elif _fails_alike((*before, *after), job, saved.run.problem, stored):
            failing.append(job)
        else:
            undecided.append(job)
    return {"tested": tested, "changed": changed, "undecided": undecided,
            "self_varying": varying, "failing_alike": failing,
            "sends_other_than_recorded": packages}  # fmt: skip


def _sent(one: Outcome, job: str) -> list:
    """Everything that a run sent for a job, ids and clock values included."""
    return sorted(one.clocks[job])


def _once_same(before: list[Outcome], after: list[Outcome], job: str) -> bool:
    """Say whether one run of each version, both complete, sent exactly the same."""
    def complete(runs: list[Outcome]) -> list:
        return [_sent(one, job) for one in runs if job not in one.problems
                and job not in one.unrecorded and unusable(one, [job]) is None]  # fmt: skip

    old = complete(before)
    return any(sent in old for sent in complete(after))


def _fails_alike(runs: tuple[Outcome, ...], job: str, problem: str | None, stored: tuple) -> bool:
    """Say whether every run ended with the recorded run's error, after the same requests."""
    return problem is not None and all(
        one.problems.get(job) == problem
        and job not in one.broken
        and job not in one.unrecorded
        and one.requests[job] == stored
        and _sent(one, job) == _sent(runs[0], job)
        for one in runs
    )
