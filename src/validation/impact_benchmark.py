"""Experiment 7, part 1: which commands of PR-Agent can a pull request affect?

The method and criteria are fixed in docs/experiments/07-code-impact/protocol.md.

    uv run python -m validation.impact_benchmark --candidates     list the pull requests, free
    uv run python -m validation.impact_benchmark --collect 0/3    rehearse, free (0/3, 1/3, 2/3)
    uv run python -m validation.impact_benchmark --select         choose the pull requests, free
    uv run python -m validation.impact_benchmark --more           list older prompt changes, free
    uv run python -m validation.impact_benchmark --collect 0/3    again, for these
    uv run python -m validation.impact_benchmark --extend         add those that count, free
    uv run python -m validation.impact_benchmark --ask --approved 1.20    PAID: ask the AI
    uv run python -m validation.impact_benchmark --grade          free
"""

import argparse
import json
import math
import re
import sqlite3
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np

import validation.__main__ as validation
from foresight import app_config
from foresight.code_impact import (
    Change,
    changed_code,
    group_jobs,
    read_path,
    statically_affected,
)
from foresight.impact_analysis import (
    GroupImpact,
    Impact,
    affected_jobs,
    analyse,
    build_request,
)
from foresight.ledger import DEFAULT_PATH, Ledger, format_dollars
from foresight.recorder import Recorder
from foresight.rehearsal import rehearse
from foresight.runner import database_lock
from foresight.versions import _git, prepare

EXPERIMENT = "code-impact-analysis"
APP = "pr-agent-suite"
COMMANDS = ("describe", "improve", "review")
DIFFS = ("react-37262", "nextjs-103620", "django-22485")  # Small, medium and large.
ORIGINAL = "42153f226614617cb2c2565fa4b2ffbe12b84eb7"
JSON_SINCE = "f2ac91bc"  # Pull request #4730: before it, only review could write JSON.
NEWEST, OLDER = "ed3ae0eb", 150  # Pull request #5025, and how many candidates before #4730.
PROMPTS = (
    "pr_agent/settings/pr_reviewer_prompts.toml", "pr_agent/settings/pr_description_prompts.toml",
    "pr_agent/settings/code_suggestions/",
)  # fmt: skip
MORE = 25  # Older pull requests that change one of these prompts.
PART_2 = {"improve-runs-review": "ad85fcd5", "fixes": "cc014f5f"}
AFFECTED, UNAFFECTED, SEED = 14, 12, 0
SAFE, USEFUL, BETTER_BY = 0.95, 0.60, 0.20  # Criteria 1 and 2.


@dataclass(frozen=True)
class Paths:
    project: Path

    @property
    def data(self) -> Path:
        return self.project / "data" / "impact-benchmark"

    @property
    def repository(self) -> Path:
        return self.project / "data" / "apps" / APP / "source.git"

    @property
    def plan(self) -> Path:
        return self.data / "plan.json"

    @property
    def answers(self) -> Path:
        return self.data / "answers.json"


def job_ids() -> list[str]:
    return [f"{command}--{diff}.json" for diff in DIFFS for command in COMMANDS]


def command_of(job: str) -> str:
    return job.partition("--")[0]


# --- Collecting the truth ---


def is_candidate(files: Iterable[str], executed: set[str]) -> bool:
    """Say whether a pull request changes an executed file, a setting or a prompt."""
    # The folder commands/ was named tools/ before pull request #4838.
    files = {file.replace("pr_agent/tools/", "pr_agent/commands/") for file in files}
    return any(
        file in executed or (file.startswith("pr_agent/settings/") and "/i18n/" not in file)
        for file in files
    )


def candidates(paths: Paths) -> list[dict]:
    """List the candidates, newest first, and save them once."""
    target = paths.data / "candidates.json"
    if target.exists():
        raise SystemExit(f"The list exists already: {target}")
    trace = json.loads((paths.data / "executed-files.json").read_text(encoding="utf-8"))
    log = _git(paths.repository, "log", "--first-parent", "--no-merges", "--name-only",
               "--format=%x00%H %P%x00%as %s%x00", NEWEST)  # fmt: skip
    found, older = [], None
    fields = log.split("\0")[1:]
    for hashes, title, files in zip(*[iter(fields)] * 3):
        commit, parent = hashes.split()
        if commit.startswith(JSON_SINCE):
            older = len(found)
        if is_candidate(files.split(), set(trace)):
            found.append({"commit": commit, "parent": parent, "title": title,
                          "plain": older is not None})  # fmt: skip
        if older is not None and len(found) == older + OLDER:
            break
    target.write_text(json.dumps(found, indent=1), encoding="utf-8")
    return found


