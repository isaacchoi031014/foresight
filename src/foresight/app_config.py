"""Reads the file that describes an external application.

It is a TOML file. See apps/pr-agent.toml for an example. Relative paths in it
are relative to the folder that holds it.
"""

import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from foresight.recorder import MAX_OUTPUT_TOKENS

MAX_REQUESTS = 50  # Of one job, unless the configuration says otherwise.

# Foresight sets these itself. A configuration must not replace them.
RESERVED_SETTINGS = {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                     "HOME", "TMPDIR"}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_COMMIT = re.compile(r"[0-9a-f]{40}")


class ConfigError(ValueError):
    """The configuration file cannot be used."""


@dataclass(frozen=True)
class Version:
    name: str
    commit: str
    env: dict[str, str]  # The shared settings plus this version's own.


@dataclass(frozen=True)
class AppConfig:
    name: str
    repository: str  # A local path or a URL.
    versions: dict[str, Version]
    install: tuple[str, ...]
    run: tuple[str, ...]
    time_limit: float  # Seconds.
    jobs_folder: Path
    jobs_pattern: str
    simulated_reply: str | None  # What the simulated provider answers, if set.
    folder: Path  # The folder of the configuration file.
    max_output_tokens: int | None = None  # A request asking for more is lowered to this.
    max_requests: int = MAX_REQUESTS  # Of one job. Further ones are refused.
    sandbox_profile: Path | None = None  # A sandbox-exec profile that confines each job.
    rehearsal: bool = True  # False if the number of requests differs between equal runs.
    fingerprint: tuple = ()  # What else decides how a version behaves.
    # A rehearsal may call the application's tools with meaningless arguments.
    # Only for tools that are safe to call so.
    simulated_tools: bool = False
    shared_env: dict[str, str] = field(default_factory=dict)  # The [env] table.
    # As written, links not followed: what the file names beside its own settings.
    named_files: tuple[Path, ...] = ()  # Fingerprint files, profile, {config_dir}/... files.
    named_jobs_folder: Path | None = None

    def version(self, name: str) -> Version:
        if name not in self.versions:
            raise ConfigError(
                f"Unknown version {name!r}. The configuration has: {', '.join(self.versions)}."
            )
        return self.versions[name]

    def label(self, name: str) -> str:
        """Name a version together with everything that decides how it behaves.

        Changing the commit, a setting or a command under the same name therefore
        never reuses earlier answers or runs.
        """
        version = self.version(name)
        parts = [version.commit, version.env, self.install, self.run]
        if self.fingerprint:
            parts.append(self.fingerprint)
        content = json.dumps(parts, sort_keys=True)
        return f"{name}@{hashlib.sha256(content.encode()).hexdigest()[:12]}"

    def with_commits(
        self, commits: dict[str, str], *, env: dict[str, str] | None = None
    ) -> "AppConfig":
        """Add versions that are only commits, each with env or else the shared settings."""
        added = {}
        for name, commit in commits.items():
            if not _COMMIT.fullmatch(commit):
                raise ConfigError(f"{name} must be a full 40-character commit hash.")
            added[name] = Version(name, commit, dict(self.shared_env if env is None else env))
        return replace(self, versions=self.versions | added)

    def job_files(self) -> dict[str, Path]:
        """Return the input file of each job, by job id (the file's name)."""
        if not self.jobs_folder.is_dir():
            raise ConfigError(f"The jobs folder does not exist: {self.jobs_folder}")
        files = sorted(p for p in self.jobs_folder.glob(self.jobs_pattern) if p.is_file())
        if not files:
            raise ConfigError(f"No job files match {self.jobs_pattern!r} in {self.jobs_folder}")
        jobs = {path.name: path.resolve() for path in files}
        if len(jobs) != len(files):
            raise ConfigError("Two job files have the same name.")
        return jobs


def is_commit(text: str) -> bool:
    """Say whether a text is a full commit hash."""
    return bool(_COMMIT.fullmatch(text))


