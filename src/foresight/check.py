"""Says whether a change alters what an application sends to the model. It costs nothing.

A few jobs run twice on each version, and those that seem changed twice more. If every job has a recorded run of one version,
the application gets those real answers again (replay, recorded.py). Otherwise a
simulated provider answers (rehearsal, simulated.py). What the two versions send is
then compared (compare.py).

The runs are kept in their own database, never in the main one. Each kind of answer
has its own run number, so that runs with different answers cannot be mixed up.
"""

import contextlib
import hashlib
import json
import sqlite3
from collections.abc import Mapping
from datetime import date
from pathlib import Path

from foresight import ledger as ledger_module
from foresight import recorded, simulated, versions
from foresight.app_config import AppConfig
from foresight.compare import Outcome, Rules, normalized, rules, take_values, unusable
from foresight.rehearsal import rehearse, request_size
from foresight.runner import (
    MAX_WORKERS,
    SavedRun,
    file_hash,
    find_run,
    forget_problem_runs,
    is_main_database,
    saved_run,
)

DEFAULT_JOBS = 12
REPEATS = 2  # Each version runs this often, to find jobs that differ by themselves.
CONFIRMING = 2  # Further runs of a job that seems changed: a random order can mislead.
TOOL_ORDERS = 3  # Orders of the tools in a rehearsal that calls them.
# For every run of the check, unless the configuration says otherwise. Without it,
# Python orders sets differently in each run.
ENV_DEFAULTS = {"PYTHONHASHSEED": "0"}

SAME, CHANGED, UNDECIDABLE, FAILED = "same", "changed", "undecidable", "failed"
NO_CHANGE, PARTLY, NOT_CHECKED = "no change found", "partly checked", "could not be checked"
REPLAY, REHEARSAL, TOOLS = "replay", "rehearsal", "rehearsal with tool calls"
VARIES = "runs of one version differ"  # Why a job is undecidable.


def default_database() -> Path:
    return ledger_module.DEFAULT_PATH.parent / "check.db"


def recorded_runs(
    config: AppConfig, version: str, database: Path, run_number: int = 1
) -> dict[str, SavedRun]:
    """Return each job's recorded run that can be replayed, by default the first one.

    Such a run counts, and its input file has not changed since. The database is only read.
    """
    if not database.exists():
        return {}
    label, found = config.label(version), {}
    try:
        for job, file in config.job_files().items():
            run = find_run(database, config.name, label, job, run_number, read_only=True)
            if run and run.input_hash == file_hash(file):
                saved = saved_run(database, run, read_only=True)
                if saved.counts:
                    found[job] = saved
    except sqlite3.OperationalError:  # A database that never held a run.
        return {}
    return found