def more_candidates(paths: Paths) -> list[dict]:
    """List the pull requests before the candidates that change a prompt, and save them once."""
    target = paths.data / "more-candidates.json"
    if target.exists():
        raise SystemExit(f"The list exists already: {target}")
    last = json.loads((paths.data / "candidates.json").read_text(encoding="utf-8"))[-1]
    log = _git(paths.repository, "log", "--first-parent", "--no-merges", f"-{MORE}",
               "--format=%H %P %as %s", last["parent"], "--", *PROMPTS)  # fmt: skip
    found = []
    for line in log.splitlines():
        commit, parent, title = line.split(" ", 2)
        found.append({"commit": commit, "parent": parent, "title": title, "plain": True})
    target.write_text(json.dumps(found, indent=1), encoding="utf-8")
    return found


def extend(paths: Paths) -> dict:
    """Add the older pull requests that change a request to the plan, before any answer."""
    plan = json.loads(paths.plan.read_text(encoding="utf-8"))
    if "more" in plan or paths.answers.exists() or paths.answers.with_suffix(".partial").exists():
        raise SystemExit("The plan was extended already, or answers exist.")
    rehearsals, unusable, found = read_rehearsals(paths), [], []
    listed = json.loads((paths.data / "more-candidates.json").read_text(encoding="utf-8"))
    for one in listed:
        commands = truth(*(rehearsals.get((True, one[k][:12])) for k in ("parent", "commit")))
        if commands is None:
            unusable.append(one["commit"])
        elif commands:
            found.append(one | {"affected": commands})
    free = AFFECTED - sum(bool(one["affected"]) for one in plan["part_1"])
    plan["more"] = {"candidates": len(listed), "unusable": unusable, "affected": len(found)}
    plan["part_1"] += found[:free]
    paths.plan.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    return plan


def packages_of(paths: Paths, commit: str) -> Path:
    """Install the packages of an older version, once, and return their folder."""
    config = app_config.load(paths.project / "apps" / f"{APP}.toml")
    # These versions fail without the optional packages of the Git providers.
    older = replace(config, repository=str(paths.repository),
                    install=("uv", "sync", "--frozen", "--no-dev", "--extra", "all"),
                    versions={"older": app_config.Version("older", commit, {})})  # fmt: skip
    return prepare(older, "older", paths.data / "older-packages") / ".venv"


def write_config(
    paths: Paths, commits: list[str], *, plain: bool, packages: Path | None = None
) -> Path:
    """Write a configuration with these versions. They share one set of packages."""
    text = (paths.project / "apps" / f"{APP}.toml").read_text(encoding="utf-8")
    text = text.partition("[versions.")[0]
    name = "more" if packages else "plain" if plain else "json"
    packages = packages or paths.repository.parent / ORIGINAL / ".venv"
    trace = paths.project / "src" / "foresight" / "path_trace"
    changes = {
        'repository = "https://github.com/The-PR-Agent/pr-agent.git"':
            f'repository = "{paths.repository}"',
        'install = ["uv", "sync", "--frozen", "--no-dev"]':
            f'install = ["/bin/ln", "-s", "{packages}", ".venv"]',
        "{config_dir}": str(paths.project / "apps"),
        'fingerprint_files = ["pr-agent-suite/driver.py"]': "",
        "../data/apps": str(paths.project / "data" / "apps"),
        "[env]": f'[env]\nPYTHONPATH = "{trace}:{{source}}"\nFORESIGHT_TRACE_ROOT = "{{source}}"',
    }  # fmt: skip
    if plain:
        changes['"{output_dir}", "{source}",'] = '"{output_dir}", "{source}", "plain",'
    for old, new in changes.items():
        if text.count(old) != 1:
            raise SystemExit(f"{APP}.toml does not contain {old!r} exactly once.")
        text = text.replace(old, new)
    text += "".join(f'[versions.c{commit[:12]}]\ncommit = "{commit}"\n' for commit in commits)
    target = paths.data / f"{name}.toml"
    target.write_text(text, encoding="utf-8")
    return target


