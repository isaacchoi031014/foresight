"""Runs an application inside a macOS sandbox, so that it can only reach what it may.

The application's configuration names a profile for sandbox-exec. Placeholders
in it are filled for each job. Before the application starts, the profile is
tried: if a file outside the job's folder can be read or written, or if the
sandbox cannot be started, the job is not run. It is never run without it.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

from foresight.redact import without_secrets

SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")
UNAVAILABLE = (
    "sandbox-exec is missing, so the jobs cannot be confined. Confinement works only on macOS: "
    "an application with a sandbox_profile cannot run on Linux, and is never run without it."
)


class ConfinementError(RuntimeError):
    """A job cannot be confined, so it must not run."""


def available() -> bool:
    return sys.platform == "darwin" and SANDBOX_EXEC.is_file()


def python_folder(source: Path) -> Path:
    """Return the folder of the Python installation that a version runs with."""
    program = source / ".venv" / "bin" / "python"
    real = Path(os.path.realpath(program if program.exists() else sys.executable))
    folder = real.parent.parent
    # uv keeps every Python in one folder and links to them by shorter names.
    if folder.parent.name == "python":
        folder = folder.parent
    if len(folder.parts) < 3 or folder == Path.home():
        raise ConfinementError(f"{folder} is too much to open to a confined job.")
    return folder


def prepare(profile: Path, places: dict, folder: Path) -> list[str]:
    """Fill the profile, check that it confines, and return the command to put first.

    folder is a new folder that the job cannot write to.
    """
    if not available():
        raise ConfinementError(UNAVAILABLE)
    text = profile.read_text(encoding="utf-8")
    for name, value in places.items():
        if re.search(r'["\\\n]', str(value)):
            raise ConfinementError(f"A profile cannot hold the path {value!r}.")
        text = text.replace("{" + name + "}", str(value))
    filled = folder / "profile.sb"
    filled.write_text(text, encoding="utf-8")
    command = [str(SANDBOX_EXEC), "-f", str(filled)]
    _check(command, folder.resolve())
    return command


def _check(command: list[str], folder: Path) -> None:
    secret, written = folder / "secret", folder / "written"
    secret.write_text("secret", encoding="utf-8")

    def run(*program: str) -> subprocess.CompletedProcess:
        return subprocess.run([*command, *program], capture_output=True, timeout=60, cwd="/")

    started = run("/usr/bin/true")
    if started.returncode:
        error = without_secrets(started.stderr.decode(errors="replace").strip())[-300:]
        raise ConfinementError(f"sandbox-exec could not start: {error}")
    for path in (secret, *_other_paths(secret)):
        if run("/bin/cat", str(path)).returncode == 0:
            raise ConfinementError(f"The profile lets a job read files outside its folder: {path}")
    run("/bin/sh", "-c", 'echo x > "$0"', str(written))
    if written.exists():
        raise ConfinementError("The profile lets a job write outside its folder.")


def _other_paths(file: Path) -> list[Path]:
    """Return further paths that lead to the same file, where this system has them."""
    real = file.resolve()
    info = real.stat()
    found = [
        Path(f"/System/Volumes/Data{real}"),
        Path(f"/.vol/{info.st_dev}/{info.st_ino}"),
        *(volume / real.relative_to("/") for volume in Path("/Volumes").glob("*")),
    ]
    return [path for path in found if path.exists()]
