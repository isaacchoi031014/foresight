"""Experiment 8: is AI code analysis more useful than the basic rehearsal for agents?

The method and criteria are fixed in docs/experiments/08-agent-code-impact/protocol.md.

    uv run python -m validation.agent_impact --candidates        run the original, list them, free
    uv run python -m validation.agent_impact --collect 0/2       rehearse and replay twice, free
    uv run python -m validation.agent_impact --select            truth and selection, free
    uv run python -m validation.agent_impact --more-jobs 0/2     replay 20 further jobs, free
    uv run python -m validation.agent_impact --ask --approved 1.00    PAID: ask the AI
    uv run python -m validation.agent_impact --grade             free
"""

import argparse
import json
import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

import validation.__main__ as validation
from foresight import app_config
from foresight.code_impact import changed_code, group_jobs, read_path, statically_affected
from foresight.impact_analysis import affected_jobs, analyse, build_request
from foresight.ledger import DEFAULT_PATH, BudgetExceeded, Ledger, format_dollars
from foresight.prices import from_dollars
from foresight.recorded import RecordedClaude
from foresight.recorder import Recorder
from foresight.rehearsal import rehearse
from foresight.runner import database_lock
from foresight.simulated import ToolCallingClaude
from foresight.versions import _git, prepare
from validation.impact_benchmark import Question, nothing, wilson

EXPERIMENT = "agent-code-impact"
HARD_CAP = "1.00"  # Dollars, for --ask.
ORDERS = 5  # Further orders of the tools in the rehearsal that calls tools.
# PaperQA registers a paper only if the answer to its first request looks like a citation.
TOOL_REPLY = 'Doe, Jane. "A Study of Examples." Journal of Examples, 2020.'
ORIGINALS = {
    "gptme": "4ac96251014f69cec9286491e77171e15a133693",
    "paper-qa": "565cbb131723a6bcb12437dd67441c6ddc420d5b",
}
PACKAGES = {"gptme": "gptme/", "paper-qa": "src/paperqa/"}
# PaperQA's pull requests from #1129 on do not start with the original's packages. All its
# versions therefore get those of the last candidate, with which the original's replay
# sends the same requests as with its own.
NEWER_PACKAGES = {"paper-qa": "05b10897158578f8eec85df75a004e34ad051b2b"}
SOURCE_PATHS = {"gptme": ("",), "paper-qa": ("/src", "/packages/paper-qa-pypdf/src")}
GENERATED = ("src/paperqa/version.py", "packages/paper-qa-pypdf/src/paperqa_pypdf/version.py")
RANKS = (5, 15, 25, 35, 45, 55)
CANDIDATES, HIDDEN, VISIBLE, NONE, SEED, FURTHER = 40, 8, 3, 6, 0, 20
FOUND, RELEASED, FEWEST, NAMED = 0.80, 0.60, 5, 3  # The criteria.
MODES, RUNS = ("basic", "replay"), (1, 2)  # Every version is run twice.
WORKERS = 3  # Two parts at once make 6 jobs.
METHODS = (("ai", "AI analysis"), ("basic", "Basic rehearsal"), ("static", "Static only"),
           ("either", "Basic rehearsal or AI"))  # fmt: skip


@dataclass(frozen=True)
class Paths:
    project: Path

    @property
    def data(self) -> Path:
        return self.project / "data" / "agent-impact"

    def repository(self, app: str) -> Path:
        return self.project / "data" / "apps" / app / "source.git"

    def jobs(self, app: str) -> Path:
        return self.project / "data" / "apps" / app / "jobs"

    @property
    def candidates(self) -> Path:
        return self.data / "candidates.json"

    @property
    def plan(self) -> Path:
        return self.data / "plan.json"

    @property
    def answers(self) -> Path:
        return self.data / "answers.json"

    @property
    def main_database(self) -> Path:
        return self.project / "data" / "foresight.db"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=1), encoding="utf-8")


# --- Jobs and configurations ---


def recorded_counts(database: Path, app: str) -> dict[str, int]:
    """Return the number of requests of each job's original run in experiment 5."""
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as db:
        return dict(db.execute(
            "SELECT job_id, requests FROM app_runs WHERE app = ? AND run_number = 1"
            " AND substr(version, 1, 9) = 'original@'", (app,),
        ))  # fmt: skip


def six_jobs(counts: dict[str, int]) -> list[str]:
    ordered = sorted(counts, key=lambda job: (counts[job], job))
    return [ordered[rank - 1] for rank in RANKS]


def further_jobs(counts: dict[str, int]) -> list[str]:
    others = sorted(set(counts) - set(six_jobs(counts)))
    drawn = np.random.default_rng(SEED).permutation(len(others))[:FURTHER]
    return [others[i] for i in sorted(drawn)]


def _replaced(text: str, changes: dict[str, str], where: str) -> str:
    for old, new in changes.items():
        if text.count(old) != 1:
            raise SystemExit(f"{where} does not contain {old!r} exactly once.")
        text = text.replace(old, new)
    return text


