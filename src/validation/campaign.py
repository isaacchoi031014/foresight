"""Makes the runs of the three-application test: uv run python -m validation.campaign

    check  --paid --approved-dollars 3   five jobs of each application, original only
    limit                                chooses the size and saves it with the limit
    run    --paid --approved-dollars N   the main run, then the repeat; N is the limit

--simulated FOLDER replaces the provider with a stand-in and keeps every file in
that folder. The protocol is docs/agent-apps-test.md. Every command can be
stopped and started again; finished jobs are not run or paid twice. While it
runs, only counts, time and total spending are shown, and written to the
progress file, so that no cost of a version is seen before grading.
"""

import argparse
import json
import os
import re
import signal
import sqlite3
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from foresight import app_config, evaluate, versions
from foresight import ledger as ledger_module
from foresight.__main__ import _has_requests, _interrupt
from foresight.gateway import BLOCKED, Gateway
from foresight.ledger import Ledger
from foresight.prices import PRICES, format_dollars, from_dollars
from foresight.recorder import Recorder
from foresight.rehearsal import rehearse, request_size
from foresight.runner import MAX_WORKERS, Runner, database_lock, find_run, reopen_invalid, saved_run
from foresight.simulated import SimulatedClaude
from foresight.trace import all_input
from validation import __main__ as validation
from validation.real_apps import (
    APPS,
    ORIGINAL,
    REPEAT_RUN,
    RUN,
    Paths,
    Rules,
    application_error,
    check_jobs,
    complete,
    job_list,
    model_of,
    read_runs,
    repeat_jobs,
)

CHECK_EXPERIMENT, MAIN_EXPERIMENT = "three-apps-check", "three-apps-main"
CHECK_LIMIT = 3  # Dollars, for the whole cost check.
FACTOR, LOW_FACTOR = 1.5, 1.25  # The estimate, times this, must fit to start.
LIMIT_FACTOR = 2  # The main run may cost this many times the estimate.
STOP_AFTER = 3  # Jobs in a row failed by the provider or the account.
PAUSES = (10, 30, 60)  # Seconds before a rate limit (429) is tried again.
HOLD = 60  # Seconds every request is held after a 5xx or an overload (529).


class Stopped(RuntimeError):
    """The campaign cannot go on."""


@dataclass(frozen=True)
class Setup:
    apps: dict
    paths: Paths
    rules: Rules
    client: Callable | None  # config -> a stand-in provider; None for the real one.
    apps_root: Path = versions.DEFAULT_ROOT
    workers: int = MAX_WORKERS
    pauses: tuple = PAUSES
    hold: float = HOLD


def _config(setup: Setup, app):
    config = app_config.load(setup.paths.project / app.config)
    if app.confined and config.sandbox_profile is None:
        raise Stopped(
            f"{app.config} has no sandbox_profile. {app.name} runs commands written by the "
            "model and is not run unconfined."
        )
    return config


def _gateway(setup: Setup, ledger: Ledger, config, experiment: str, dollars) -> Gateway:
    recorder = Recorder(
        ledger, experiment=experiment, allow_paid_calls=True, approved_dollars=dollars,
        client=setup.client(config) if setup.client else None,
    )  # fmt: skip
    return Gateway(recorder, pauses=setup.pauses, stop_after=STOP_AFTER, hold=setup.hold)


def _reason(halted: str) -> str:
    """Why the run stopped, without the cost of any single request."""
    if halted.startswith(BLOCKED):
        return "the spending limit was reached"
    return re.sub(r"\$[0-9.,]+", "$...", halted)


def _used(database: Path, experiment: str | None = None) -> int:
    ledger = Ledger(database)
    try:
        return ledger.amount_used(experiment)
    finally:
        ledger.close()


def _reopen(database: Path, config, version: str, jobs, run_number: int) -> int:
    """Reopen the runs refused as invalid among these jobs. Return how many."""
    label = config.label(version)
    try:
        found = [find_run(database, config.name, label, job, run_number) for job in jobs]
    except sqlite3.Error as error:
        raise Stopped(f"cannot read {database}: {error}") from None
    return sum(reopen_invalid(database, run) for run in found if run)


# --- check ---


