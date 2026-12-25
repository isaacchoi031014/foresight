"""Runs one Exercism exercise with gptme, which is not modified.

usage: driver.py JOB.json OUTPUT_DIR SOURCE

The current folder is the job's own folder. The exercise is unpacked into it.
After gptme ends, the original tests are run on a copy of the solution, and the
result is written to OUTPUT_DIR/result.json and printed. The tests make no model
request, and their result does not change the exit code, which is gptme's.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

# One fixed sentence, added to the exercise's own instructions.
REQUEST = ("Solve this exercise by editing the solution file in the current folder, "
           "so that all of its tests pass.")
TEST_TIME_LIMIT = 60  # Seconds.


def main() -> int:
    job_file, output_dir, source = sys.argv[1:4]
    model = os.environ["GPTME_JOB_MODEL"]
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    work = Path.cwd()
    for name, content in (job["files"] | job["tests"]).items():
        (work / _plain(name)).write_text(content, encoding="utf-8")

    # pytest searches the folders above for settings, and the sandbox forbids that.
    # An empty settings file one level up ends the search, out of the job's sight.
    (work.parent / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")

    # Without this, gptme names each conversation with a second, smaller model.
    config = Path.home() / ".config" / "gptme"
    config.mkdir(parents=True, exist_ok=True)
    (config / "config.toml").write_text(
        f"[models]\nsummary = {json.dumps(model)}\n", encoding="utf-8"
    )

    bin_folder = Path(source) / ".venv" / "bin"
    env = os.environ | {"PATH": os.pathsep.join([str(bin_folder), os.environ["PATH"]])}
    done = subprocess.run(
        [str(bin_folder / "gptme"), "--non-interactive", "--no-stream",
         "--tool-format", "tool", "--no-workspace", "--tools", "save,patch,read,shell",
         "--model", model, "--name", "job",
         job["instructions"] + "\n\n" + REQUEST],
        env=env,
        stdin=subprocess.DEVNULL,
    )
    passed = _tests_pass(job, work)
    result = {"tests_pass": passed, "gptme_exit_code": done.returncode}
    (Path(output_dir) / "result.json").write_text(json.dumps(result), encoding="utf-8")
    # The last lines of the output are kept with the run's record.
    sys.stdout.flush()
    print(f"\nFORESIGHT_RESULT {json.dumps(result)}", file=sys.stderr, flush=True)
    return done.returncode if done.returncode >= 0 else 128 - done.returncode


def _tests_pass(job: dict, work: Path) -> bool:
    """Run the original tests in a new folder, with the solution as gptme left it."""
    folder = Path(os.environ["TMPDIR"]) / "grade"
    try:
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        for name in job["files"]:
            shutil.copyfile(work / name, folder / name)
        for name, content in job["tests"].items():
            (folder / name).write_text(content, encoding="utf-8")
        modules = [name.removesuffix(".py") for name in job["tests"]
                   if name.endswith("_test.py") and name != "test_utils.py"]
        # The solution is code written by the model: give it no address or key.
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
        done = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", *modules],
            cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=TEST_TIME_LIMIT,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _plain(name: str) -> str:
    if Path(name).name != name:
        raise ValueError(f"Not a plain file name: {name!r}")
    return name


if __name__ == "__main__":
    sys.exit(main())
