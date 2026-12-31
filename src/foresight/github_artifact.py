"""Restores the database of recorded costs that an earlier recording saved on GitHub.

The recording workflow keeps the main database as a workflow artifact, which is a
file that GitHub stores with a workflow run. Any run can upload an artifact with
this name, also one of a pull request, so one is used only if GitHub says that the
recording workflow made it on the default branch of this repository. The design is
in docs/architecture/github-action.md, "Recorded costs".
"""

import http.client
import re
import sqlite3
import stat
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from contextlib import closing
from pathlib import Path

from foresight import github_comment
from foresight.github_comment import ATTEMPTS, PAGE, TIME_LIMIT, GitHubUnavailable

ARTIFACT = "foresight-database"  # The name that record/action.yml uploads under.
FILE = "foresight.db"  # The only file in it.
WORKFLOW = "foresight-record.yml"
MAX_PAGES = 20
MAX_BYTES = 1_000_000_000  # Of the zip, and of the database that is unpacked from it.
_CHUNK = 1 << 20
_FILE_NAME = re.compile(r"[A-Za-z0-9._ -]+\.ya?ml")


class Unusable(RuntimeError):
    """The database cannot be fetched or used, and trying again would not help."""


def restore(
    destination: Path,
    *,
    repository: str,
    repository_id: int,
    workflow: str,
    default_branch: str,
    token: str,
    api: str = github_comment.DEFAULT_API,
    sleep=time.sleep,
    recording: bool = False,
) -> tuple[str, str]:
    """Put the newest accepted database at destination, unless there already is one.

    Returns what happened and a sentence about it. "restored": the database is there.
    "older": it is there, but a newer one has expired. "none": GitHub answered that
    no recording saved one. "expired": one was saved, but GitHub has deleted it. If
    GitHub cannot say, or the database cannot be had, GitHubUnavailable, Unusable or
    ValueError is raised, so that nobody takes this for "none". recording says that
    a new recording asks, which may be told how to give up an earlier one.
    """
    if not _FILE_NAME.fullmatch(workflow):
        raise Unusable(f"The recording workflow must be given as a file name, such as {WORKFLOW}.")
    if not github_comment._REPOSITORY.fullmatch(repository) or not default_branch:
        raise Unusable("The repository or its default branch is not known.")
    if destination.exists():  # It may hold spending that no artifact has.
        return "restored", f"{destination} is there already and is kept."
    api = github_comment.api_address(api)
    token = github_comment.clean_token(token)
    send = github_comment.sender(api, token, sleep, permission="actions: read")
    base = f"{api}/repos/{repository}/actions"

    listed = []
    for page in range(1, MAX_PAGES + 1):
        found, more = send("GET", f"{base}/artifacts?name={ARTIFACT}&per_page={PAGE}&page={page}")
        if not isinstance(found, dict) or not isinstance(found.get("artifacts"), list):
            raise GitHubUnavailable("GitHub did not answer with a list of artifacts.")
        listed += found["artifacts"]
        if not more:
            break
    else:
        raise Unusable(f"There are more than {PAGE * MAX_PAGES} artifacts named {ARTIFACT}.")

    # The newest first. Each recording continues the one before it, so the newest
    # holds all earlier ones, also those of other commits.
    listed.sort(key=lambda one: (one.get("created_at") or "", one["id"]), reverse=True)
    expired, runs = False, {}

    def run_of(number: int) -> dict:
        if number not in runs:
            runs[number] = send("GET", f"{base}/runs/{number}")[0]
            if not isinstance(runs[number], dict):
                raise GitHubUnavailable("GitHub did not answer with a workflow run.")
        return runs[number]

    for one in listed:
        run = one.get("workflow_run") or {}
        # What the list itself says rules out most others without a further request.
        if (one.get("name") != ARTIFACT or run.get("head_branch") != default_branch
                or run.get("repository_id") != repository_id
                or run.get("head_repository_id") != repository_id):  # fmt: skip
            continue
        number = int(run["id"])
        if not _is_recording(run_of(number), repository_id, workflow, default_branch):
            continue
        if one.get("expired") is not False:
            expired = True
            continue
        _fetch(send, f"{base}/artifacts/{int(one['id'])}/zip", api, destination, sleep)
        said = (f"Restored the database that workflow run {number} saved on "
                f"{str(one.get('created_at'))[:10]}.")  # fmt: skip
        if expired:
            return "older", f"{said} A newer one has expired, so what it spent is not known."
        return "restored", said
    # A database that was saved by hand under another name of the workflow or branch
    # is an earlier record all the same. Only a pull request's or a fork's is not.
    for one in listed:
        run = one.get("workflow_run") or {}
        if (one.get("expired") is not False or run.get("repository_id") != repository_id
                or run.get("head_repository_id") != repository_id):  # fmt: skip
            continue
        made = run_of(int(run["id"]))
        if made.get("event") != "workflow_dispatch":
            continue
        file = str(made.get("path")).split("@")[0].rsplit("/", 1)[-1]
        said = (f"A {ARTIFACT} artifact was saved by the workflow file {file} on the branch "
                f"{made.get('head_branch')}, not by {workflow} on {default_branch}.")  # fmt: skip
        if recording:
            said += (" Rename the workflow file or the branch back. Only if that record may be "
                     "lost, delete the artifact: what it spent is then forgotten.")  # fmt: skip
        elif file != workflow:
            said += f" Set record-workflow to {file}."
        else:
            said += " Start the recording workflow, which says what to do."
        raise Unusable(said)
    if expired:
        return "expired", ("The newest recording has expired on GitHub, which keeps it for at "
                           "most 90 days.")  # fmt: skip
    others = f" {len(listed)} with this name were made otherwise." if listed else ""
    return "none", (f"No artifact {ARTIFACT} is from the workflow {workflow} on the branch "
                    f"{default_branch}.{others}")  # fmt: skip


