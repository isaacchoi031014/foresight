"""Runs one command of PR-Agent, which is not modified, on one saved diff.

usage: driver.py JOB.json OUTPUT_DIR SOURCE [plain]

A job names the command (review, describe or improve) and holds the diff. With
"plain", no JSON file is written: PR-Agent before #4730 offers it for review only.
"""

import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    job_file, output_dir, source, *plain = sys.argv[1:]
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    diff = Path(output_dir) / "job.diff"
    diff.write_text(job["diff"], encoding="utf-8", newline="")
    answer = [] if plain else ["--json-output", str(Path(output_dir) / "answer.json")]
    done = subprocess.run(
        [str(Path(source) / ".venv" / "bin" / "python"), "-m", "pr_agent.cli",
         "--diff-file", str(diff), *answer, job["command"]],
        stdin=subprocess.DEVNULL,
    )  # fmt: skip
    return done.returncode if done.returncode >= 0 else 128 - done.returncode


if __name__ == "__main__":
    raise SystemExit(main())