def check(setup: Setup, approved: str, say=print, *, retry_invalid: bool = False) -> None:
    if not 0 < from_dollars(approved) <= from_dollars(CHECK_LIMIT):
        raise Stopped(f"The cost check may use at most ${CHECK_LIMIT}.")
    configs = {name: _config(setup, app) for name, app in setup.apps.items()}
    with database_lock(setup.paths.main_db):
        for config in configs.values():  # Before anything is paid.
            versions.prepare(config, ORIGINAL, setup.apps_root)
        for name, app in setup.apps.items():
            config = configs[name]
            jobs = job_list(app, setup.paths.project, config, setup.rules)
            drawn = check_jobs(jobs, setup.rules)
            if retry_invalid:
                again = _reopen(setup.paths.main_db, config, ORIGINAL, drawn, RUN)
                say(f"{name}: {again} job(s) refused as invalid will be run again.")
            ledger = Ledger(setup.paths.main_db)
            try:
                with _gateway(setup, ledger, config, CHECK_EXPERIMENT, approved) as gateway:
                    runner = Runner(config, gateway, setup.paths.main_db, apps_root=setup.apps_root)
                    batch = runner.run_jobs(
                        ORIGINAL, drawn, workers=setup.workers, input_hashes=jobs
                    )
            finally:
                ledger.close()
            _say_check(name, setup.paths.main_db, batch, len(drawn), say)
            if gateway.halted or batch.stopped:
                raise Stopped(_reason(gateway.halted or batch.stopped))
        say(f"Total spending: {format_dollars(_used(setup.paths.main_db))}")


def _say_check(name: str, database: Path, batch, drawn: int, say) -> None:
    """Show how the jobs of the cost check went, without any cost."""
    runs = batch.runs
    counted = sum(run.counted for run in runs.values())
    errors = sum(application_error(saved_run(database, run)) for run in runs.values())
    say(f"{name}: {counted} of {drawn} jobs count; application errors: {errors}")
    for job, run in sorted(runs.items()):
        if run.problem:
            say(f"  {job}: {_reason(run.problem)}")


# --- limit ---


def estimates(setup: Setup, app) -> dict[str, float]:
    """Return what each version of an application is expected to cost, in nanodollars.

    Only runs of the original are read.
    """
    config = _config(setup, app)
    jobs = job_list(app, setup.paths.project, config, setup.rules)
    found = read_runs(setup.paths.main_db, config, ORIGINAL, check_jobs(jobs, setup.rules))
    counted = {job: s for job, s in found.items() if s and s.counts}
    if not counted:
        raise Stopped(f"No job of the cost check of {app.name} counts. Run check first.")
    repeated = repeat_jobs(jobs, setup.rules)
    code, model = app.changes
    if not app.rehearsal:  # The mean cost of a job, doubled for the other model.
        mean = sum(s.used_cost for s in counted.values()) / len(counted)
        total = mean * len(jobs)
        return {ORIGINAL: total, code: total, model: 2 * total, "repeat": mean * len(repeated)}

    # PR-Agent: its requests are known from rehearsals, which cost nothing.
    rehearsed = rehearse(
        config, list(app.versions), list(jobs), database=setup.paths.rehearsal_db,  # For grading too.
        apps_root=setup.apps_root, workers=setup.workers, input_hashes=jobs,
    )  # fmt: skip
    chars = {}
    for version, saved in rehearsed.items():
        if not all(s.counts for s in saved.values()):
            raise Stopped(f"A rehearsal of {app.name} {version} failed.")
        chars[version] = {j: sum(map(request_size, s.requests)) for j, s in saved.items()}
    calls = [call for s in counted.values() for call in s.trace.calls]
    sent = sum(request_size(r) for s in counted.values() for r in s.requests)
    ratio = sum(all_input(c) for c in calls) / sent  # Billed tokens per character.
    output = sum(c.output_tokens for c in calls) / len(counted)  # Of one job.

    def cost(version: str, sizes: str, names, longer: int = 1) -> float:
        input_price, output_price = PRICES[model_of(app, config, version)]
        return sum(
            ratio * chars[sizes][j] * input_price + output * longer * output_price
            for j in names
        )

    return {
        ORIGINAL: cost(ORIGINAL, ORIGINAL, jobs),
        code: cost(code, code, jobs, longer=2),  # Its prompt asks for longer answers.
        model: cost(model, ORIGINAL, jobs),
        "repeat": cost(ORIGINAL, ORIGINAL, repeated),
    }