def _write_if_changed(path: Path, text: str) -> None:
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")


def packages_of(paths: Paths, app: str) -> Path:
    """Return the folder of the installed packages that all versions of an application share."""
    if app in NEWER_PACKAGES:
        return paths.data / "packages" / app / NEWER_PACKAGES[app] / ".venv"
    return paths.project / "data" / "apps" / app / ORIGINALS[app] / ".venv"


def install_packages(paths: Paths) -> None:
    """Install the newer packages once. This costs nothing."""
    for app, commit in NEWER_PACKAGES.items():
        config = app_config.load(paths.project / "apps" / f"{app}.toml")
        newer = replace(config, repository=str(paths.repository(app)),
                        versions={"newer": app_config.Version("newer", commit, {})})  # fmt: skip
        prepare(newer, "newer", paths.data / "packages")


def write_config(paths: Paths, app: str, commits: list[str], name: str) -> Path:
    """Write a configuration with these versions. They share one set of packages.

    Each version's own source comes first on Python's path, so that it is imported
    instead of the one which the shared packages also point to.
    """
    apps = paths.project / "apps"
    original = paths.project / "data" / "apps" / app / ORIGINALS[app]
    trace = paths.project / "src" / "foresight" / "path_trace"
    wrapper = paths.project / "src" / "validation" / "agent_impact_wrap.py"
    text = (apps / f"{app}.toml").read_text(encoding="utf-8").partition("[versions.")[0]
    packages = packages_of(paths, app)
    install = f"/bin/ln -s '{packages}' .venv"
    if app == "paper-qa":  # Files that installation generates.
        for file in GENERATED:
            install += f" && /bin/cp '{original / file}' '{file}'"
    start = ["{source}/.venv/bin/python", "-I", "-B", str(wrapper), "{output_dir}"]
    program = (
        [*start, "{source}/.venv/bin/python", "-I", "-B", f"{apps}/gptme/driver.py",
         "{input}", "{output_dir}", "{source}"]
        if app == "gptme"
        else [*start, "{source}/.venv/bin/python", f"{apps}/paper-qa/run_job.py",
              "{input}", "{output_dir}"]
    )  # fmt: skip
    lines = text.split("\n")
    first = next(i for i, line in enumerate(lines) if line.startswith("install = "))
    last = next(i for i, line in enumerate(lines) if line.startswith("time_limit_seconds"))
    lines[first:last] = [f"install = {json.dumps(['/bin/sh', '-c', install])}",
                         f"run = {json.dumps(program)}"]  # fmt: skip
    repository = next(line for line in lines if line.startswith("repository = "))
    text = "\n".join(line for line in lines if not line.startswith("fingerprint_files"))
    source = ":".join([str(trace), *(f"{{source}}{part}" for part in SOURCE_PATHS[app])])
    changes = {
        repository: f'repository = "{paths.repository(app)}"',
        f'folder = "../data/apps/{app}/jobs"': f'folder = "{paths.jobs(app)}"',
        "[env]": f'[env]\nPYTHONPATH = "{source}"\nFORESIGHT_TRACE_ROOT = "{{source}}"\n'
                 'FORESIGHT_TRACE_PER_PROCESS = "1"',
    }  # fmt: skip
    text = _replaced(text, changes, f"{app}.toml")
    if app == "gptme":  # The same confinement, with read access to three more places.
        profile = (apps / "confined.sb").read_text(encoding="utf-8")
        more = (f'(subpath "{{source}}") (subpath "{packages}")\n'
                f'  (subpath "{trace}") (literal "{wrapper}")')  # fmt: skip
        profile = _replaced(profile, {'(subpath "{source}")': more}, "confined.sb")
        profile = profile.replace("{config_dir}", str(apps))
        _write_if_changed(paths.data / "confined.sb", profile)
    text += "".join(f'[versions.c{commit[:12]}]\ncommit = "{commit}"\n' for commit in commits)
    target = paths.data / f"{name}.toml"
    target.write_text(text, encoding="utf-8")
    return target


# --- Running ---


def run_versions(
    paths: Paths, app: str, mode: str, commits: list[str], jobs: list[str], name: str,
    *, say=print,
) -> None:  # fmt: skip
    """Run jobs on versions with simulated or recorded answers. Finished runs are kept."""
    if not commits:
        return
    config = app_config.load(write_config(paths, app, commits, name))
    client = None
    if mode == "replay":
        client = RecordedClaude.load(paths.main_database, app, jobs)
    if mode.startswith("tools"):  # tools, or tools-1 and so on for another order.
        order = int(mode.partition("-")[2] or 0)
        client = ToolCallingClaude(reply=TOOL_REPLY, order=order)
    for commit in commits:
        try:
            rehearse(config, [f"c{commit[:12]}"], jobs, workers=WORKERS, client=client,
                     database=paths.data / f"{name}.db",
                     apps_root=paths.data / "apps")  # fmt: skip
        except Exception as error:  # One broken version does not stop the others.
            reason = f"{type(error).__name__}: {str(error)[-300:]}"
            say(f"{app} {commit[:12]}: {reason}")
            with open(paths.data / f"{name}.errors", "a", encoding="utf-8") as file:
                file.write(json.dumps([commit, reason]) + "\n")