def collect(paths: Paths, part: int, parts: int, say=print) -> None:
    """Rehearse one part of the versions. Finished rehearsals are not repeated."""
    candidates = json.loads((paths.data / "candidates.json").read_text(encoding="utf-8"))
    more = paths.data / "more-candidates.json"
    older = json.loads(more.read_text(encoding="utf-8")) if more.exists() else []
    # After the plan is made, only the older ones are still missing.
    sets = [("more", older)] if paths.plan.exists() else [
        ("json", [c for c in candidates if not c["plain"]]),
        ("plain", [c for c in candidates if c["plain"]]),
    ]  # fmt: skip
    for kind, chosen in sets:
        plain = kind != "json"
        commits = list(dict.fromkeys(x for c in chosen for x in (c["parent"], c["commit"])))
        # The original's packages are too new for the oldest versions.
        packages = packages_of(paths, chosen[0]["commit"]) if kind == "more" else None
        config = app_config.load(write_config(paths, commits, plain=plain, packages=packages))
        name = f"{kind}-{part}"
        for commit in commits[part::parts]:
            try:
                rehearse(config, [f"c{commit[:12]}"], job_ids(), workers=3,
                         database=paths.data / f"{name}.db", apps_root=paths.data / name)  # fmt: skip
            except Exception as error:  # One broken version does not stop the others.
                say(f"{commit[:12]}: {type(error).__name__}: {str(error)[:200]}")


@dataclass(frozen=True)
class Rehearsed:
    requests: dict[str, tuple[str, ...]]  # Job -> what it sent, normalized and sorted.
    results: dict[str, str | None]  # Job -> the saved execution path.
    broken: set[str]  # Jobs with a request that was not answered in full.


def normalized(request_json: str) -> str:
    """Remove what differs between two equal runs: dates."""
    return re.sub(r"\d{4}-\d\d-\d\d", "<date>", request_json)


def read_rehearsals(paths: Paths) -> dict[tuple[bool, str], Rehearsed]:
    """Read every rehearsal, by (plain, first 12 characters of the commit)."""
    found: dict = {}
    for database in sorted(paths.data.glob("*-?.db")):
        plain = not database.name.startswith("json")
        with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as db:
            texts = dict(db.execute("SELECT request_key, request_json FROM requests"))
            for version, job, keys, result, counted in db.execute(
                "SELECT version, job_id, request_keys, result, counted FROM app_runs"
            ):
                one = found.setdefault((plain, version[1:13]), Rehearsed({}, {}, set()))
                one.requests[job] = tuple(
                    sorted(normalized(texts[key]) for key in json.loads(keys))
                )
                one.results[job] = result
                if json.loads(keys) and not counted:
                    one.broken.add(job)
    return found


def truth(before: Rehearsed | None, after: Rehearsed | None) -> list[str] | None:
    """Return the commands whose requests differ, or None if a job sent no request."""
    for one in (before, after):
        if one is None or set(one.requests) != set(job_ids()) or one.broken:
            raise SystemExit("A rehearsal is missing or was cut short. Collect again first.")
        if not all(one.requests.values()):
            return None
    return sorted({command_of(j) for j in job_ids() if before.requests[j] != after.requests[j]})


# --- Choosing ---


def select(paths: Paths) -> dict:
    """Choose the pull requests by the rule of the protocol, and save the plan once."""
    if paths.plan.exists():
        raise SystemExit(f"The plan exists already: {paths.plan}")
    candidates = json.loads((paths.data / "candidates.json").read_text(encoding="utf-8"))
    rehearsals = read_rehearsals(paths)
    unusable, by_truth = [], {True: [], False: []}
    for one in candidates:
        before, after = (rehearsals.get((one["plain"], one[k][:12])) for k in ("parent", "commit"))
        commands = truth(before, after)
        if commands is None:
            unusable.append(one["commit"])
        else:
            by_truth[bool(commands)].append(one | {"affected": commands})
    part_2 = tuple(PART_2.values())
    free = {k: [c for c in v if not c["commit"].startswith(part_2)] for k, v in by_truth.items()}
    drawn = np.random.default_rng(SEED).permutation(len(free[False]))[:UNAFFECTED]
    plan = {
        "candidates": len(candidates),
        "unusable": unusable,
        "commands_affected": [
            sum(len(c["affected"]) == n for v in by_truth.values() for c in v) for n in range(4)
        ],
        "part_1": free[True][:AFFECTED] + [free[False][i] for i in sorted(drawn)],
        "part_2": [c for v in by_truth.values() for c in v if c["commit"].startswith(part_2)],
    }
    paths.plan.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    return plan


# --- Asking ---


@dataclass(frozen=True)
class Question:
    """What is known about a pull request before the AI is asked."""

    change: Change
    groups: list[list[str]]
    static: list[str]  # Commands affected according to static analysis only.
    request: dict | None  # None if no changed code can be reached: no AI is needed.


