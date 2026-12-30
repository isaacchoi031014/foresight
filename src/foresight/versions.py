"""Prepares each version of an application in its own folder.

A version lives in data/apps/<app>/<commit>, cloned from a shared local copy of
the repository (data/apps/<app>/source.git). After the install command succeeds,
a marker file records it. Nothing here is ever deleted.
"""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from foresight.app_config import AppConfig, fill
from foresight.redact import without_secrets

DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "data" / "apps"
INSTALL_TIME_LIMIT = 1_800  # Seconds.


class VersionError(RuntimeError):
    """A version could not be prepared, or is no longer what it was."""


def prepare(config: AppConfig, version_name: str, root: Path | str = DEFAULT_ROOT) -> Path:
    """Return the folder of an installed version, preparing it first if needed."""
    commit = config.version(version_name).commit
    app_folder = Path(root).resolve() / config.name
    source = app_folder / commit
    marker = app_folder / f"{commit}.installed"
    record = {"commit": commit, "install": list(config.install)}
    app_folder.mkdir(parents=True, exist_ok=True)

    if not source.exists():
        _check_out(config.repository, commit, app_folder, source)
    _verify(source, commit)
    if marker.exists():
        if json.loads(marker.read_text()) != record:
            raise VersionError(
                f"{source} was installed with another command. Move the folder and its "
                ".installed file away, then try again."
            )
        return source
    _install(config, source, app_folder / ".cache")
    _verify(source, commit)
    marker.write_text(json.dumps(record))
    return source


def compared_files(folder: Path, base: str, head: str) -> tuple[Path, set, set] | None:
    """Return the top of folder's repository, the files that differ between two commits
    and the files of head. None if git cannot tell."""
    def names(*arguments: str) -> set:
        return {top / name for name in _git(top, *arguments).split("\0") if name}

    try:
        top = Path(_git(folder, "rev-parse", "--show-toplevel").strip()).resolve()
        return (top, names("diff", "--name-only", "--no-renames", "-z", base, head),
                names("ls-tree", "-r", "--name-only", "-z", head))  # fmt: skip
    except (VersionError, ValueError):
        return None


def is_ancestor(config: AppConfig, old: str, new: str, root: Path | str = DEFAULT_ROOT):
    """Say whether one commit lies before another. Nothing is checked out or installed.

    None if git cannot tell.
    """
    app_folder = Path(root).resolve() / config.name
    try:
        app_folder.mkdir(parents=True, exist_ok=True)
        for commit in (old, new):
            _fetch(config.repository, commit, app_folder)
        return _git(app_folder / "source.git", "merge-base", old, new).strip() == old
    except (VersionError, OSError):
        return None


def read_at(file: Path, commit: str) -> bytes | None:
    """Return what a file of a repository held at a commit.

    None if there was no ordinary file, or git cannot tell.
    """
    try:
        top = Path(_git(file.parent, "rev-parse", "--show-toplevel").strip()).resolve()
        name = file.relative_to(top).as_posix()
        entry = _git(top, "--literal-pathspecs", "ls-tree", "-z", commit, "--", name).split()
        if not entry or entry[0] not in ("100644", "100755"):
            return None
        return _git(top, "cat-file", "blob", entry[2], binary=True)
    except (VersionError, ValueError, OSError):
        return None


def _check_out(repository: str, commit: str, app_folder: Path, source: Path) -> None:
    mirror = _fetch(repository, commit, app_folder)
    # Renamed only when complete, so that an interruption leaves no half version.
    partial = Path(tempfile.mkdtemp(prefix=f"{commit}.partial-", dir=app_folder))
    _git(app_folder, "clone", "--quiet", "--no-checkout", str(mirror), str(partial))
    _git(partial, "checkout", "--quiet", "--detach", commit)
    partial.rename(source)


def _fetch(repository: str, commit: str, app_folder: Path) -> Path:
    """Return the shared local copy of the repository, with this commit in it."""
    mirror = app_folder / "source.git"
    if not mirror.exists():
        _git(app_folder, "clone", "--quiet", "--bare", "--", repository, str(mirror))
    if not _has_commit(mirror, commit):
        try:
            _git(mirror, "fetch", "--quiet", "--", repository, "+refs/heads/*:refs/heads/*", commit)
        except VersionError as error:
            raise VersionError(
                f"The commit {commit} could not be fetched. After actions/checkout, set "
                f"fetch-depth: 0. {without_secrets(str(error))}"
            ) from None
    return mirror


def _has_commit(folder: Path, commit: str) -> bool:
    try:
        _git(folder, "cat-file", "-e", f"{commit}^{{commit}}")
    except VersionError:
        return False
    return True


def _verify(source: Path, commit: str) -> None:
    head = _git(source, "rev-parse", "HEAD").strip()
    if head != commit:
        raise VersionError(f"{source} holds commit {head}, not {commit}.")
    changed = _git(source, "status", "--porcelain", "--untracked-files=no").strip()
    if changed:
        raise VersionError(f"Files were modified in {source}:\n{changed}")


def _git(folder: Path, *arguments: str, binary: bool = False) -> str | bytes:
    # The user's git settings are left out, so that they change nothing.
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    git = shutil.which("git")
    if git is None:
        raise VersionError("git is not installed.")
    done = subprocess.run(
        [git, "-C", str(folder), *arguments], env=env, capture_output=True, text=not binary
    )
    if done.returncode:
        error = done.stderr.decode(errors="replace") if binary else done.stderr
        raise VersionError(f"git {arguments[0]} failed: {error.strip()}")
    return done.stdout


def _install(config: AppConfig, source: Path, cache: Path) -> None:
    command = [fill(part, source=source, config_dir=config.folder) for part in config.install]
    program = shutil.which(command[0])
    if program is None:
        raise VersionError(f"The install program was not found: {command[0]}")
    with tempfile.TemporaryDirectory() as home:
        env = {
            "PATH": os.pathsep.join([str(Path(program).parent), os.defpath]),
            "HOME": home,
            "TMPDIR": home,
            # Keeps uv's downloads, which would otherwise vanish with HOME.
            "UV_CACHE_DIR": str(cache / "uv"),
            "UV_PYTHON_INSTALL_DIR": str(cache / "python"),
        }
        try:
            done = subprocess.run(
                [program, *command[1:]],
                cwd=source,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=INSTALL_TIME_LIMIT,
            )
        except subprocess.TimeoutExpired as error:
            raise VersionError("The install command took too long.") from error
    if done.returncode:
        raise VersionError(f"The install command failed:\n{without_secrets(done.stderr)[-2000:]}")