def _is_recording(run: dict, repository_id: int, workflow: str, default_branch: str) -> bool:
    return (
        str(run.get("path")).split("@")[0] == f".github/workflows/{workflow}"
        and run.get("event") == "workflow_dispatch"
        and run.get("head_branch") == default_branch
        and (run.get("repository") or {}).get("id") == repository_id
        and (run.get("head_repository") or {}).get("id") == repository_id
    )


def _fetch(send, url: str, api: str, destination: Path, sleep) -> None:
    """Download and unpack one artifact. Nothing is left behind if this fails."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        archive, unpacked = Path(folder) / "artifact.zip", Path(folder) / FILE
        for attempt in range(1, ATTEMPTS + 1):
            # GitHub answers with the address of the file, which is valid for a minute.
            address = send("GET", url, redirect=True)[0]
            try:
                _download(address, api, archive)
                break
            except (OSError, http.client.HTTPException, ValueError) as error:
                if attempt == ATTEMPTS:  # The address holds a signature: it is not shown.
                    raise GitHubUnavailable(
                        f"The download failed ({type(error).__name__}), after {attempt} attempts."
                    ) from None
                sleep(2 ** (attempt - 1))
        _unpack(archive, unpacked)
        _check_database(unpacked)
        unpacked.replace(destination)


def _download(address: str, api: str, file: Path) -> None:
    """Fetch the file from another host, without the token and without a further redirect."""
    parts = urllib.parse.urlsplit(address)
    # Plain http only for a stand-in for GitHub on this computer.
    local = (parts.scheme == "http" and api.startswith("http:")
             and parts.hostname in ("127.0.0.1", "localhost"))  # fmt: skip
    if not (parts.scheme == "https" and parts.hostname or local):
        raise Unusable("GitHub did not give an https address for the download.")
    request = urllib.request.Request(address, headers={"User-Agent": "foresight"})
    size = 0
    with (github_comment.opener_for(address).open(request, timeout=TIME_LIMIT) as answer,
          open(file, "wb") as out):  # fmt: skip
        while chunk := answer.read(_CHUNK):
            size += len(chunk)
            if size > MAX_BYTES:
                raise Unusable(f"The artifact is larger than {MAX_BYTES} bytes.")
            out.write(chunk)
        # A connection that drops ends the reading without an error.
        stated = answer.headers.get("Content-Length")
        if stated and stated.isdigit() and size < int(stated):
            raise OSError("The download was cut off.")


def _unpack(archive: Path, file: Path) -> None:
    """Write the one expected file of a zip. The name in the zip is never used as a path."""
    try:
        with zipfile.ZipFile(archive) as zipped:
            entries = zipped.infolist()
            if len(entries) != 1 or entries[0].orig_filename != FILE:
                raise Unusable(f"The artifact does not hold exactly one file, {FILE}.")
            if stat.S_IFMT(entries[0].external_attr >> 16) not in (0, stat.S_IFREG):
                raise Unusable(f"{FILE} in the artifact is not a regular file.")
            size = 0
            with zipped.open(entries[0]) as source, open(file, "wb") as out:
                # Counted here: the size that the zip states may be wrong.
                while chunk := source.read(_CHUNK):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise Unusable(f"{FILE} unpacks to more than {MAX_BYTES} bytes.")
                    out.write(chunk)
    except Unusable:
        raise
    except Exception as error:  # A broken zip raises many kinds of error.
        raise Unusable(f"The artifact cannot be unpacked ({type(error).__name__}).") from None


def _check_database(file: Path) -> None:
    try:
        with closing(sqlite3.connect(f"{file.resolve().as_uri()}?mode=ro", uri=True)) as db:
            sound = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            sound = sound and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'requests'"
            ).fetchone() is not None
    except sqlite3.Error:
        sound = False
    if not sound:
        raise Unusable(f"{FILE} in the artifact is not a readable Foresight database.")


def save_copy(database: Path, file: Path) -> bool:
    """Write a complete copy of the database, to be uploaded. False if nothing is in it.

    SQLite's backup also takes what is still in a journal or write-ahead log beside
    the file, for example after a run that was killed.
    """
    if not database.exists():
        return False
    with closing(sqlite3.connect(database, timeout=30)) as source:
        tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master")}
        if "requests" not in tables or not source.execute(
            "SELECT 1 FROM requests LIMIT 1"
        ).fetchone():
            return False
        file.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(file)) as copy:
            source.backup(copy)
            copy.execute("PRAGMA journal_mode = DELETE")  # One file, with no log beside it.
    return True