def _sum(parts: dict, repeat: bool) -> float:
    return sum(cost for name, cost in parts.items() if repeat or name != "repeat")


def choose(apps: dict, found: dict, remaining: int) -> dict | None:
    """Make the experiment smaller, in the fixed order, until it fits what remains."""
    steps = ((True, FACTOR, False), (False, FACTOR, False), (False, LOW_FACTOR, False),
             (False, LOW_FACTOR, True))  # fmt: skip
    for repeat, factor, drop in steps:
        names = list(found)
        if drop:
            agents = [n for n in names if not apps[n].rehearsal]
            if not agents:
                return None
            names.remove(max(agents, key=lambda n: _sum(found[n], repeat)))
        estimate = sum(_sum(found[n], repeat) for n in names)
        if factor * estimate <= remaining:
            return {"apps": names, "repeat": repeat, "factor": factor, "estimate": estimate}
    return None


def _require_checked(setup: Setup, say) -> None:
    """Refuse unless every job of the cost check has a complete run."""
    missing = []
    for name, app in setup.apps.items():
        config = _config(setup, app)
        jobs = job_list(app, setup.paths.project, config, setup.rules)
        found = read_runs(setup.paths.main_db, config, ORIGINAL, check_jobs(jobs, setup.rules))
        for job, saved in found.items():
            if not complete(saved):
                missing.append(f"{name} {job}")
            elif not saved.counts:
                say(f"Does not count, so it is left out of the estimate: {name} {job}: "
                    f"{_reason(saved.run.problem or 'does not count')}")
    if missing:
        raise Stopped(
            f"These jobs of the cost check are not complete: {', '.join(missing)}. "
            "Run check again."
        )


def limit(setup: Setup, say=print) -> dict:
    if setup.paths.plan.exists():
        raise Stopped(f"{setup.paths.plan} already exists. The limit is chosen only once.")
    with database_lock(setup.paths.main_db):
        _require_checked(setup, say)
        found = {name: estimates(setup, app) for name, app in setup.apps.items()}
        remaining = ledger_module.HARD_LIMIT - _used(setup.paths.main_db)
    chosen = choose(setup.apps, found, remaining)
    if chosen is None:
        raise Stopped("Even the smallest experiment does not fit. Nothing is run.")
    amount = min(round(LIMIT_FACTOR * chosen["estimate"]), remaining)
    amount -= amount % 1_000  # Six decimals, so that it can be typed exactly.
    plan = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "limit_dollars": f"{amount / 1_000_000_000:.6f}",
        "estimate_dollars": f"{chosen['estimate'] / 1_000_000_000:.6f}",
        "remaining_dollars": f"{remaining / 1_000_000_000:.6f}",
        "factor": chosen["factor"],
        "repeat": chosen["repeat"],
        "apps": chosen["apps"],
        "left_out": [n for n in setup.apps if n not in chosen["apps"]],
        "jobs": {},
        "versions": {},
    }
    for name in chosen["apps"]:
        app, config = setup.apps[name], _config(setup, setup.apps[name])
        plan["jobs"][name] = list(job_list(app, setup.paths.project, config, setup.rules))
        plan["versions"][name] = {v: config.label(v) for v in app.versions}
    setup.paths.plan.parent.mkdir(parents=True, exist_ok=True)
    with open(setup.paths.plan, "x", encoding="utf-8") as file:
        json.dump(plan, file, indent=1)
    say(
        f"Limit of the main run: ${plan['limit_dollars']} (estimate ${plan['estimate_dollars']}, "
        f"factor {plan['factor']}, remaining ${plan['remaining_dollars']})"
    )
    say(f"Applications: {', '.join(plan['apps'])}. Repeat: {'yes' if plan['repeat'] else 'no'}.")
    say(f"Saved {setup.paths.plan}")
    return plan


# --- run ---