def load(path: Path | str, *, versions_required: bool = True) -> AppConfig:
    """Read a configuration. Without versions_required, it need not name any version."""
    path = Path(path).resolve()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"Cannot read {path}: {error}") from error
    _known(data, "the file", {"name", "repository", "install", "run", "time_limit_seconds",
                              "jobs", "env", "versions", "simulated_reply",
                              "max_output_tokens", "max_requests_per_job", "sandbox_profile",
                              "fingerprint_files", "rehearsal", "simulated_tools"})

    name = _text(data, "name")
    if not _NAME.fullmatch(name):
        raise ConfigError("name may only use letters, digits, dots, dashes and underscores.")
    repository = _text(data, "repository")
    if repository.startswith("-"):
        raise ConfigError("repository cannot start with a dash.")
    if "://" not in repository and not repository.startswith("git@"):
        repository = str((path.parent / repository).resolve())

    shared = _settings(data.get("env", {}), "env")
    versions = {}
    listed = data.get("versions", {})
    if versions_required or listed != {}:
        listed = _table(data, "versions")
    for version_name, entry in listed.items():
        where = f"versions.{version_name}"
        if not _NAME.fullmatch(version_name) or not isinstance(entry, dict):
            raise ConfigError(f"{where} is not a usable version.")
        _known(entry, where, {"commit", "env"})
        commit = entry.get("commit")
        if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
            raise ConfigError(f"{where}.commit must be a full 40-character commit hash.")
        own = _settings(entry.get("env", {}), f"{where}.env")
        versions[version_name] = Version(version_name, commit, shared | own)

    time_limit = data.get("time_limit_seconds")
    if type(time_limit) not in (int, float) or not 0 < time_limit < float("inf"):
        raise ConfigError("time_limit_seconds must be a number above zero.")
    jobs = _table(data, "jobs")
    _known(jobs, "jobs", {"folder", "pattern"})
    pattern = _text(jobs, "pattern")
    if "/" in pattern or "**" in pattern:
        raise ConfigError("jobs.pattern matches file names only, such as *.diff.")
    reply = data.get("simulated_reply")
    if reply is not None and not isinstance(reply, str):
        raise ConfigError("simulated_reply must be text.")
    rehearsal = data.get("rehearsal", True)
    if type(rehearsal) is not bool:
        raise ConfigError("rehearsal must be true or false.")
    simulated_tools = data.get("simulated_tools", False)
    if type(simulated_tools) is not bool:
        raise ConfigError("simulated_tools must be true or false.")
    max_output = _whole(data, "max_output_tokens", MAX_OUTPUT_TOKENS)
    max_requests = _whole(data, "max_requests_per_job", 10_000)
    profile = None
    if "sandbox_profile" in data:
        profile = (path.parent / _text(data, "sandbox_profile")).resolve()
    install = _command(data, "install", {"source", "config_dir"})
    run = _command(data, "run", {"source", "input", "output_dir", "work", "port",
                                 "config_dir", "python"})
    listed = data.get("fingerprint_files", [])
    if not isinstance(listed, list) or not all(isinstance(v, str) for v in listed):
        raise ConfigError("fingerprint_files must be a list of file names.")
    files = {path.parent / name for name in listed} | ({profile} if profile else set())
    missing = [str(f) for f in files if not f.is_file()]
    if missing:
        raise ConfigError(f"No such file: {', '.join(sorted(missing))}")
    fingerprint = [
        (str(f.resolve().relative_to(path.parent, walk_up=True)),
         hashlib.sha256(f.read_bytes()).hexdigest())
        for f in files
    ]
    fingerprint += [
        (name, value)
        for name, value in (("max_output_tokens", max_output),
                            ("max_requests_per_job", max_requests))
        if value is not None
    ]
    return AppConfig(
        name=name,
        repository=repository,
        versions=versions,
        install=install,
        run=run,
        time_limit=time_limit,
        jobs_folder=(path.parent / _text(jobs, "folder")).resolve(),
        jobs_pattern=pattern,
        simulated_reply=reply,
        folder=path.parent,
        max_output_tokens=max_output,
        max_requests=max_requests or MAX_REQUESTS,
        sandbox_profile=profile,
        rehearsal=rehearsal,
        fingerprint=tuple(sorted(fingerprint)),
        simulated_tools=simulated_tools,
        shared_env=shared,
        named_files=_named_files(path.parent, data, [*install, *run]),
        named_jobs_folder=_as_written(path.parent, jobs["folder"]),
    )


def _named_files(folder: Path, data: dict, command: list[str]) -> tuple[Path, ...]:
    names = list(data.get("fingerprint_files", []))
    names += [data["sandbox_profile"]] if "sandbox_profile" in data else []
    for part in command:
        found = re.findall(r"\{config_dir\}([^\s:=,;'\"]*)", part)
        names += [rest.lstrip("/") or "." for rest in found]
    return tuple(sorted({_as_written(folder, name) for name in names}))


def _as_written(folder: Path, name: str) -> Path:
    return Path(os.path.normpath(folder / name))


def fill(text: str, **values: object) -> str:
    """Replace {source} and the like. Other braces are left as they are."""
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return text


def _known(table: dict, where: str, keys: set) -> None:
    unknown = set(table) - keys
    if unknown:
        raise ConfigError(f"Unknown entries in {where}: {', '.join(sorted(unknown))}.")


def _whole(table: dict, key: str, highest: int) -> int | None:
    value = table.get(key)
    if value is not None and (type(value) is not int or not 1 <= value <= highest):
        raise ConfigError(f"{key} must be a whole number from 1 to {highest}.")
    return value


def _text(table: dict, key: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{key} is missing or is not text.")
    return value


def _table(table: dict, key: str) -> dict:
    value = table.get(key)
    if not isinstance(value, dict) or not value:
        raise ConfigError(f"The [{key}] table is missing or empty.")
    return value


def _settings(value: object, where: str) -> dict[str, str]:
    if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
        raise ConfigError(f"{where} must be a table of text settings.")
    reserved = set(value) & RESERVED_SETTINGS
    if reserved:
        raise ConfigError(f"{where} cannot set {', '.join(sorted(reserved))}.")
    return value


def _command(table: dict, key: str, placeholders: set) -> tuple[str, ...]:
    value = table.get(key)
    if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{key} must be a list of text, such as [\"python\", \"app.py\"].")
    used = {name for part in value for name in re.findall(r"\{([a-z_]+)\}", part)}
    if used - placeholders:
        raise ConfigError(f"Unknown placeholders in {key}: {', '.join(sorted(used - placeholders))}")
    return tuple(value)