def question(paths: Paths, one: dict, before: Rehearsed) -> Question:
    """Prepare the request from the old version's rehearsal. The new one's is not used."""
    code = {job: read_path(before.results[job]) for job in job_ids()}
    change = changed_code(
        paths.repository, one["parent"], one["commit"], frozenset().union(*code.values())
    )
    groups = group_jobs(code)
    static = sorted({command_of(job) for job in statically_affected(change, code)})
    if change.empty:
        return Question(change, groups, static, None)
    folder = paths.project / "data" / "apps" / APP / "jobs"
    inputs = {job: (folder / job).read_text(encoding="utf-8") for job in job_ids()}
    counts = {job: len(before.requests[job]) for job in job_ids()}
    return Question(change, groups, static, build_request(change, groups, code, inputs, counts))


def questions(paths: Paths) -> list[tuple[dict, Question]]:
    plan = json.loads(paths.plan.read_text(encoding="utf-8"))
    rehearsals = read_rehearsals(paths)
    listed = plan["part_1"] + plan["part_2"]
    with ThreadPoolExecutor(3) as pool:
        found = pool.map(
            lambda one: question(paths, one, rehearsals[one["plain"], one["parent"][:12]]), listed
        )
        return list(zip(listed, found))


def nothing(count: int) -> Impact:
    """The answer when no changed code can be reached."""
    reason = "No job executes the changed code, and no executed code refers to it."
    return Impact((GroupImpact("none", "none", False, reason),) * count, reason, None, 0)


def ask(paths: Paths, approved: str, client=None, database=DEFAULT_PATH, say=print) -> None:
    """Ask about every pull request of the plan. Saved answers are reused, never replaced."""
    asked = questions(paths)
    saved = {}
    unfinished = paths.answers.with_suffix(".partial")
    with database_lock(database):
        ledger = Ledger(database)
        try:
            recorder = Recorder(
                ledger, experiment=EXPERIMENT, allow_paid_calls=True, approved_dollars=approved,
                client=client,
            )  # fmt: skip
            for one, q in asked:
                found = (
                    analyse(recorder, APP, one["commit"][:12], q.request, len(q.groups))
                    if q.request
                    else nothing(len(q.groups))
                )
                affected = affected_jobs(q.change, q.groups, found)
                saved[one["commit"]] = {
                    "title": one["title"],
                    "asked": q.request is not None,
                    "all_lines": q.change.all_lines,
                    "kept_lines": q.change.kept_lines,
                    "cut": q.change.cut,
                    "groups": q.groups,
                    "static": q.static,
                    "ai": sorted({command_of(job) for job in affected}),
                    "impact": asdict(found),
                }
                say(f"{one['commit'][:8]} {format_dollars(found.cost)} {one['title'][:70]}")
        finally:
            ledger.close()
            unfinished.write_text(json.dumps(saved, indent=1), encoding="utf-8")
    unfinished.replace(paths.answers)  # Only if every pull request has its answer.


# --- Grading ---


def wilson(right: int, count: int) -> tuple[float, float]:
    """The 95% range of a share."""
    if not count:
        return 0.0, 1.0
    z, share = 1.96, right / count
    middle = (share + z**2 / (2 * count)) / (1 + z**2 / count)
    reach = z / (1 + z**2 / count) * math.sqrt(share * (1 - share) / count + z**2 / (4 * count**2))
    return max(0.0, middle - reach), min(1.0, middle + reach)


def count(listed: list[dict], answers: dict, method: str) -> dict:
    """Count the affected commands that were found, and the unaffected ones released."""
    found = missed = released = alarms = 0
    for one in listed:
        said = set(COMMANDS) if method == "every" else set(answers[one["commit"]][method])
        real = set(one["affected"])
        found += len(real & said)
        missed += len(real - said)
        alarms += len(said - real)
        released += len(set(COMMANDS) - real - said)
    return {"found": found, "affected": found + missed,
            "released": released, "unaffected": released + alarms}  # fmt: skip