def choose_jobs(
    files: Mapping[str, Path], replayable: Mapping[str, SavedRun], count: int
) -> list[str]:
    """Choose jobs that are spread evenly from small to large, always the same ones.

    Small and large means the recorded number of requests, if there are enough
    recorded runs, and the size of the input file otherwise.
    """
    if count < 1:
        raise ValueError("--jobs must be at least 1.")
    if len(replayable) >= min(count, len(files)):
        ordered = sorted(replayable, key=lambda job: (replayable[job].run.requests, job))
    else:
        ordered = sorted(files, key=lambda job: (files[job].stat().st_size, job))
    count = min(count, len(ordered))
    return [ordered[(2 * i + 1) * len(ordered) // (2 * count)] for i in range(count)]


def check(
    config: AppConfig,
    original: str,
    changed: str,
    *,
    jobs: int = DEFAULT_JOBS,
    recorded_version: str | None = None,
    database: Path | str | None = None,
    apps_root: Path | str = versions.DEFAULT_ROOT,
    workers: int = MAX_WORKERS,
    say=lambda text: None,
) -> dict:
    """Run the free check and return its result.

    recorded_version names the version whose recorded answers are replayed. It is
    the original if not given.
    """
    for name in (original, changed):
        config.version(name)  # An unknown name is an error before anything runs.
    if original == changed:  # They would share their runs, and could never differ.
        raise ValueError("Give two different versions.")
    recorded_version = recorded_version or original
    database = Path(database or default_database()).resolve()
    if is_main_database(database):
        raise ValueError("The check cannot use the main database.")
    files = config.job_files()
    main = ledger_module.DEFAULT_PATH
    replayable = (
        recorded_runs(config, recorded_version, main)
        if recorded_version in config.versions
        else {}
    )
    chosen = choose_jobs(files, replayable, jobs)
    replay = all(job in replayable for job in chosen)
    method = REPLAY if replay else TOOLS if config.simulated_tools else REHEARSAL
    result = {
        "app": config.name,
        "original": {"name": original, "commit": config.version(original).commit},
        "changed": {"name": changed, "commit": config.version(changed).commit},
        "jobs_in_list": len(files),
        "jobs_tested": chosen,
        "method": method,
        "recorded_version": recorded_version if replay else None,
        "database": str(database),
        "jobs": {},
        "problem": None,
        "sent_new": [],  # Jobs where the changed version sent what the original never did.
        "sent_any": [],  # Jobs where the changed version sent a request at all.
    }
    try:  # Also so that the code can be read, if every run is an earlier one.
        for name in (original, changed):
            say(f"Preparing version {name}.")
            versions.prepare(config, name, apps_root)
    except versions.VersionError as error:
        result["problem"] = str(error)
        return _totals(result) | {"paths": {}, "requests_before": {}}

    records = []
    if replay:
        keys = {job: replayable[job].run.request_keys for job in chosen}
        records = recorded.answers(main, config.name, keys)
    try:
        found = _run(
            config, (original, changed), chosen, method, records, database=database,
            apps_root=apps_root, workers=workers, say=say,
        )  # fmt: skip
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as error:
        result["problem"] = f"the jobs could not be run: {error}"
        return _totals(result) | {"paths": {}, "requests_before": {}}

    for job in chosen:
        result["jobs"][job] = _combine([judge(*_of(runs, job), job) for runs in found])
    for key, seen in (("sent_new", "new_requests"), ("sent_any", "any_request")):
        result[key] = [job for job in chosen if result["jobs"][job].pop(seen)]
    cap = config.max_output_tokens
    result["capped_output"] = cap is not None and any(
        json.loads(text).get("max_tokens") == cap
        for text in _texts(found)
    )
    result["offers_tools"] = any(json.loads(text).get("tools") for text in _texts(found))
    paths = {
        job: {
            tuple(function)
            for before, _ in found
            for one in before
            for function in json.loads(one.results.get(job) or "[]")
        }
        for job in chosen
    }
    requests_before = {job: len(found[0][0][0].requests[job]) for job in chosen}
    return _totals(result) | {"paths": paths, "requests_before": requests_before}


def _run(
    config: AppConfig, names: tuple[str, str], chosen: list[str], method: str, records: list,
    *, database: Path, apps_root, workers: int, say,
) -> list[tuple[list[Outcome], list[Outcome]]]:  # fmt: skip
    """Run the jobs, and return what each version sent, for each order of the tools.

    A job that seems changed, or that differs only in ids or clock values, runs
    twice more on both versions. Its verdict then rests on all four runs.
    """
    using = rules(str(Path(apps_root).resolve()), clock=False, ids=False)
    found = []
    for order in range(TOOL_ORDERS if method == TOOLS else 1):
        runs: tuple[list[Outcome], list[Outcome]] = ([], [])

        def repeat_jobs(repeat: int, jobs: list[str]) -> None:
            client, identity = _client(config, method, records, order)
            number = _run_number(identity, repeat)
            for name, outcomes in zip(names, runs):
                say(f"Running {len(jobs)} jobs on {name} ({method}, run {repeat}"
                    + (f", order {order + 1}" if method == TOOLS else "") + ").")  # fmt: skip
                if database.exists():  # What went wrong may have been put right since.
                    with contextlib.suppress(sqlite3.OperationalError):
                        forget_problem_runs(database, config.name, config.label(name), number)
                saved = rehearse(
                    config, [name], jobs, database=database, apps_root=apps_root,
                    workers=workers, client=client, run_number=number, trace=True,
                    env_defaults=ENV_DEFAULTS,
                )[name]  # fmt: skip
                if missing := set(jobs) - set(saved):
                    raise ValueError(f"Jobs were not run: {', '.join(sorted(missing))}")
                outcomes.append(_outcome(saved, using))

        for repeat in range(1, REPEATS + 1):
            repeat_jobs(repeat, chosen)
        first = {job: judge(*runs, job) for job in chosen}
        doubtful = [j for j, one in first.items() if one["verdict"] == CHANGED or one.get("clock")]
        if doubtful:
            for repeat in range(REPEATS + 1, REPEATS + CONFIRMING + 1):
                repeat_jobs(repeat, doubtful)
        found.append(runs)
    return found


def _of(runs: tuple[list[Outcome], list[Outcome]], job: str) -> tuple[list, list]:
    """Return the runs of each version that hold a job."""
    return tuple([one for one in side if job in one.requests] for side in runs)


def _texts(found: list) -> list[str]:
    """Return every request of every run."""
    return [text for runs in found for side in runs for one in side
            for texts in one.requests.values() for text in texts]  # fmt: skip


def judge(before: list[Outcome], after: list[Outcome], job: str) -> dict:
    """Say what the runs of each version show about one job.

    If one version never sends a request and ends without an error, and the other
    always does, the job is changed. Otherwise it fails if a version sent no
    request or left one unanswered. A run that ended with an error may have stopped
    before the part that changed, so equal requests then say nothing, and the job
    fails too. It then counts as changed only if both versions ended with an error
    and still sent different requests.

    Equal requests are no proof if a replay ran out of recorded answers, or if
    they differ only in ids, dates, times or durations that do not vary by chance.
    """
    sides = (("original", _of((before, after), job)[0]), ("changed", _of((before, after), job)[1]))
    before, after = sides[0][1], sides[1][1]
    errors = {
        side: sorted({one.problems[job] for one in runs if job in one.problems})
        for side, runs in sides
    }
    old_texts, new_texts = (
        {text for one in runs for text in one.requests[job]} for runs in (before, after)
    )
    found = {
        "verdict": FAILED,
        "reason": None,
        "errors": [f"{side}: {text}" for side, texts in errors.items() for text in texts],
        "runs": len(before),
        "unrecorded": any(job in one.unrecorded for one in (*before, *after)),
        "new_requests": bool(new_texts - old_texts),
        "any_request": bool(new_texts),
    }
    unstable = found | {"verdict": UNDECIDABLE, "reason": VARIES}

    def differs_by_itself(runs: list[Outcome]) -> bool:
        return any(one.requests[job] != runs[0].requests[job] for one in runs)

    silent = [all(job in one.silent for one in runs) for _, runs in sides]
    answered = [
        not errors[side] and all(unusable(one, [job]) is None for one in runs)
        for side, runs in sides
    ]
    if (silent[0] and answered[1]) or (silent[1] and answered[0]):
        if differs_by_itself(after if silent[0] else before):
            return unstable
        return _changed(found, before[0].requests[job], after[0].requests[job])
    for side, runs in sides:
        for one in runs:
            if why := unusable(one, [job]):
                sends = [any(one.requests[job] for one in runs) for _, runs in sides]
                if not one.requests[job] and job not in one.problems:
                    why = "no request was sent"
                return found | {"reason": f"{side}: {why}", "one_side_silent": sends[0] != sends[1]}
    if differs_by_itself(before) or differs_by_itself(after):
        return unstable
    old, new = before[0].requests[job], after[0].requests[job]
    if any(errors.values()) and not (old != new and all(errors.values())):
        return found | {"reason": "a run ended with an error"}
    if old != new:
        return _changed(found, old, new)
    if found["unrecorded"]:
        return found | {"verdict": UNDECIDABLE,
                        "reason": "the recorded answers end before the application does"}  # fmt: skip
    if _clock_differs(before, after, job):
        return found | {"verdict": UNDECIDABLE, "reason": "only ids, dates, times or durations differ",
                        "clock": True}  # fmt: skip
    return found | {"verdict": SAME}


def _clock_differs(before: list[Outcome], after: list[Outcome], job: str) -> bool:
    """Say whether an id or clock value separates two versions with equal requests.

    Each value has a place: the text of its request and its position in it. A place
    whose value varies in both versions is random or a running clock, and says
    nothing. If it varies in one only, it counts as a difference unless the other
    version's fixed value is among those seen, as a short duration can be. Requests
    with the same text share their places, because their order can differ. Places
    that cannot be lined up count as a difference.
    """
    def places(one: Outcome) -> dict:
        found: dict = {}
        for text, values in one.clocks.get(job, ()):
            for position, value in enumerate(values):
                found.setdefault((text, position), []).append(value)
        return {place: sorted(values) for place, values in found.items()}

    sides = [[places(one) for one in runs] for runs in (before, after)]
    every = [one for side in sides for one in side]
    if any(one.keys() != every[0].keys() for one in every):
        return True
    for place in every[0]:
        if len({len(one[place]) for one in every}) > 1:
            return True
        fixed = [all(one[place] == side[0][place] for one in side) for side in sides]
        if all(fixed):
            if sides[0][0][place] != sides[1][0][place]:
                return True
        elif any(fixed):
            steady, varying = sides if fixed[0] else sides[::-1]
            if not set(steady[0][place]) <= {value for one in varying for value in one[place]}:
                return True
    return False


def _changed(found: dict, old: tuple[str, ...], new: tuple[str, ...]) -> dict:
    return found | {
        "verdict": CHANGED,
        "requests_before": len(old),
        "requests_after": len(new),
        "characters_before": sum(map(_size, old)),
        "characters_after": sum(map(_size, new)),
        # Without requests on one side, every part differs, which says nothing.
        "differs_in": _differing_parts(old, new) if old and new else ["number of requests"],
    }


def _size(text: str) -> int:
    """Count the characters of a request's text and of the tools that it describes."""
    request = json.loads(text)
    tools = request.get("tools")
    return request_size(request) + (len(json.dumps(tools)) if tools else 0)


def _differing_parts(old: tuple[str, ...], new: tuple[str, ...]) -> list[str]:
    """Name the parts of the requests that are not the same in both versions."""
    def part(requests: tuple[str, ...], name: str) -> list[str]:
        return sorted(json.dumps(json.loads(t).get(name), sort_keys=True) for t in requests)

    names = {name for text in (*old, *new) for name in json.loads(text)}
    found = [name for name in sorted(names) if part(old, name) != part(new, name)]
    return found + (["number of requests"] if len(old) != len(new) else [])


def _combine(found: list[dict]) -> dict:
    """Join the results of several orders of the tools.

    A change seen once is a change. Otherwise one failure or one undecided order
    keeps the job from counting as unchanged.
    """
    worst = next(
        one
        for verdict in (CHANGED, FAILED, UNDECIDABLE, SAME)
        for one in found
        if one["verdict"] == verdict
    )
    return worst | {
        "errors": list(dict.fromkeys(e for one in found for e in one["errors"])),
        "new_requests": any(one["new_requests"] for one in found),
        "any_request": any(one["any_request"] for one in found),
    }


def _totals(result: dict) -> dict:
    jobs = result["jobs"].values()
    counts = {v: sum(job["verdict"] == v for job in jobs) for v in
              (CHANGED, SAME, UNDECIDABLE, FAILED)}  # fmt: skip
    size = {
        name: sum(job[name] for job in jobs if job["verdict"] == CHANGED)
        for name in ("requests_before", "requests_after",
                     "characters_before", "characters_after")  # fmt: skip
    }
    if counts[CHANGED]:
        verdict = CHANGED
    elif counts[SAME]:
        verdict = NO_CHANGE if counts[SAME] == len(jobs) else PARTLY
    else:
        verdict = NOT_CHECKED
    return result | {
        "differs_in": sorted({part for job in jobs for part in job.get("differs_in", [])}),
        "verdict": verdict,
        "counts": counts,
        "changed_size": size,
        "jobs_with_errors": sum(bool(job["errors"]) for job in jobs),
    }


def _client(
    config: AppConfig, method: str, records: list, order: int
) -> tuple[object, list]:
    """Return who answers, and everything that decides what it answers."""
    # Also the day, which an application may put in a prompt, and the time limit.
    day = [date.today().isoformat(), config.time_limit, ENV_DEFAULTS]
    code = [hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
            for m in (simulated, recorded)]  # fmt: skip
    if method == REPLAY:
        digest = hashlib.sha256(json.dumps(sorted(records)).encode()).hexdigest()
        return recorded.RecordedClaude(records), [method, digest, code, day]
    # Always the same text: without one, the length of a simulated answer depends
    # on the whole request, and so on the names of temporary folders.
    reply = config.simulated_reply
    if reply is None:
        reply = "word " * 200
    if method == TOOLS:
        client = simulated.ToolCallingClaude(reply=reply, order=order, output_tokens=1)
    else:
        client = simulated.SimulatedClaude(reply=reply, output_tokens=1)
    # Simulated costs count against the limit of the check's database. Keep them tiny.
    client.usage = lambda request: {"input_tokens": 1, "output_tokens": 1}
    return client, [method, order, reply, code, day]


def _run_number(identity: list, repeat: int) -> int:
    digest = hashlib.sha256(json.dumps([identity, repeat]).encode()).hexdigest()
    return int(digest[:15], 16) + 1  # SQLite holds whole numbers below 2**63.


def _outcome(runs: Mapping[str, SavedRun], using: Rules) -> Outcome:
    """Reduce one run of a version. using leaves ids and clock values in the requests."""
    requests, results, broken, problems, clocks = {}, {}, {}, {}, {}
    silent, unrecorded = set(), set()
    for job, saved in runs.items():
        run = saved.run
        found = []
        for request in saved.requests:
            values: list[str] = []
            text = json.dumps(take_values(normalized(request, using), values), sort_keys=True)
            found.append((text, tuple(values)))
        clocks[job] = tuple(found)
        requests[job] = tuple(sorted(text for text, _ in found))
        results[job] = run.result
        if run.exit_code == 0 and not run.timed_out and not run.requests:
            silent.add(job)  # Its only "problem" is that there was no request.
        elif run.problem:
            problems[job] = run.problem
        if not saved.counts and run.request_keys:
            broken[job] = run.problem or "did not finish"
        elif not saved.counts:
            requests[job] = ()
        if any((call.call_id or "").startswith(recorded.MISSING_ID) for call in saved.trace.calls):
            unrecorded.add(job)
    return Outcome(requests, results, broken, problems, clocks,
                   frozenset(silent), frozenset(unrecorded))  # fmt: skip
