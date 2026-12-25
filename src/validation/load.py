"""Reads the records of the listed comparisons, and counts what is in them.

Only counts are collected here, never tokens or costs.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path

from foresight.evaluate import Comparison
from foresight.importers.exgentic import read_exgentic, unpaired_jobs
from foresight.importers.tau2 import read_tau2
from foresight.locked import LOCKED_APPS, LockedApplication, check_unlocked
from foresight.trace import Trace
from validation.comparisons import Listed

# The open set of docs/experiments/02-exgentic-tau2/protocol.md. The validation command reads nothing else.
OPEN_APPS = ("appworld", "browsecompplus", "airline", "retail")


def load(
    folder: Path,
    listed: Iterable[Listed],
    *,
    allow_locked: bool = False,
    domains: Mapping[str, str] | None = None,
) -> tuple[list[Comparison], dict[str, dict]]:
    """Return the comparisons with their traces, and a record of counts for each.

    folder holds "exgentic-v2" and "tau2". Records that cannot be read make their
    comparison ungradable, with the reason. A locked application is refused,
    unless allow_locked is True (only the holdout test, docs/experiments/03-holdout/protocol.md).
    domains names tau2 files that call their application something else than the
    comparison does. Their traces are given the comparison's application.
    """
    listed = list(listed)
    for item in listed:
        check_unlocked(item.app, allow_locked)  # Before anything is read.
        unlocked = allow_locked is True and item.app in LOCKED_APPS
        if item.app not in OPEN_APPS and not unlocked:
            raise ValueError(f"{item.app!r} is not one of the open applications {OPEN_APPS}.")

    domains = domains or {}
    unlock = {"allow_locked": True} if allow_locked is True else {}
    exgentic, tau2 = {}, {}
    comparisons, records = [], {}
    for item in listed:
        original = changed = ()
        record = {}
        try:
            if item.source == "exgentic":
                data = _read_once(exgentic, folder / "exgentic-v2", item.app, unlock)
                original, changed, record, problem = _from_exgentic(data, item)
            else:
                # The original first, so that it is known even if the changed file is bad.
                read = (folder / "tau2", item.app, domains, unlock)
                original = _read_tau2(tau2, item.original, *read)
                record["original"] = _count(original)
                changed = _read_tau2(tau2, item.changed, *read)
                record["changed"] = _count(changed)
                problem = None
        except LockedApplication:
            raise
        except (ValueError, OSError) as error:
            problem = f"The records cannot be read: {error}"
            if not original:
                record["original_problem"] = problem
        comparisons.append(
            Comparison(
                name=item.name,
                app=item.app,
                kind=item.kind,
                original=tuple(original),
                changed=tuple(changed),
                model_changes=dict(item.model_changes),
                runs_per_job=item.runs_per_job,
                min_jobs=item.min_jobs,
                problem=problem,
            )
        )
        records[item.name] = record
    return comparisons, records


def _read_once(read: dict, folder: Path, app: str, unlock: dict):
    """Read an Exgentic benchmark once. A failure is remembered and raised again."""
    if app not in read:
        try:
            read[app] = read_exgentic(folder, app, **unlock)
        except LockedApplication:
            raise
        except (ValueError, OSError) as error:
            read[app] = error
    if isinstance(read[app], Exception):
        raise read[app]
    return read[app]


def _read_tau2(
    read: dict, name: str, folder: Path, app: str, domains: Mapping[str, str], unlock: dict
) -> list[Trace]:
    if name not in read:
        read[name] = read_tau2(folder / name, version=name, **unlock)
    domain = domains.get(name, app)
    if {t.app for t in read[name]} != {domain}:
        raise ValueError(f"{name} is of another domain.")
    if domain == app:
        return read[name]
    return [replace(t, app=app) for t in read[name]]


def _from_exgentic(data, item: Listed):
    """Return the two versions' traces, their counts, and why they cannot be used."""
    traces, record, problems = {}, {}, {}
    for side, version in (("original", item.original), ("changed", item.changed)):
        if version not in data.versions:
            traces[side] = []
            problems[side] = f"The version {version!r} is not in the records."
            continue
        traces[side] = [t for t in data.traces if t.version == version]
        report = data.versions[version]
        record[side] = _count(traces[side]) | {
            "version": version,
            "sessions": report.sessions,
            "failed_requests": report.missing_usage_with_error,
            "successful_requests_without_tokens": report.missing_usage_without_error,
            "unmeasured_usage": report.unmeasured_usage,
            "zero_input_calls": report.zero_input_calls,
            "zero_output_calls": report.zero_output_calls,
            "sessions_without_calls": report.sessions_without_calls,
            "sessions_without_total": report.sessions_without_total,
            "total_tokens_differ": report.total_tokens_differ,
            "other_model_calls": report.other_model_calls,
            "no_task_key": report.no_task_key,
            "repeated_tasks": report.repeated_tasks,
            "missing_sessions": report.missing_sessions,
        }
        why = []
        if report.unmeasured_usage:
            why.append(
                f"token counts are not measured usage ({report.unmeasured_usage} request(s) "
                f"of {version!r} have no response id)."
            )
        if report.missing_usage_without_error:
            why.append(
                f"{report.missing_usage_without_error} successful request(s) of {version!r} "
                "have no token count."
            )
        if why:
            problems[side] = " ".join(why)
    if item.original in data.versions and item.changed in data.versions:
        record["only_original"], record["only_changed"] = unpaired_jobs(
            data, item.original, item.changed
        )
    if "original" in problems:
        record["original_problem"] = problems["original"]
    return traces["original"], traces["changed"], record, " ".join(problems.values()) or None


def _count(traces: list[Trace]) -> dict:
    calls = [call for trace in traces for call in trace.calls]
    return {
        "jobs": len({t.job_id for t in traces}),
        "runs": len(traces),
        "ended_early": dict(Counter(t.ended_early for t in traces if t.ended_early)),
        "models": sorted({c.model for c in calls}),
        "zero_input_calls": sum(c.input_tokens == 0 for c in calls),
        "zero_output_calls": sum(c.output_tokens == 0 for c in calls),
        "sessions_without_calls": sum(not t.calls for t in traces),
    }