def grade(paths: Paths) -> tuple[dict, str]:
    plan = json.loads(paths.plan.read_text(encoding="utf-8"))
    answers = json.loads(paths.answers.read_text(encoding="utf-8"))
    listed = plan["part_1"]
    results = {method: count(listed, answers, method) for method in ("ai", "static", "every")}
    share = lambda r, a, b: r[a] / r[b] if r[b] else 0.0
    ai, static = results["ai"], results["static"]
    released = share(ai, "released", "unaffected")
    results["safe"] = share(ai, "found", "affected") >= SAFE
    more = ai["released"] - static["released"]
    # The tolerance keeps rounding from turning exactly 20 points into fewer.
    results["useful"] = released >= USEFUL and more >= BETTER_BY * ai["unaffected"] - 1e-9
    own = [answers[one["commit"]] for one in listed]
    cost = sum(a["impact"]["cost"] for a in own)
    lines = [
        f"Candidates: {plan['candidates']}, unusable: {len(plan['unusable'])}",
        "Pull requests that change the requests of 0, 1, 2 and 3 commands: "
        + ", ".join(map(str, plan["commands_affected"])),
        f"Older prompt changes: {plan.get('more', 'none')}",
        f"Pull requests in part 1: {len(listed)}. AI cost: {format_dollars(cost)}",
        "No AI needed: {}, unusable answers: {}, code cut: {}".format(
            sum(not a["asked"] for a in own), sum(a["impact"]["groups"] is None for a in own),
            sum(a["cut"] for a in own),
        ), "",
    ]  # fmt: skip
    methods = (("ai", "AI analysis"), ("static", "Static only"), ("every", "Every command"))

    def show(counts: dict) -> None:
        for method, name in methods:
            r, parts = counts[method], []
            for a, b in (("found", "affected"), ("released", "unaffected")):
                low, high = wilson(r[a], r[b])
                parts.append(f"{b} {a} {r[a]}/{r[b]} = {share(r, a, b):.0%} ({low:.0%}-{high:.0%})")
            lines.append(f"{name}: " + "; ".join(parts))

    show(results)
    if "more" in plan:
        older = json.loads((paths.data / "more-candidates.json").read_text(encoding="utf-8"))
        older = {one["commit"] for one in older}
        first = [one for one in listed if one["commit"] not in older]
        results["without_older"] = {method: count(first, answers, method) for method, _ in methods}
        lines += ["", f"Without the {len(listed) - len(first)} added older pull requests:"]
        show(results["without_older"])
    lines += ["", f"Criterion 1, safe: {'met' if results['safe'] else 'NOT met'}",
              f"Criterion 2, useful: {'met' if results['useful'] else 'NOT met'}", ""]  # fmt: skip
    for one in listed + plan["part_2"]:
        a = answers[one["commit"]]
        names = lambda commands: ",".join(commands) or "-"
        lines.append(
            f"{one['commit'][:8]} truth {names(one['affected'])} | AI {names(a['ai'])} | static "
            f"{names(a['static'])} | {a['kept_lines']} lines | {one['title'][:60]}"
        )
    return results, "\n".join(lines)


def main(argv: list[str] | None = None, *, project: Path = validation.PROJECT) -> int:
    parser = argparse.ArgumentParser(prog="python -m validation.impact_benchmark")
    parser.add_argument("--candidates", action="store_true")
    parser.add_argument("--collect", metavar="PART/PARTS")
    parser.add_argument("--select", action="store_true")
    parser.add_argument("--more", action="store_true")
    parser.add_argument("--extend", action="store_true")
    parser.add_argument("--ask", action="store_true", help="PAID")
    parser.add_argument("--approved", help="dollars approved for --ask")
    parser.add_argument("--grade", action="store_true")
    chosen = parser.parse_args(argv)
    paths = Paths(project)
    if chosen.candidates:
        print(len(candidates(paths)), "candidates")
    if chosen.more:
        print(len(more_candidates(paths)), "older candidates")
    if chosen.collect:
        part, parts = map(int, chosen.collect.split("/"))
        collect(paths, part, parts)
    if chosen.select:
        plan = select(paths)
        print(json.dumps({k: plan[k] for k in ("candidates", "commands_affected")}))
        for one in plan["part_1"] + plan["part_2"]:
            print(one["commit"][:8], one["affected"], one["title"][:80])
    if chosen.extend:
        plan = extend(paths)
        print(plan["more"])
        for one in plan["part_1"]:
            print(one["commit"][:8], one["affected"], one["title"][:80])
    if chosen.ask:
        if not chosen.approved:
            parser.error("--ask needs --approved")
        ask(paths, chosen.approved)
    if chosen.grade:
        results, text = grade(paths)
        print(text)
        folder = project / "data" / "results"
        (folder / "impact-benchmark.json").write_text(json.dumps(results, indent=1))
        (folder / "impact-benchmark.txt").write_text(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
