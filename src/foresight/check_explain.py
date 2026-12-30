"""The optional AI step of the check: a second opinion on the change, with a reason.

The code is reduced to what the jobs execute (code_impact.py) and Claude is asked
which jobs can be affected (impact_analysis.py), through the spending guard. It is
never asked for a cost. If anything goes wrong, the free result stands alone.
"""

import re
from dataclasses import replace
from pathlib import Path

from foresight.app_config import AppConfig
from foresight.code_impact import (
    MAX_CHARACTERS,
    changed_code,
    group_jobs,
    ignored_changes,
    tracked_files,
    whole_change,
)
from foresight.impact_analysis import analyse, build_request
from foresight.ledger import Ledger
from foresight.recorder import Recorder
from foresight.redact import WITH_LOGIN, without_secrets
from foresight.runner import database_lock

ANSWERED, NOT_NEEDED, FAILED = "answered", "not needed", "failed"
# Added to the instructions of the experiments, which stay as they are.
NO_COSTS = "\n\nGive no figures of cost, price or money in the summary or the reasons."
_SECRET = re.compile(r"KEY|TOKEN|SECRET|PASSW|AUTH|CREDENTIAL|WEBHOOK|PRIVATE|DSN")  # In a name.
_NOT_SECRET = re.compile(r"MAX_(\w+_)?TOKENS$")  # A limit on the length of an answer.


def explain(
    recorder: Recorder, config: AppConfig, result: dict, repository: Path
) -> dict:
    """Ask about the change that check() compared. repository holds both commits."""
    found = {"status": FAILED, "paths_recorded": False, "expects_change": None,
             "summary": "", "groups": [], "problem": None, "cut": False, "cost": 0,
             "other_files": []}  # fmt: skip
    try:
        _explain(recorder, config, result, repository, found)
    except Exception as error:  # Budget, refusal, connection: the free result remains.
        found["problem"] = f"{type(error).__name__}: {without_secrets(str(error))[:300]}"
    return found


def _explain(recorder, config, result, repository, found) -> None:
    jobs = result["jobs_tested"]
    original, changed = result["original"], result["changed"]
    old, new = original["commit"], changed["commit"]
    tracked = tracked_files(repository, old)
    paths = {
        job: frozenset(f for f in result["paths"].get(job, ()) if f[0] in tracked) for job in jobs
    }
    found["paths_recorded"] = all(paths.values())
    if found["paths_recorded"]:
        change = changed_code(repository, old, new, frozenset().union(*paths.values()))
        groups = group_jobs(paths)
    else:
        change = whole_change(repository, old, new)
        paths = {job: frozenset() for job in jobs}
        groups = [sorted(jobs)]
    others, difference = ignored_changes(repository, old, new)
    found["other_files"] = others
    if others and found["paths_recorded"]:  # The whole change holds them already.
        section = ("\n\nChanged files that are not code, and may hold prompts: "
                   + ", ".join(others) + "\n" + difference)  # fmt: skip
        room = max(0, MAX_CHARACTERS - len(change.text))
        change = replace(change, text=change.text + section[:room], empty=False,
                         cut=change.cut or len(section) > room)  # fmt: skip
    settings = _changed_settings(config, original["name"], changed["name"])
    if settings:
        text = change.text + "\n\nSettings that the change sets differently:\n" + settings
        change = replace(change, text=text, empty=False)
    found["cut"] = change.cut
    if change.empty:
        found.update(status=NOT_NEEDED, expects_change=False)
        return
    files = config.job_files()
    inputs = {job: files[job].read_text(encoding="utf-8", errors="replace") for job in jobs}
    request = build_request(change, groups, paths, inputs, result["requests_before"])
    request["system"] += NO_COSTS
    name = f"check-{old[:12]}-{new[:12]}"
    with database_lock(recorder.ledger_path):
        ledger = Ledger(recorder.ledger_path)
        used = ledger.amount_used(recorder.experiment)
        try:
            impact = analyse(recorder, config.name, name, request, len(groups))
        finally:  # What this step added to the spending, also if it failed.
            found["cost"] = ledger.amount_used(recorder.experiment) - used
            ledger.close()
    if impact.groups is None:
        found["problem"] = f"the answer could not be used: {impact.problem}"
        return
    expects = any(group.effect != "none" for group in impact.groups)
    found.update(
        status=ANSWERED,
        # "No change" means little if the AI saw only part of the code.
        expects_change=None if change.cut and not expects else expects,
        summary=impact.summary,
        groups=[
            {"jobs": group, "effect": one.effect, "reason": one.reason}
            for group, one in zip(groups, impact.groups, strict=True)
        ],
    )


def _changed_settings(config: AppConfig, original: str, changed: str) -> str:
    old, new = config.version(original).env, config.version(changed).env
    lines = []
    for name in sorted(set(old) | set(new)):
        if old.get(name) != new.get(name):
            secret = _SECRET.search(name.upper()) and not _NOT_SECRET.search(name.upper())
            hidden = secret or any(
                WITH_LOGIN.search(value or "") for value in (old.get(name), new.get(name))
            )
            values = "(value not shown)" if hidden else f"{old.get(name)!r} -> {new.get(name)!r}"
            lines.append(f"{name}: {values}")
    return "\n".join(lines)