# --- Reading and normalizing ---

_RULES = tuple(
    (re.compile(pattern), replacement)
    for pattern, replacement in (
        # The folder of the version's own checkout.
        (r"[^\s\"'`:=()]*/data/agent-impact/apps/[\w-]+/[0-9a-f]{40}", "<source>"),
        # A tool can show the folder's name cut short, as foresight-1a2b3c...
        (r"foresight-[0-9a-f]{1,16}(?![0-9a-z_])", "foresight-<run>"),
        (r"\btmp[a-z0-9_]{8}\b", "tmp<random>"),
        (r"\d{4}-\d\d-\d\d", "<date>"),
        # As ls -l writes times.
        (r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d (\d\d:\d\d| \d{4})",
         "<ls-time>"),
        (r"\b\d\d:\d\d:\d\d(\.\d+)?", "<time>"),
        (r"\b(in|took|after|elapsed:?) \d+(\.\d+)? ?(s|ms|seconds?)\b", r"\1 <duration>"),
    )
)  # fmt: skip


def normalize_text(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def normalized(value: object) -> object:
    """Remove from every text of a request what differs between two equal runs."""
    if isinstance(value, str):
        return normalize_text(value)
    if isinstance(value, list):
        return [normalized(part) for part in value]
    if isinstance(value, dict):
        return {name: normalized(part) for name, part in value.items()}
    return value


@dataclass(frozen=True)
class Outcome:
    """What the jobs of one version sent in one run."""

    requests: dict[str, tuple[str, ...]]  # Job -> what it sent, normalized and sorted.
    results: dict[str, str | None]  # Job -> the saved execution path.
    broken: dict[str, str]  # Jobs with a request that was not answered -> why.
    problems: dict[str, str] = field(default_factory=dict)  # Every run that went wrong.


def read_runs(databases: Iterable[Path]) -> dict[str, Outcome]:
    """Read saved runs, by the first 12 characters of the commit."""
    found: dict[str, Outcome] = {}
    for database in databases:
        with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as db:
            texts = dict(db.execute("SELECT request_key, request_json FROM requests"))
            for version, job, keys, result, counted, problem in db.execute(
                "SELECT version, job_id, request_keys, result, counted, problem FROM app_runs"
                " WHERE ended_at IS NOT NULL"  # Others were interrupted.
            ):
                one = found.setdefault(version[1:13], Outcome({}, {}, {}))
                keys = json.loads(keys)
                one.requests[job] = tuple(sorted(
                    json.dumps(normalized(json.loads(texts[key])), sort_keys=True) for key in keys
                ))  # fmt: skip
                one.results[job] = result
                if problem:
                    one.problems[job] = problem
                if not counted and (keys or problem != "no model request reached the gateway"):
                    one.broken[job] = str(problem)
    return found


def runs_of(paths: Paths, app: str, mode: str, run: int) -> dict[str, Outcome]:
    return read_runs(sorted(paths.data.glob(f"{app}--{mode}{run}--*.db")))


def errors_of(paths: Paths, app: str) -> dict[str, str]:
    found = {}
    for file in sorted(paths.data.glob(f"{app}--*.errors")):
        for line in file.read_text(encoding="utf-8").splitlines():
            commit, reason = json.loads(line)
            found[commit[:12]] = reason
    return found


def unusable(one: Outcome | None, jobs: list[str]) -> str | None:
    """Say why a run of a version cannot be compared, or None if it can."""
    if one is None or set(jobs) - set(one.requests):
        return "missing"
    silent = [job for job in jobs if not one.requests[job]]
    if silent:
        why = one.problems.get(silent[0], "")[:150]
        return f"no request in {len(silent)} of {len(jobs)} jobs ({why})"
    if broken := [job for job in jobs if job in one.broken]:
        return f"a request was not answered: {one.broken[broken[0]][:150]}"
    return None


def differs(before: Outcome, after: Outcome, jobs: list[str]) -> list[str]:
    return [job for job in jobs if before.requests[job] != after.requests[job]]


def compare(before: list, after: list, jobs: list[str]) -> tuple[list[str], list[str]]:
    """Compare two runs of each version. Return the differing and the undecidable jobs.

    A job is undecidable if the two runs of one version differ in it.
    """
    unstable = sorted(set(differs(*before, jobs)) | set(differs(*after, jobs)))
    return [j for j in differs(before[0], after[0], jobs) if j not in unstable], unstable


# --- Candidates and collection ---


def is_prompt(app: str, file: str) -> bool:
    return file.startswith(PACKAGES[app]) and "prompt" in file.lower() and "/tests/" not in file


def is_candidate(app: str, files: Iterable[str], executed: set[str]) -> bool:
    """Say whether a pull request changes an executed file or a prompt file."""
    return any(file in executed or is_prompt(app, file) for file in files)


def list_candidates(paths: Paths, app: str, executed: set[str]) -> list[dict]:
    """List the first candidates after the original, oldest first."""
    log = _git(paths.repository(app), "log", "--first-parent", "--reverse", "--name-only",
               "--diff-merges=first-parent", "--format=%x00%H %P%x00%as %s%x00",
               f"{ORIGINALS[app]}..HEAD")  # fmt: skip
    found = []
    for hashes, title, files in zip(*[iter(log.split("\0")[1:])] * 3):
        commit, parent = hashes.split()[:2]
        if is_candidate(app, files.split("\n"), executed):
            found.append({"commit": commit, "parent": parent, "title": title})
        if len(found) == CANDIDATES:
            break
    return found


def candidates(paths: Paths, say=print) -> dict:
    """Run the original twice, check that the replay is faithful, and save the candidates once."""
    if paths.candidates.exists():
        raise SystemExit(f"The list exists already: {paths.candidates}")
    paths.data.mkdir(parents=True, exist_ok=True)
    install_packages(paths)
    found = {}
    for app, original in ORIGINALS.items():
        counts = recorded_counts(paths.main_database, app)
        jobs = six_jobs(counts)
        for mode in MODES:
            for run in RUNS:
                run_versions(paths, app, mode, [original], jobs, f"{app}--{mode}{run}--original",
                             say=say)  # fmt: skip
            first, second = (runs_of(paths, app, mode, n)[original[:12]] for n in RUNS)
            for job in jobs:
                say(f"{app} {mode} {job}: recorded {counts[job]} requests, now "
                    f"{len(first.requests[job])} and {len(second.requests[job])}; the two runs "
                    + ("agree" if first.requests[job] == second.requests[job] else "DIFFER"))  # fmt: skip
        replay = runs_of(paths, app, "replay", 1)[original[:12]]
        executed = {file for job in jobs for file, _ in read_path(replay.results[job])}
        found[app] = list_candidates(paths, app, executed)
        say(f"{app}: {len(executed)} executed files, {len(found[app])} candidates")
    write_json(paths.candidates, found)
    return found


def versions_of(listed: list[dict]) -> list[str]:
    return list(dict.fromkeys(x for one in listed for x in (one["parent"], one["commit"])))


def collect(paths: Paths, part: int, parts: int, say=print) -> None:
    """Rehearse and replay one part of the versions, twice each."""
    for app, listed in read_json(paths.candidates).items():
        jobs = six_jobs(recorded_counts(paths.main_database, app))
        # The original was run by --candidates.
        commits = [c for c in versions_of(listed) if c != ORIGINALS[app]][part::parts]
        for number, commit in enumerate(commits, 1):
            for mode in MODES:
                for run in RUNS:
                    run_versions(paths, app, mode, [commit], jobs, f"{app}--{mode}{run}--{part}",
                                 say=say)  # fmt: skip
            say(f"{app} part {part}: {number}/{len(commits)}")


# --- Truth and selection ---


def judge_pull_requests(
    app: str, listed: list[dict], runs: dict, errors: dict, jobs: list[str]
) -> list[dict]:
    """Add to each pull request its truth and the basic rehearsal, or why it is left out.

    runs maps (mode, run number) to the outcomes by version.
    """
    judged = []
    for one in listed:
        entry = one | {"app": app}
        sides = {"before": one["parent"][:12], "after": one["commit"][:12]}
        for mode in MODES:
            found = {}
            for side, commit in sides.items():
                found[side] = [runs[mode, n].get(commit) for n in RUNS]
                reasons = [r for r in (unusable(o, jobs) for o in found[side]) if r]
                if not reasons or "left_out" in entry:
                    continue
                reason = reasons[0]
                if reason == "missing":
                    if commit not in errors:
                        raise SystemExit(f"{app} {commit} has no run. Run --collect first.")
                    reason = errors[commit]
                entry["left_out"] = f"{mode}, {side}: {reason}"
            if "left_out" in entry:
                break
            if mode == "replay":  # Simulated answers make some applications give up.
                entry["problems"] = [
                    f"{side}, {job}: {problem[:100]}"
                    for side in sides
                    for job, problem in sorted(found[side][0].problems.items())
                    if job in jobs
                ]
            entry[mode], unstable = compare(found["before"], found["after"], jobs)
            if unstable:
                entry["left_out"] = f"undecidable ({mode}): two runs differ in {unstable}"
                break
        judged.append(entry)
    return judged


def category(one: dict) -> str:
    if not one["replay"]:
        return "none"
    return "visible" if one["basic"] else "hidden"


def choose(judged: list[dict]) -> list[dict]:
    """Draw the pull requests of one application by the rule of the protocol."""
    rng = np.random.default_rng(SEED)
    chosen = []
    for kind, most in (("hidden", HIDDEN), ("visible", VISIBLE), ("none", NONE)):
        listed = [one for one in judged if "left_out" not in one and category(one) == kind]
        if len(listed) > most:
            listed = [listed[i] for i in sorted(rng.permutation(len(listed))[:most])]
        chosen += listed
    return chosen


def tracked_path(result: str | None) -> frozenset:
    """Read an execution path without the files that installation generates, not Git."""
    return frozenset(f for f in read_path(result) if f[0] not in GENERATED)


def question(paths: Paths, one: dict, before: Outcome, jobs: list[str]) -> Question:
    """Prepare the request from the old version's replay. The new one's is not used."""
    app = one["app"]
    code = {job: tracked_path(before.results[job]) for job in jobs}
    change = changed_code(
        paths.repository(app), one["parent"], one["commit"], frozenset().union(*code.values())
    )
    groups = group_jobs(code)
    static = sorted(statically_affected(change, code))
    if change.empty:
        return Question(change, groups, static, None)
    inputs = {job: (paths.jobs(app) / job).read_text(encoding="utf-8") for job in jobs}
    counts = {job: len(before.requests[job]) for job in jobs}
    return Question(change, groups, static, build_request(change, groups, code, inputs, counts))


def questions(paths: Paths, listed: list[dict]) -> list[tuple[dict, Question]]:
    """Prepare the requests in the given order."""
    jobs = {app: six_jobs(recorded_counts(paths.main_database, app)) for app in ORIGINALS}
    before = {app: runs_of(paths, app, "replay", 1) for app in ORIGINALS}
    return [
        (one, question(paths, one, before[one["app"]][one["parent"][:12]], jobs[one["app"]]))
        for one in listed
    ]


def select(paths: Paths) -> dict:
    """Judge every candidate, choose the pull requests, and save the plan once."""
    if paths.plan.exists():
        raise SystemExit(f"The plan exists already: {paths.plan}")
    judged, chosen = [], []
    for app, listed in read_json(paths.candidates).items():
        jobs = six_jobs(recorded_counts(paths.main_database, app))
        runs = {(mode, n): runs_of(paths, app, mode, n) for mode in MODES for n in RUNS}
        own = judge_pull_requests(app, listed, runs, errors_of(paths, app), jobs)
        judged += own
        chosen += choose(own)
    # Visible effects are asked last, so that they are left out if the budget ends.
    chosen.sort(key=lambda one: category(one) == "visible")
    asked = questions(paths, chosen)
    for one, q in asked:
        one["static"] = q.static
        one["characters"] = len(json.dumps(q.request)) if q.request else 0
    plan = {"judged": judged, "chosen": [one for one, _ in asked]}
    write_json(paths.plan, plan)
    return plan


# --- Further jobs ---


def further_runs(paths: Paths, part: int, parts: int, say=print) -> None:
    """Replay 20 further jobs, twice, for every chosen pull request without an effect."""
    chosen = [one for one in read_json(paths.plan)["chosen"] if category(one) == "none"]
    for app in ORIGINALS:
        jobs = further_jobs(recorded_counts(paths.main_database, app))
        commits = versions_of([one for one in chosen if one["app"] == app])[part::parts]
        for number, commit in enumerate(commits, 1):
            for run in RUNS:
                run_versions(paths, app, "replay", [commit], jobs, f"{app}--more{run}--{part}",
                             say=say)  # fmt: skip
            say(f"{app} part {part}: {number}/{len(commits)}")


def further_results(paths: Paths, chosen: list[dict]) -> dict[str, dict]:
    """Say for each pull request without an effect which further jobs differ."""
    found = {}
    for app in ORIGINALS:
        jobs = further_jobs(recorded_counts(paths.main_database, app))
        runs = [runs_of(paths, app, "more", n) for n in RUNS]
        for one in chosen:
            if one["app"] != app or category(one) != "none":
                continue
            before, after = ([r.get(one[k][:12]) for r in runs] for k in ("parent", "commit"))
            # A job that cannot be compared is left out and counted.
            usable = [j for j in jobs if not any(unusable(o, [j]) for o in before + after)]
            differing, unstable = compare(before, after, usable) if usable else ([], [])
            found[one["commit"]] = {"compared": len(usable) - len(unstable),
                                    "differ": differing, "undecidable": unstable}  # fmt: skip
    return found


# --- A rehearsal that calls tools, added after the result was known ---


def tool_runs(paths: Paths, part: int, parts: int, say=print) -> None:
    """Rehearse PaperQA's candidates, twice, with a simulated AI that calls tools."""
    app = "paper-qa"  # gptme's tools run commands, so they need meaningful arguments.
    jobs = six_jobs(recorded_counts(paths.main_database, app))
    commits = versions_of(read_json(paths.candidates)[app])[part::parts]
    for number, commit in enumerate(commits, 1):
        for run in RUNS:
            run_versions(paths, app, "tools", [commit], jobs, f"{app}--tools{run}--{part}",
                         say=say)  # fmt: skip
        say(f"part {part}: {number}/{len(commits)}")


def tool_orders(paths: Paths, part: int, parts: int, say=print) -> str:
    """Repeat it with other orders of the tools, for the asked pull requests of PaperQA."""
    app = "paper-qa"
    jobs = six_jobs(recorded_counts(paths.main_database, app))
    chosen = [one for one in read_json(paths.plan)["chosen"] if one["app"] == app]
    for order in range(1, ORDERS + 1)[part::parts]:
        run_versions(paths, app, f"tools-{order}", versions_of(chosen), jobs,
                     f"{app}--order{order}--0", say=say)  # fmt: skip
    lines = []
    for order in range(1, ORDERS + 1):
        runs = runs_of(paths, app, "order", order)
        if any(unusable(runs.get(c[:12]), jobs) for c in versions_of(chosen)):
            lines.append(f"order {order}: not complete")
            continue
        seen = [(category(one), len(differs(runs[one["parent"][:12]], runs[one["commit"][:12]],
                                            jobs))) for one in chosen]  # fmt: skip
        hidden = [n for kind, n in seen if kind == "hidden"]
        lines.append(f"order {order}: hidden {sum(map(bool, hidden))} of {len(hidden)}, jobs "
                     f"{hidden}; false alarms {sum(n > 0 for kind, n in seen if kind == 'none')} of "
                     f"{sum(kind == 'none' for kind, _ in seen)}")  # fmt: skip
    return "\n".join(lines)


def tool_report(paths: Paths) -> str:
    """Compare what this rehearsal shows with the truth. It decides nothing."""
    app = "paper-qa"
    jobs = six_jobs(recorded_counts(paths.main_database, app))
    runs = [runs_of(paths, app, "tools", n) for n in RUNS]
    lines, found, asked = [], {}, {one["commit"] for one in read_json(paths.plan)["chosen"]}
    for one in read_json(paths.plan)["judged"]:
        if one["app"] != app or "left_out" in one:
            continue
        before, after = ([r.get(one[k][:12]) for r in runs] for k in ("parent", "commit"))
        why = next(filter(None, (unusable(o, jobs) for o in before + after)), None)
        differing, unstable = ([], []) if why else compare(before, after, jobs)
        said = f"unusable: {why}" if why else "undecidable" if unstable else (
            "yes" if differing else "-")  # fmt: skip
        found.setdefault(category(one), []).append(said)
        if said != "-" or category(one) != "none":
            lines.append(f"{one['commit'][:8]} truth {category(one)} | rehearsal with tools {said} "
                         f"({len(differing)} jobs) | asked {one['commit'] in asked} | "
                         f"{one['title'][:70]}")  # fmt: skip
    for kind, said in found.items():
        lines.append(f"{kind}: " + ", ".join(f"{s} {said.count(s)}" for s in sorted(set(said))))
    sent = [len(o.requests[j]) for o in runs[0].values() for j in jobs if j in o.requests]
    failed = sum(len(o.problems) for o in runs[0].values())
    lines.append(f"Requests per job: {min(sent)} to {max(sent)}. Jobs with a problem: {failed} "
                 f"of {len(sent)}")  # fmt: skip
    return "\n".join(lines)


# --- Asking ---


def ask(paths: Paths, approved: str, client=None, database=DEFAULT_PATH, say=print) -> None:
    """Ask about the chosen pull requests, in order. Saved answers are reused, never replaced."""
    if from_dollars(approved) > from_dollars(HARD_CAP):
        raise SystemExit(f"At most ${HARD_CAP} may be approved for this step.")
    asked = questions(paths, read_json(paths.plan)["chosen"])
    saved, spent = {}, False
    unfinished = paths.answers.with_suffix(".partial")
    with database_lock(database):
        ledger = Ledger(database)
        try:
            recorder = Recorder(ledger, experiment=EXPERIMENT, allow_paid_calls=True,
                                approved_dollars=approved, client=client)  # fmt: skip
            for one, q in asked:
                found = nothing(len(q.groups)) if q.request is None else None
                if found is None and not spent:
                    try:
                        found = analyse(recorder, one["app"], one["commit"][:12], q.request,
                                        len(q.groups))  # fmt: skip
                    except BudgetExceeded as error:
                        spent = True  # This one and the later ones are not asked.
                        say(f"The budget does not suffice: {error}")
                if found is None:
                    saved[one["commit"]] = {"unasked": True}
                    say(f"{one['commit'][:8]} not asked {one['title'][:70]}")
                    continue
                saved[one["commit"]] = {
                    "asked": q.request is not None,
                    "cut": q.change.cut,
                    "groups": q.groups,
                    "ai": sorted(affected_jobs(q.change, q.groups, found)),
                    "impact": asdict(found),
                }
                say(f"{one['commit'][:8]} {format_dollars(found.cost)} {one['title'][:70]}")
        finally:
            ledger.close()
            write_json(unfinished, saved)
    unfinished.replace(paths.answers)  # Only if nothing went wrong.


# --- Grading ---


def says(one: dict, answer: dict, method: str) -> bool:
    """Say whether a method holds that a pull request changes a request."""
    if method == "either":
        return says(one, answer, "basic") or says(one, answer, "ai")
    return bool(answer["ai"] if method == "ai" else one[method])


def count(listed: list[dict], answers: dict, method: str) -> dict:
    """Count the hidden and all effects that were found, and the pull requests released."""
    result = dict.fromkeys(
        ("hidden_found", "hidden", "found", "affected", "released", "unaffected"), 0
    )
    for one in listed:
        said = says(one, answers[one["commit"]], method)
        kind = category(one)
        if kind == "none":
            result["unaffected"] += 1
            result["released"] += not said
        else:
            result["affected"] += 1
            result["found"] += said
            if kind == "hidden":
                result["hidden"] += 1
                result["hidden_found"] += said
    return result


def verdict(ai: dict, static: dict) -> dict:
    """Apply the two criteria to the AI's counts, and compare with the static baseline."""
    finds = None  # Inconclusive.
    if ai["hidden"] >= FEWEST:
        finds = ai["hidden_found"] >= FOUND * ai["hidden"] - 1e-9
    selective = bool(ai["unaffected"]) and ai["released"] >= RELEASED * ai["unaffected"] - 1e-9
    beats = ai["hidden_found"] >= static["hidden_found"] and ai["released"] > static["released"]
    result = "inconclusive" if finds is None else "met" if finds and selective else "not shown"
    return {"finds": finds, "selective": selective, "beats_static": beats, "result": result}


def grade(paths: Paths) -> tuple[dict, str]:
    plan, answers = read_json(paths.plan), read_json(paths.answers)
    chosen = plan["chosen"]
    graded = [one for one in chosen if not answers[one["commit"]].get("unasked")]
    results, lines = {}, []
    for app in (*ORIGINALS, "both"):
        listed = [one for one in graded if app in ("both", one["app"])]
        judged = [one for one in plan["judged"] if app in ("both", one["app"])]
        usable = [one for one in judged if "left_out" not in one]
        kinds = [category(one) for one in usable]
        counts = {method: count(listed, answers, method) for method, _ in METHODS}
        results[app] = counts
        lines += [f"== {app}",
                  f"Candidates: {len(judged)}, left out: {len(judged) - len(usable)}; hidden "
                  f"{kinds.count('hidden')}, visible {kinds.count('visible')}, none "
                  f"{kinds.count('none')}. Graded: {len(listed)}"]  # fmt: skip
        reasons = [f"{one['commit'][:8]} {one['left_out']}" for one in judged if "left_out" in one]
        lines += [f"  left out: {reason}" for reason in reasons]
        for mode in MODES if app != "both" else ():
            jobs = six_jobs(recorded_counts(paths.main_database, app))
            ended = [o.problems.get(j) for o in runs_of(paths, app, mode, 1).values() for j in jobs]
            lines.append(f"  {mode}: {sum(p is not None for p in ended)} of {len(ended)} jobs of "
                         f"all versions ended with a problem {sorted(set(filter(None, ended)))[:2]}")
        for method, name in METHODS:
            r, parts = counts[method], []
            for a, b in (("hidden_found", "hidden"), ("found", "affected"),
                         ("released", "unaffected")):  # fmt: skip
                low, high = wilson(r[a], r[b])
                share = f"{r[a] / r[b]:.0%}" if r[b] else "n/a"
                parts.append(f"{a.replace('_', ' ')} {r[a]}/{r[b]} = {share} ({low:.0%}-{high:.0%})")
            if method == "basic":  # Known for every candidate.
                alarms = sum(bool(one["basic"]) for one in usable if category(one) == "none")
            elif r["unaffected"]:  # From the random sample of those without an effect.
                alarms = (1 - r["released"] / r["unaffected"]) * kinds.count("none")
            else:
                alarms = None
            r["expected_false_alarms"] = alarms
            parts.append("expected false alarms among all candidates "
                         + ("n/a" if alarms is None else f"{alarms:.1f}"))  # fmt: skip
            lines.append(f"{name}: " + "; ".join(parts))
        lines.append("")
    results["criteria"] = verdict(results["both"]["ai"], results["both"]["static"])
    results["named"] = [app for app in ORIGINALS if results[app]["ai"]["hidden"] >= NAMED]
    results["unasked"] = [one["commit"] for one in chosen if answers[one["commit"]].get("unasked")]
    results["without_ai"] = sum(answers[one["commit"]].get("asked") is False for one in chosen)
    results["cost"] = sum(a["impact"]["cost"] for a in answers.values() if "impact" in a)
    words = {None: "inconclusive", True: "met", False: "NOT met"}
    criteria = results["criteria"]
    lines += [f"Criterion 1, finds hidden effects: {words[criteria['finds']]}",
              f"Criterion 2, selective: {words[criteria['selective']]}",
              f"Result: {criteria['result']}",
              f"Better than the static baseline: {'yes' if criteria['beats_static'] else 'no'}",
              f"Applications with enough hidden effects to be named: {results['named']}",
              f"Not asked: {len(results['unasked'])}. AI cost: {format_dollars(results['cost'])}. "
              f"Decided without the AI, because no job reaches the change: {results['without_ai']}. "
              "Unusable answers: "
              f"{sum(a['impact']['groups'] is None for a in answers.values() if 'impact' in a)}",
              ""]  # fmt: skip
    for one in graded:
        a = answers[one["commit"]]
        yes = lambda said: "yes" if said else "-"
        lines.append(
            f"{one['app']} {one['commit'][:8]} truth {category(one)} | AI {yes(a['ai'])} | basic "
            f"{yes(one['basic'])} | static {yes(one['static'])} | {one['title'][:70]}"
        )
    results["further_jobs"] = further = further_results(paths, graded)
    lines += ["", f"Without an effect in six jobs, replayed with {FURTHER} further jobs. Whether "
              "a difference matches the AI's reason must be checked by hand."]  # fmt: skip
    for one in graded:
        if one["commit"] not in further:
            continue
        a, found = answers[one["commit"]], further[one["commit"]]
        lines.append(
            f"{one['commit'][:8]} AI {'flagged' if a['ai'] else 'released'}: "
            f"{len(found['differ'])} of {found['compared']} jobs differ, "
            f"{len(found['undecidable'])} undecidable"
        )
        if a["ai"] and found["differ"] and a["impact"]["groups"]:
            lines += [f"    reason: {g['reason']}" for g in a["impact"]["groups"]
                      if g["effect"] != "none"]  # fmt: skip
    return results, "\n".join(lines)


def summary(plan: dict) -> str:
    lines = []
    for app in ORIGINALS:
        judged = [one for one in plan["judged"] if one["app"] == app]
        usable = [one for one in judged if "left_out" not in one]
        kinds = [category(one) for one in usable]
        lines.append(f"{app}: {len(judged)} candidates, {len(judged) - len(usable)} left out; "
                     f"hidden {kinds.count('hidden')}, visible {kinds.count('visible')}, "
                     f"none {kinds.count('none')}; basic flags without an effect "
                     f"{sum(bool(o['basic']) for o in usable if not o['replay'])}")  # fmt: skip
        lines += [f"  left out {one['commit'][:8]}: {one['left_out']}"
                  for one in judged if "left_out" in one]  # fmt: skip
        lines += [f"  went wrong {one['commit'][:8]}: {one['problems'][:3]}"
                  for one in usable if one.get("problems")]  # fmt: skip
    for one in plan["chosen"]:
        lines.append(f"{one['app']} {one['commit'][:8]} {category(one)}: basic "
                     f"{len(one['basic'])} jobs, static {len(one['static'])} jobs, "
                     f"{one['characters']} characters | {one['title'][:80]}")  # fmt: skip
    total = sum(one["characters"] for one in plan["chosen"])
    asked = sum(bool(one["characters"]) for one in plan["chosen"])
    lines.append(f"AI requests: {asked}, {total} characters in all")
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, project: Path = validation.PROJECT) -> int:
    parser = argparse.ArgumentParser(prog="python -m validation.agent_impact")
    parser.add_argument("--candidates", action="store_true")
    parser.add_argument("--collect", metavar="PART/PARTS")
    parser.add_argument("--select", action="store_true")
    parser.add_argument("--more-jobs", metavar="PART/PARTS")
    parser.add_argument("--tools", metavar="PART/PARTS")
    parser.add_argument("--tools-report", action="store_true")
    parser.add_argument("--tool-orders", metavar="PART/PARTS")
    parser.add_argument("--ask", action="store_true", help="PAID")
    parser.add_argument("--approved", help="dollars approved for --ask")
    parser.add_argument("--grade", action="store_true")
    chosen = parser.parse_args(argv)
    paths = Paths(project)
    if chosen.candidates:
        candidates(paths)
    if chosen.collect:
        collect(paths, *map(int, chosen.collect.split("/")))
    if chosen.select:
        print(summary(select(paths)))
    if chosen.more_jobs:
        further_runs(paths, *map(int, chosen.more_jobs.split("/")))
    if chosen.tools:
        tool_runs(paths, *map(int, chosen.tools.split("/")))
    if chosen.tool_orders:
        text = tool_orders(paths, *map(int, chosen.tool_orders.split("/")))
        print(text)
        file = project / "data" / "results" / "agent-impact-tool-orders.txt"
        file.write_text(text + "\n", encoding="utf-8")
    if chosen.tools_report:
        text = tool_report(paths)
        print(text)
        file = project / "data" / "results" / "agent-impact-tools.txt"
        file.write_text(text + "\n", encoding="utf-8")
    if chosen.ask:
        if not chosen.approved:
            parser.error("--ask needs --approved")
        ask(paths, chosen.approved)
    if chosen.grade:
        results, text = grade(paths)
        print(text)
        folder = project / "data" / "results"
        write_json(folder / "agent-impact.json", results)
        (folder / "agent-impact.txt").write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
