"""Runs a job's program for experiment 8, then merges the execution paths of its processes.

usage: agent_impact_wrap.py OUTPUT_DIR PROGRAM [ARGUMENT ...]

Each Python process of the job writes its own trace-*.json (path_trace/). Their
union is saved as result.json, which the runner keeps. It replaces what the
program itself wrote there. This file may only use the standard library.
"""

import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    output = Path(sys.argv[1])
    code = subprocess.run(sys.argv[2:]).returncode
    seen = set()
    for file in output.glob("trace-*.json"):
        try:
            seen |= {(name, function) for name, function in json.loads(file.read_text("utf-8"))}
        except (OSError, ValueError):
            pass  # A process that was killed while it wrote.
    (output / "result.json").write_text(json.dumps(sorted(seen)), encoding="utf-8")
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main())