class Progress:
    """The file that says how far the run is. It holds no cost of a version."""

    def __init__(self, setup: Setup, plan: dict, configs: dict):
        self.setup, self.plan, self.configs = setup, plan, configs
        path = setup.paths.progress
        earlier = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        self.before = earlier.get("elapsed_seconds", 0)
        self.started = time.monotonic()
        # Spending moves only after a whole block, also across a restart, so that
        # it never shows what one version of a block cost.
        self.spent = None
        if "total_spent" in earlier:
            self.spent = (earlier["total_spent"], earlier["main_run_spent"])
        self.limit_reached = earlier.get("limit_reached", False)  # Once true, it stays.
        self.content = {}

    def write(self, *, money: bool = False, **state) -> None:
        """Save the counts. Spending is updated only with money, between blocks."""
        database = self.setup.paths.main_db
        if money or self.spent is None:
            self.spent = (
                format_dollars(_used(database)),
                format_dollars(_used(database, MAIN_EXPERIMENT)),
            )
        counts = {}
        for name in self.plan["apps"]:
            app, config = self.setup.apps[name], self.configs[name]
            jobs = self.plan["jobs"][name]
            wanted = [(v, v, RUN, jobs) for v in app.versions]
            if self.plan["repeat"]:
                again = repeat_jobs(jobs, self.setup.rules)
                wanted.append(("repeat", ORIGINAL, REPEAT_RUN, again))
            for label, version, number, names in wanted:
                runs = [
                    find_run(database, config.name, config.label(version), job, number)
                    for job in names
                ]
                done = [r for r in runs if r and not r.cut_short]
                counts.setdefault(name, {})[label] = {
                    "held": sum(r.held_seconds > 0 for r in done),
                    "time_limit_after_waiting": sum(
                        r.timed_out and r.held_seconds > 0 for r in done
                    ),
                    "complete": len(done),
                    "counted": sum(r.counted for r in done),
                    "of": len(names),
                }
        self.content = {
            "updated": datetime.now().isoformat(timespec="seconds"),
            "elapsed_seconds": round(self.before + time.monotonic() - self.started),
            "total_spent": self.spent[0],
            "main_run_spent": self.spent[1],
            "main_run_limit": f"${self.plan['limit_dollars']}",
            "done": False,
            "limit_reached": self.limit_reached,
            "stopped": None,
            "counts": counts,
        } | state
        path = self.setup.paths.progress
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".partial")
        partial.write_text(json.dumps(self.content, indent=1), encoding="utf-8")
        os.replace(partial, path)  # A reader never sees half a file.


def run(setup: Setup, approved: str, say=print, *, retry_invalid: bool = False) -> int:
    if not setup.paths.plan.is_file():
        raise Stopped("There is no plan. Run check and limit first.")
    plan = json.loads(setup.paths.plan.read_text(encoding="utf-8"))
    if from_dollars(approved) != from_dollars(plan["limit_dollars"]):
        raise Stopped(
            f"The approved amount and the plan disagree: the plan says ${plan['limit_dollars']}."
        )
    configs = {name: _config(setup, setup.apps[name]) for name in plan["apps"]}
    hashes = {}
    for name, config in configs.items():
        app = setup.apps[name]
        jobs = job_list(app, setup.paths.project, config, setup.rules)
        if list(jobs) != plan["jobs"][name]:
            raise Stopped(f"The job list of {name} is not the one of the plan.")
        if {v: config.label(v) for v in app.versions} != plan["versions"][name]:
            raise Stopped(f"{app.config} changed after the plan was made.")
        hashes[name] = jobs

    size = setup.rules.block
    with database_lock(setup.paths.main_db):
        for name, config in configs.items():  # Before anything more is paid.
            for version in setup.apps[name].versions:
                versions.prepare(config, version, setup.apps_root)
        progress = Progress(setup, plan, configs)
        progress.write()
        phases = [(name, RUN, list(hashes[name]), setup.apps[name].versions) for name in configs]
        if plan["repeat"]:
            phases += [
                (name, REPEAT_RUN, repeat_jobs(hashes[name], setup.rules), (ORIGINAL,))
                for name in configs
            ]
        if retry_invalid:
            again = 0
            for name, number, names, order in phases:
                for version in order:
                    again += _reopen(setup.paths.main_db, configs[name], version, names, number)
            say(f"{again} job(s) refused as invalid will be run again.")
        stopped = None
        try:
            for name, number, names, order in phases:
                ledger = Ledger(setup.paths.main_db)
                try:
                    with _gateway(
                        setup, ledger, configs[name], MAIN_EXPERIMENT, approved
                    ) as gateway:
                        runner = Runner(
                            configs[name], gateway, setup.paths.main_db, apps_root=setup.apps_root
                        )
                        for block, start in enumerate(range(0, len(names), size)):
                            turn = block % len(order)  # Each block starts with another version.
                            for version in order[turn:] + order[:turn]:
                                batch = runner.run_jobs(
                                    version, names[start : start + size], run_number=number,
                                    workers=setup.workers, input_hashes=hashes[name],
                                )  # fmt: skip
                                progress.write()
                                stopped = gateway.halted or batch.stopped
                                if stopped:
                                    break
                            progress.write(money=not stopped)  # A whole block only.
                            say(_summary(progress.content, name))
                            if stopped:
                                break
                finally:
                    ledger.close()
                if stopped:
                    break
        except KeyboardInterrupt:
            progress.write(stopped="interrupted")
            raise
        progress.write()
        counts = [c for app in progress.content["counts"].values() for c in app.values()]
        unfinished = sum(c["of"] - c["complete"] for c in counts)
        blocked = bool(stopped) and stopped.startswith(BLOCKED)
        done = not stopped and not unfinished
        reason = _reason(stopped) if stopped else None
        if unfinished and not stopped:
            reason = f"{unfinished} run(s) are cut short; start the run again"
        progress.limit_reached = progress.limit_reached or blocked
        progress.write(done=done, stopped=reason)
    say(f"Done. Total spending: {progress.content['total_spent']}" if done else f"Stopped: {reason}")
    return 0 if done else 1


