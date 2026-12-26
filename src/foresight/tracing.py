"""Records the functions that a job executes, in all of its Python processes.

The recorder in path_trace/ is copied into the job's work folder, which a confined
job can read, and is put first on Python's path. Each process writes its own list,
so an application's own result.json is left alone. A process that is started with
python -I or -E ignores the path, and records nothing.
"""

import json
import os
import shutil
from pathlib import Path

RECORDER = Path(__file__).parent / "path_trace" / "sitecustomize.py"


def prepare(env: dict[str, str], source: Path, work: Path) -> None:
    """Add to a job's environment what makes it record."""
    folder = work / "trace"
    folder.mkdir()
    shutil.copyfile(RECORDER, folder / RECORDER.name)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(folder), env.get("PYTHONPATH")]))
    env["FORESIGHT_TRACE_ROOT"] = str(source)
    env["FORESIGHT_TRACE_PER_PROCESS"] = "1"


def collect(output: Path, limit: int) -> str | None:
    """Join the lists of all processes, or return None if nothing was recorded.

    The files were written beside the application's output, so they are not trusted.
    """
    seen = set()
    for file in output.glob("trace-*.json"):
        if file.is_symlink() or not file.is_file() or file.stat().st_size > limit:
            continue
        try:
            seen |= {
                (str(name), str(function))
                for name, function in json.loads(file.read_text(encoding="utf-8"))
            }
        except (OSError, ValueError, TypeError):
            pass  # A process that was stopped while it wrote.
    return json.dumps(sorted(seen)) if seen else None
