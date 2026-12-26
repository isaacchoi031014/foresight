"""Records which functions of an application a job executes. Loaded by Python itself.

Python imports a module of this name at every start, if its folder is in PYTHONPATH.
Only functions in files below FORESIGHT_TRACE_ROOT are recorded, each one once, so
the application is hardly slowed down. The list is written when the program ends.
The application's code is not changed. This file may only use the standard library.
"""

import atexit
import json
import os
import sys
from pathlib import Path


def _start() -> None:
    root = os.environ.get("FORESIGHT_TRACE_ROOT")
    if not root or not hasattr(sys, "monitoring"):  # Python 3.12 or later.
        return
    root = os.path.join(os.path.realpath(root), "")
    skipped = os.path.join(root, ".venv", "")
    # The runner reads this file after the job.
    target = Path(os.environ["TMPDIR"]).parent / "output" / "result.json"
    # With this setting, each process writes its own file, for the caller to merge.
    per_process = bool(os.environ.get("FORESIGHT_TRACE_PER_PROCESS"))
    seen: set[tuple[str, str]] = set()
    monitoring = sys.monitoring
    tool = monitoring.PROFILER_ID

    def record(code, offset):
        name = code.co_filename
        if name.startswith(root) and not name.startswith(skipped):
            seen.add((name[len(root):], code.co_qualname))
        return monitoring.DISABLE  # Not again for this function.

    def write():
        monitoring.set_events(tool, 0)
        own = target.with_name(f"trace-{os.getpid()}.json") if per_process else target
        own.write_text(json.dumps(sorted(seen)), encoding="utf-8")

    try:
        monitoring.use_tool_id(tool, "foresight")
    except ValueError:  # Another tool measures already.
        return
    monitoring.register_callback(tool, monitoring.events.PY_START, record)
    monitoring.set_events(tool, monitoring.events.PY_START)
    atexit.register(write)


_start()
