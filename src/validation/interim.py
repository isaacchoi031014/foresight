"""Grades the applications of the first plan while PaperQA is still running.

The owner asked for this report. It is allowed only once the PaperQA run has
started, so nothing about that run can depend on it. It uses the grader of
real_apps.py unchanged. The official result is still the joint one.
"""

import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from datetime import datetime

from validation import __main__ as validation
from validation import holdout, real_apps


def main() -> int:
    paths = real_apps.Paths.real(validation.PROJECT)
    if not (real_apps.ended(paths.progress) and paths.plan_2.is_file()):
        print("The first run must have ended and the extension must be decided.")
        return 2
    second = json.loads(paths.plan_2.read_text(encoding="utf-8"))
    if second["apps"] and not paths.progress_2.is_file():
        print("The PaperQA run must have started.")
        return 2
    target = paths.results / "three-apps-interim.json"
    if target.exists():
        print(f"Already graded: {target}")
        return 2
    # A copy, because the other run is writing to the database.
    copy = paths.results / "three-apps-interim.db"
    source = f"{paths.main_db.as_uri()}?mode=ro"
    with closing(sqlite3.connect(source, uri=True, timeout=30)) as old:
        with closing(sqlite3.connect(copy)) as new:
            old.backup(new)
    paths = replace(paths, main_db=copy)
    first = json.loads(paths.plan.read_text(encoding="utf-8"))
    plan = first | {"repeat": first["apps"] if first["repeat"] else []}
    rules = real_apps.Rules()
    # Everything is read before anything is graded.
    records = {n: real_apps.load(real_apps.APPS[n], paths, plan, rules) for n in plan["apps"]}
    results, lines = {}, ["Interim report. The official result is the joint grading."]
    for name, found in records.items():
        if isinstance(found, str):
            lines += ["", f"=== {name}: NO RESULT: {found} ==="]
            continue
        results[name], part = real_apps.grade_app(
            real_apps.APPS[name], found, rules, holdout.REPETITIONS, workers=2
        )
        lines += part
    saved = {"date": datetime.now().isoformat(timespec="seconds"), "apps": results}
    with open(target, "x", encoding="utf-8") as file:
        json.dump(saved, file, indent=1)
    text = "\n".join(lines)
    target.with_suffix(".txt").write_text(text + "\n", encoding="utf-8")
    copy.unlink()
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