def _summary(content: dict, name: str) -> str:
    done = ", ".join(
        f"{v} {c['complete']}/{c['of']}" for v, c in content["counts"][name].items()
    )
    return (
        f"{name}: {done}. Total {content['total_spent']}, "
        f"{content['elapsed_seconds'] // 60} min"
    )


# --- Command ---


def main(argv: list[str] | None = None, *, project: Path = validation.PROJECT) -> int:
    parser = argparse.ArgumentParser(prog="validation.campaign", description=__doc__)
    parser.add_argument("command", choices=("check", "limit", "run"))
    parser.add_argument("--paid", action="store_true", help="allow real, paid requests")
    parser.add_argument("--approved-dollars", help="the amount approved")
    parser.add_argument("--simulated", metavar="FOLDER", help="use a stand-in provider")
    parser.add_argument("--retry-invalid", action="store_true",
                        help="with check or run: run jobs refused as invalid again")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    args = parser.parse_args(argv)
    previous = signal.signal(signal.SIGTERM, _interrupt)  # Stop as for Ctrl-C.
    hangup = signal.getsignal(signal.SIGHUP)
    if hangup != signal.SIG_IGN:
        signal.signal(signal.SIGHUP, _interrupt)
    try:
        client = None
        if args.simulated:
            if args.paid:
                raise Stopped("--simulated and --paid cannot be used together.")
            paths = Paths.simulated(project, args.simulated)
            client = lambda config: SimulatedClaude(reply=config.simulated_reply)
            print("SIMULATED: these costs are not real")
        else:
            paths = Paths.real(project)
            if args.command != "limit" and not args.paid:
                raise Stopped(f"{args.command} needs --paid, or --simulated FOLDER.")
            # A missing or empty ledger would forget all earlier spending.
            if not paths.main_db.exists() or not _has_requests(paths.main_db):
                raise Stopped(f"{paths.main_db} does not hold the earlier spending.")
        if args.command != "limit" and not args.approved_dollars:
            raise Stopped(f"{args.command} needs --approved-dollars.")
        setup = Setup(APPS, paths, Rules(), client, workers=args.workers)
        if args.command == "check":
            check(setup, args.approved_dollars, retry_invalid=args.retry_invalid)
        elif args.command == "limit":
            limit(setup)
        else:
            return run(setup, args.approved_dollars, retry_invalid=args.retry_invalid)
        return 0
    except (Stopped, ValueError, ArithmeticError, OSError, evaluate.Ungradable,
            versions.VersionError) as error:  # fmt: skip
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted. Start the same command again to go on.")
        return 130
    finally:
        signal.signal(signal.SIGTERM, previous)
        signal.signal(signal.SIGHUP, hangup)


if __name__ == "__main__":
    sys.exit(main())
