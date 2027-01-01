"""Tests of the record on GitHub: restoring it, saving it and the recording action.

GitHub is a local stand-in, and all replies of the AI are simulated. No shell
script of the actions reaches Foresight here: a stand-in records what it is given.
"""

import io
import json
import os
import re
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import textwrap
import threading
import time
import urllib.parse
import zipfile
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from foresight import __main__ as command_line
from foresight import github_artifact
from foresight import ledger as ledger_module
from foresight.github_comment import GitHubUnavailable
from test_app_integration import git, nothing_outside_the_test_folder  # noqa: F401
from test_github import ROOT, TOKEN, code, run_scripts
from test_recording import LONG, Repository
from test_report import no_real_provider  # noqa: F401

REPOSITORY_ID = 7
PATH = ".github/workflows/foresight-record.yml"
RECORD = (ROOT / "record" / "action.yml").read_text()
EXAMPLE = (ROOT / "docs" / "examples" / "foresight-record-workflow.yml").read_text()


class GitHub(ThreadingHTTPServer):
    """The artifacts and workflow runs of one repository, and the host of the files."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.artifacts, self.runs, self.files = [], {}, {}
        self.calls = []  # (path, the Authorization header)
        self.refuse = None  # A status for every request.
        self.location = None  # Where a download is redirected to, instead of the usual.
        self.url = f"http://127.0.0.1:{self.server_port}"
        # Another host name than the API's, as GitHub uses for the files.
        self.storage = f"http://localhost:{self.server_port}"

    def add(self, content=b"", *, expired=False, name=github_artifact.ARTIFACT, **changes):
        """Add an artifact and its run. Later ones are newer."""
        number = len(self.artifacts) + 1
        run = {"path": PATH, "event": "workflow_dispatch", "head_branch": "main",
               "repository": {"id": REPOSITORY_ID},
               "head_repository": {"id": REPOSITORY_ID}} | changes  # fmt: skip
        self.runs[100 + number] = run
        self.artifacts.append({
            "id": number, "name": name, "expired": expired,
            "created_at": f"2026-12-01T00:00:{number:02}Z",
            "workflow_run": {
                "id": 100 + number, "head_branch": run["head_branch"],
                "repository_id": run["repository"]["id"],
                "head_repository_id": run["head_repository"]["id"],
            },
        })  # fmt: skip
        self.files[number] = content
        return number

    def downloaded(self):
        return [path for path, _ in self.calls if path.startswith("/file/")]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        server = self.server
        server.calls.append((self.path, self.headers.get("Authorization")))
        parts = urllib.parse.urlsplit(self.path)
        if parts.path.startswith("/file/"):
            return self._send(200, server.files[int(parts.path.rsplit("/", 1)[1])])
        if server.refuse:
            return self._json({"message": f"Resource not accessible {TOKEN}"}, server.refuse)
        query = urllib.parse.parse_qs(parts.query)
        if parts.path.endswith("/actions/artifacts"):
            named = [a for a in server.artifacts if a["name"] == query["name"][0]]
            page, size = int(query["page"][0]), int(query["per_page"][0])
            links = {"Link": '<x>; rel="next"'} if page * size < len(named) else {}
            return self._json({"artifacts": named[(page - 1) * size : page * size]}, 200, links)
        if "/actions/runs/" in parts.path:
            return self._json(server.runs[int(parts.path.rsplit("/", 1)[1])])
        number = int(parts.path.split("/")[-2])
        address = server.location
        if address is None:
            address = f"{server.storage}/file/{number}"
        return self._send(302, b"", {"Location": address})

    def _json(self, content, status=200, headers=None):
        self._send(status, json.dumps(content).encode(), headers)

    def _send(self, status, data, headers=None):
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


@pytest.fixture
def github():
    server = GitHub()
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def database(tmp_path, note="one", *, table="requests"):
    file = tmp_path / f"{note}.db"
    with closing(sqlite3.connect(file)) as db, db:
        db.execute(f"CREATE TABLE {table} (note TEXT)")
        db.execute(f"INSERT INTO {table} VALUES (?)", (note,))
    return file.read_bytes()


def zipped(*entries):
    """A zip of (name, content) or (name, content, unix mode) entries."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content, *mode in entries:
            entry = zipfile.ZipInfo(name)
            entry.external_attr = (mode[0] if mode else stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, content, zipfile.ZIP_DEFLATED)
    return out.getvalue()


def restore(github, destination, **changes):
    options = {"repository": "owner/repo", "repository_id": REPOSITORY_ID,
               "workflow": "foresight-record.yml", "default_branch": "main", "token": TOKEN,
               "api": github.url, "sleep": lambda _: None} | changes  # fmt: skip
    return github_artifact.restore(destination, **options)


def note(file):
    with closing(sqlite3.connect(file)) as db:
        return db.execute("SELECT note FROM requests").fetchone()[0]


def test_only_the_recording_workflows_newest_artifact_is_used(github, tmp_path, monkeypatch):
    monkeypatch.setattr(github_artifact, "PAGE", 2)  # Several pages.

    def add(name, **changes):
        return github.add(zipped(("foresight.db", database(tmp_path, name))), **changes)

    add("older")
    add("right")
    # Each newer than the right one, and each with the same name.
    add("pull-request", event="pull_request")
    add("pull-request-branch", event="pull_request", head_branch="feature")
    add("other-workflow", path=".github/workflows/ci.yml")
    add("other-branch", head_branch="feature")
    add("fork", head_repository={"id": 8})
    add("other-repository", repository={"id": 8}, head_repository={"id": 8})
    add("expired", expired=True)
    destination = tmp_path / "data" / "foresight.db"
    found, said = restore(github, destination)
    assert found == "older" and "expired" in said and "workflow run 102" in said and note(destination) == "right"
    assert [path for path in (tmp_path / "data").iterdir()] == [destination]
    # The token goes to the API only, never to the host of the file.
    assert github.downloaded() == ["/file/2"]
    for path, header in github.calls:
        assert header == (None if path.startswith("/file/") else f"Bearer {TOKEN}")
    # An existing database is never replaced, and GitHub is not asked.
    calls = len(github.calls)
    assert restore(github, destination)[0] == "restored" and len(github.calls) == calls


def test_none_and_expired_are_told_apart(github, tmp_path):
    destination = tmp_path / "foresight.db"
    assert restore(github, destination)[0] == "none"
    github.add(event="pull_request")
    found, said = restore(github, destination)
    assert found == "none" and "1 with this name were made otherwise" in said
    github.add(expired=True)
    assert restore(github, destination)[0] == "expired"
    assert not destination.exists() and not github.downloaded()


@pytest.mark.parametrize("renamed", [{"path": ".github/workflows/costs.yml"},
                                     {"head_branch": "master"}])  # fmt: skip
def test_a_record_saved_under_another_name_is_not_taken_for_none(github, tmp_path, renamed):
    github.add(**renamed)
    with pytest.raises(github_artifact.Unusable) as refused:
        restore(github, tmp_path / "foresight.db")
    assert not github.downloaded()
    # A pull request is told what to set, and never to delete the paid record.
    file = renamed.get("path", PATH).rsplit("/", 1)[1]
    branch = renamed.get("head_branch", "main")
    said = str(refused.value)
    assert f"the workflow file {file} on the branch {branch}" in said and "delete" not in said
    assert (f"Set record-workflow to {file}." in said) == ("path" in renamed)
    # A new recording is told that too, and about deleting last.
    with pytest.raises(github_artifact.Unusable) as refused:
        restore(github, tmp_path / "foresight.db", recording=True)
    said = str(refused.value)
    assert f"the workflow file {file} on the branch {branch}" in said and len(said) <= 500
    assert said.index("Rename") < said.index("delete the artifact")
    assert said.endswith("what it spent is then forgotten.")


def test_a_download_that_is_cut_off_is_repeated(github, tmp_path, monkeypatch):
    github.add(zipped(("foresight.db", database(tmp_path))))
    send, cut = Handler._send, [True]

    def short(self, status, data, headers=None):
        if not (self.path.startswith("/file/") and cut):
            return send(self, status, data, headers)
        cut.pop()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data[:20])

    monkeypatch.setattr(Handler, "_send", short)
    assert restore(github, tmp_path / "data" / "foresight.db")[0] == "restored"
    assert github.downloaded() == ["/file/1", "/file/1"]


@pytest.mark.parametrize("address", ["http://example.com/file", "file:///etc/hosts", ""])
def test_the_download_is_followed_over_https_only(github, tmp_path, address):
    github.add()
    github.location = address
    with pytest.raises(github_artifact.Unusable, match="https"):
        restore(github, tmp_path / "foresight.db")


def test_a_second_redirect_is_not_followed(github, tmp_path):
    github.add()
    github.location = f"{github.url}/repos/owner/repo/actions/artifacts/1/zip"  # Redirects.
    with pytest.raises(GitHubUnavailable, match="download failed"):
        restore(github, tmp_path / "foresight.db")
    assert len(github.calls) < 20 and not (tmp_path / "foresight.db").exists()


@pytest.mark.parametrize(("case", "expected"), [
    ("two files", "exactly one file"),
    ("parent path", "exactly one file"),
    ("folder path", "exactly one file"),
    ("link", "not a regular file"),
    ("too large", "unpacks to more than"),
    ("not sqlite", "not a readable"),
    ("other sqlite", "not a readable"),
    ("not a zip", "cannot be unpacked"),
])  # fmt: skip
def test_a_bad_artifact_leaves_nothing(github, tmp_path, monkeypatch, case, expected):
    good = database(tmp_path)
    if case == "too large":  # Small as a zip, large when unpacked.
        monkeypatch.setattr(github_artifact, "MAX_BYTES", 10_000)
        good += bytes(1_000_000)
    content = {
        "two files": zipped(("foresight.db", good), ("more", b"x")),
        "parent path": zipped(("../foresight.db", good)),
        "folder path": zipped(("data/foresight.db", good)),
        "link": zipped(("foresight.db", b"/etc/passwd", stat.S_IFLNK | 0o777)),
        "too large": zipped(("foresight.db", good)),
        "not sqlite": zipped(("foresight.db", b"hello")),
        "other sqlite": zipped(("foresight.db", database(tmp_path, "x", table="other"))),
        "not a zip": b"hello",
    }[case]
    github.add(content)
    folder = tmp_path / "data"
    with pytest.raises(github_artifact.Unusable, match=expected):
        restore(github, folder / "foresight.db")
    assert list(folder.iterdir()) == [] and not (tmp_path / "foresight.db").exists()


def environment(monkeypatch, api):
    for name, value in (("GITHUB_REPOSITORY", "owner/repo"), ("GITHUB_TOKEN", TOKEN),
                        ("GITHUB_REPOSITORY_ID", str(REPOSITORY_ID)), ("GITHUB_API_URL", api)):  # fmt: skip
        monkeypatch.setenv(name, value)


RESTORE = ["restore", "--default-branch", "main"]


def test_a_refusal_or_no_connection_is_never_taken_for_no_record(github, monkeypatch, capsys):
    monkeypatch.setattr(time, "sleep", lambda _: None)
    environment(monkeypatch, github.url)
    assert command_line.main(RESTORE) == command_line.NO_DATABASE
    capsys.readouterr()
    github.refuse = 403
    assert command_line.main(RESTORE) == command_line.NOT_RESTORED
    out = capsys.readouterr().out
    assert "actions: read" in out and TOKEN not in out and out.count("\n") == 1
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        environment(monkeypatch, f"http://127.0.0.1:{free.getsockname()[1]}")
    assert command_line.main(RESTORE) == command_line.NOT_RESTORED
    assert "GET failed" in capsys.readouterr().out
    assert not ledger_module.DEFAULT_PATH.exists()


def test_the_copy_to_upload_is_complete(tmp_path):
    source, copy = tmp_path / "source.db", tmp_path / "out" / "foresight.db"
    assert not github_artifact.save_copy(source, copy) and not source.exists()
    ledger_module.Ledger(source).close()
    assert not github_artifact.save_copy(source, copy) and not copy.exists()  # No request.
    with closing(sqlite3.connect(source)) as db:  # Kept open, so the log is not merged.
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA wal_autocheckpoint = 0")
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS extra (note)")
            db.execute("INSERT INTO requests (started_at, experiment, app_type, job_id,"
                       " app_version, run_number, step, request_key, request_model,"
                       " request_json, status, reserved_nanodollars)"
                       " VALUES ('', '', '', '', '', 1, 1, '', '', '', 'reserved', 5)")  # fmt: skip
        assert (tmp_path / "source.db-wal").stat().st_size > 0
        assert github_artifact.save_copy(source, copy)
    assert [file.name for file in copy.parent.iterdir()] == ["foresight.db"]
    ledger = ledger_module.Ledger(copy)
    assert ledger.amount_used() == 5
    ledger.close()


def test_from_a_recording_to_the_prediction_on_a_new_machine(github, tmp_path, monkeypatch):
    repo = Repository(tmp_path)
    recorded = repo.commit()
    summary = tmp_path / "summary.md"
    assert repo.record(monkeypatch, recorded, "1", "--summary", str(summary)) == 0
    assert "- Jobs with a usable cost: 4 of 4\n" in summary.read_text()
    assert "- Stopped early: no\n" in summary.read_text()
    copy = tmp_path / "upload" / "foresight.db"
    assert command_line.main(["export", "--output", str(copy)]) == 0
    github.add(zipped(("foresight.db", copy.read_bytes())))
    merge_base = repo.commit(note="unrelated")
    head = repo.commit(LONG)

    # Another runner: an empty folder for the database and for the sources.
    fresh = tmp_path / "fresh"
    monkeypatch.setattr(ledger_module, "DEFAULT_PATH", fresh / "data" / "foresight.db")
    repo.folder = fresh
    environment(monkeypatch, github.url)
    assert command_line.main(RESTORE) == 0
    assert repo.report(monkeypatch, head, merge_base) == 0
    found = repo.found()
    assert found["result"].endswith("increase") and found["recorded"]["commit"] == recorded
    assert found["newly_spent"] > 0 and f"`{recorded[:8]}`" in repo.comment()


def test_the_comment_gives_the_true_reason_for_a_missing_record(tmp_path, monkeypatch):
    repo = Repository(tmp_path)
    merge_base = repo.commit()
    head = repo.commit(LONG)
    problem = "GitHub refused GET (403: no). Check the permission actions: read."
    assert repo.report(monkeypatch, head, merge_base, "--record-problem", problem) == 1
    first = repo.comment().splitlines()[0]
    assert "because the recorded costs could not be restored.**" in first
    assert problem in first and "recorded yet" not in repo.comment()
    assert repo.found()["newly_spent"] == 0 and not ledger_module.DEFAULT_PATH.exists()


# "record" itself, cancelled while an answer is on its way.

CANCELLED = """
import pathlib, sys, time
import anthropic
from foresight import __main__ as command_line
from foresight import ledger, recorder
from foresight.simulated import SimulatedClaude

database, apps, waiting, *arguments = sys.argv[1:]
ledger.DEFAULT_PATH = recorder.DEFAULT_PATH = pathlib.Path(database)


class Provider(SimulatedClaude):
    def create(self, **request):
        if len(self.requests) == 2:  # The third answer never comes.
            pathlib.Path(waiting).write_text("")
            time.sleep(60)
        return super().create(**request)


provider = Provider()
anthropic.Anthropic = lambda: provider
sys.exit(command_line.main(arguments, apps_root=apps))
"""


def test_a_cancelled_recording_keeps_finished_jobs_and_the_reservation(tmp_path):
    repo = Repository(tmp_path)
    recorded = repo.commit()
    driver, waiting = tmp_path / "driver.py", tmp_path / "waiting"
    driver.write_text(CANCELLED)
    database = ledger_module.DEFAULT_PATH
    command = subprocess.Popen([
        sys.executable, str(driver), str(database), str(tmp_path / "apps"), str(waiting),
        "record", "--config", str(repo.root / "foresight.toml"), "--commit", recorded,
        "--paid", "--approved-dollars", "1", "--experiment", "record", "--new-database",
        "--workers", "1",
    ])  # fmt: skip
    try:
        for _ in range(1500):
            if waiting.exists() or command.poll() is not None:
                break
            time.sleep(0.02)
        assert waiting.exists()
        command.send_signal(signal.SIGTERM)
        time.sleep(1)  # GitHub kills what is still running a little later.
    finally:
        command.kill()
        command.wait(timeout=30)
    copy = tmp_path / "upload" / "foresight.db"
    assert command_line.main(["export", "--output", str(copy)]) == 0
    with closing(sqlite3.connect(copy)) as db:
        statuses = [row[0] for row in db.execute("SELECT status FROM requests ORDER BY id")]
        finished = db.execute("SELECT COUNT(*) FROM app_runs WHERE finished = 1").fetchone()[0]
    assert statuses == ["completed", "completed", "reserved"] and finished == 2


# The scripts of record/action.yml, run with a stand-in for Foresight.

STAND_IN = """
import json, os, signal, sys, time
with open(os.environ["CALLS"], "a") as calls:
    calls.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ)}) + "\\n")
print("::error::from outside", flush=True)
if os.environ.get("WAIT"):
    def stop(*_):
        open(os.environ["WAIT"], "w").write("stopped")
        sys.exit(130)
    signal.signal(signal.SIGTERM, stop)
    open(os.environ["WAIT"], "w").write("waiting")
    time.sleep(20)
if "export" in sys.argv and os.environ.get("CODE", "0") == "0":
    print("Written")
sys.exit(int(os.environ.get("CODE", "0")))
"""


def script(name, text=RECORD):
    step = next(s for s in re.split(r"(?m)^    - name: ", text) if s.startswith(name))
    return ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c",
            textwrap.dedent(run_scripts(step)[0])]  # fmt: skip


@pytest.fixture
def runner(tmp_path):
    """A folder laid out as on a runner, and the variables that every step gets."""
    python = tmp_path / "foresight" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(f"#!{sys.executable}{STAND_IN}")
    python.chmod(0o755)
    (tmp_path / "foresight" / "record").mkdir()
    return tmp_path, {
        "PATH": os.environ["PATH"], "RUNNER_TEMP": str(tmp_path),
        "CALLS": str(tmp_path / "calls"), "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "ACTION_PATH": str(tmp_path / "foresight" / "record"),
    }  # fmt: skip


def run_step(runner, name, **extra):
    folder, env = runner
    for file in ("calls", "output", "summary"):
        (folder / file).unlink(missing_ok=True)
    done = subprocess.run(script(name), env=env | extra, capture_output=True, text=True)
    read = lambda file: (folder / file).read_text() if (folder / file).exists() else ""  # noqa: E731
    calls = [json.loads(line) for line in read("calls").splitlines()]
    return done, calls, dict(line.split("=", 1) for line in read("output").splitlines())


START = {
    "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
    "DEFAULT_BRANCH": "main", "FORK": "false", "VISIBILITY": "private", "ALLOW_PUBLIC": "false",
    "HAS_KEY": "true", "MAX_DOLLARS": "2.50", "TOTAL_DOLLARS": "75", "COMMIT": "",
}  # fmt: skip


@pytest.mark.parametrize("changes", [
    {}, {"VISIBILITY": "internal"}, {"VISIBILITY": "public", "ALLOW_PUBLIC": "true"},
    {"COMMIT": "a" * 40}, {"MAX_DOLLARS": ".5"},
])  # fmt: skip
def test_a_recording_that_may_start(runner, changes):
    assert run_step(runner, "Check the start", **(START | changes))[0].returncode == 0


@pytest.mark.parametrize(("changes", "because"), [
    ({"GITHUB_EVENT_NAME": "pull_request"}, "started by hand"),
    ({"GITHUB_REF": "refs/heads/feature"}, "default branch only"),
    ({"GITHUB_REF": "refs/tags/main"}, "default branch only"),
    ({"DEFAULT_BRANCH": ""}, "default branch only"),
    ({"FORK": "true"}, "fork"),
    ({"FORK": ""}, "fork"),
    ({"VISIBILITY": "public"}, "public repository"),
    ({"VISIBILITY": ""}, "public repository"),
    ({"HAS_KEY": "false"}, "No API key"),
    ({"MAX_DOLLARS": ""}, "max-dollars"),
    ({"MAX_DOLLARS": "0.00"}, "max-dollars"),
    ({"MAX_DOLLARS": "-1"}, "max-dollars"),
    ({"MAX_DOLLARS": "1e3"}, "max-dollars"),
    ({"TOTAL_DOLLARS": ""}, "total-dollars"),
    ({"TOTAL_DOLLARS": "0"}, "total-dollars"),
    ({"TOTAL_DOLLARS": "inf"}, "total-dollars"),
    ({"TOTAL_DOLLARS": "-100"}, "total-dollars"),
    ({"COMMIT": "main"}, "40-character"),
])  # fmt: skip
def test_a_recording_that_is_refused_before_anything(runner, changes, because):
    done = run_step(runner, "Check the start", **(START | changes))[0]
    assert done.returncode == 1 and because in done.stdout and "Nothing was paid." in done.stdout


def test_the_recorded_commit_is_checked_out_and_on_the_default_branch(runner):
    folder = runner[0] / "application"
    folder.mkdir()
    git(folder, "init", "--quiet", "--initial-branch=main")
    (folder / "app.toml").write_text("")
    git(folder, "add", "-A")
    git(folder, "commit", "--quiet", "-m", "one")
    old = git(folder, "rev-parse", "HEAD")
    git(folder, "commit", "--quiet", "--allow-empty", "-m", "two")
    new = git(folder, "rev-parse", "HEAD")
    git(folder, "checkout", "--quiet", "-b", "side", old)
    git(folder, "commit", "--quiet", "--allow-empty", "-m", "aside")
    aside = git(folder, "rev-parse", "HEAD")

    def check(checkout, commit):
        git(folder, "checkout", "--quiet", checkout)
        done, _, outputs = run_step(
            runner, "Check the commit", CONFIG=str(folder / "app.toml"), INPUT_COMMIT=commit,
            GITHUB_SHA=new,
        )
        return done.returncode, outputs.get("commit")

    assert check(new, "") == (0, new)
    assert check(old, old) == (0, old)
    assert check(new, old) == (1, None)  # Not the checkout.
    assert check(aside, aside) == (1, None)  # Not on the default branch.


@pytest.mark.parametrize(("restore_code", "new"), [
    (0, "false"), (3, "true"), (4, "true"), (5, "false"), (1, None), (2, None),
])  # fmt: skip
def test_a_new_database_only_if_github_said_that_there_is_none(runner, restore_code, new):
    ref = "owner/repo/.github/workflows/foresight-record.yml@refs/heads/main"
    done, [call], outputs = run_step(
        runner, "Restore the earlier record", CODE=str(restore_code), WORKFLOW_REF=ref,
        DEFAULT_BRANCH="main", GITHUB_TOKEN=TOKEN,
    )
    assert (done.returncode != 0) == (new is None) and outputs.get("new") == new
    arguments = command_line._parser().parse_args(call["argv"][call["argv"].index("foresight") + 1:])
    assert arguments.workflow == "foresight-record.yml" and arguments.recording


def record_step(runner, config="app.toml", commit="a" * 40, **extra):
    done, [call], _ = run_step(
        runner, "Record the costs", CONFIG=config, COMMIT=commit, MAX_DOLLARS="3",
        ANTHROPIC_API_KEY="sk-ant-x", TOTAL_DOLLARS="150",
        **({"NEW_DATABASE": "false"} | extra),
    )
    assert "GITHUB_TOKEN" not in call["env"]
    return done, command_line._parser().parse_args(call["argv"][call["argv"].index("foresight") + 1:])


def test_the_record_command_of_the_action(runner):
    done, first = record_step(runner, NEW_DATABASE="true")
    assert done.returncode == 0 and first.paid and first.new_database
    assert first.total_limit == "150"
    assert first.approved_dollars == "3" and first.summary.endswith("summary")
    # The same name for the same commit and file, so that the limit covers every start.
    again = record_step(runner, config="./app.toml")[1]
    assert not again.new_database and again.experiment == first.experiment
    assert record_step(runner, commit="b" * 40)[1].experiment != first.experiment
    assert record_step(runner, config="other.toml")[1].experiment != first.experiment
    lines = done.stdout.splitlines()
    stop = next(line for line in lines if line.startswith("::stop-commands::"))
    resume = f"::{stop.removeprefix('::stop-commands::')}::"
    assert lines.index(stop) < lines.index("::error::from outside") < lines.index(resume)
    assert "did not finish" in (runner[0] / "summary").read_text()
    failed, _ = record_step(runner, CODE="2")
    assert failed.returncode == 2


def test_a_cancelled_run_stops_the_recording(runner):
    folder, env = runner
    state = folder / "state"
    env = env | {"CONFIG": "app.toml", "COMMIT": "a" * 40, "MAX_DOLLARS": "3", "TOTAL_DOLLARS": "75",
                 "NEW_DATABASE": "false", "WAIT": str(state)}  # fmt: skip
    # Tests that run in the background ignore SIGINT, and a shell that inherits this
    # could not catch it.
    step = subprocess.Popen(script("Record the costs"), env=env, stdout=subprocess.PIPE,
                            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))  # fmt: skip
    for _ in range(500):
        if state.exists() and state.read_text() == "waiting":
            break
        time.sleep(0.02)
    step.send_signal(signal.SIGINT)  # What GitHub sends first, to the shell alone.
    step.communicate(timeout=30)
    assert state.read_text() == "stopped" and step.returncode == 130


@pytest.mark.parametrize(("export_code", "saved", "fails"), [
    (0, True, False), (3, False, False), (1, False, True),
])  # fmt: skip
def test_what_is_uploaded(runner, export_code, saved, fails):
    root = runner[0] / "foresight"
    done, calls, outputs = run_step(runner, "Copy the database")  # No database yet.
    assert done.returncode == 0 and not calls and not outputs
    (root / "data").mkdir()
    (root / "data" / "foresight.db").write_text("")
    done, _, outputs = run_step(runner, "Copy the database", CODE=str(export_code))
    assert (done.returncode != 0) == fails and ("file" in outputs) == saved
    if saved:
        assert outputs["file"].endswith("/foresight.db")


def test_the_recording_action_and_its_example():
    assert not any("${{" in text for text in run_scripts(RECORD) + run_scripts(EXAMPLE))
    steps = re.split(r"(?m)^    - name: ", RECORD)[1:]
    named = {step.split("\n")[0]: step for step in steps}
    # Saved also after a failed or cancelled step, under the name that is looked for.
    assert "      if: always()\n" in named["Copy the database"]
    save, again = named["Save the database"], named["Save the database once more"]
    assert "if: always() && steps.export.outputs.file != ''" in save
    assert "id: save\n" in save and "continue-on-error: true\n" in save
    assert "if: always() && steps.save.outcome == 'failure'\n" in again
    # Only a failure of both uploads fails the job, and nothing hides another failure.
    assert RECORD.count("continue-on-error") == 1
    upload = lambda step: step[step.index("      uses:") :].rstrip()  # noqa: E731
    assert upload(save).split("\n\n")[0] == upload(again)
    assert f"name: {github_artifact.ARTIFACT}\n" in save and "retention-days: 90" in save
    assert re.findall(r"uses:\s*(\S+)", code(RECORD)) == [
        "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"
    ] * 2
    assert RECORD.count("${{ inputs.anthropic-api-key }}") == 1
    for used in re.findall(r"uses:\s*(\S+)", code(EXAMPLE)):
        assert re.fullmatch(r"(actions/checkout|isaacchoi031014/foresight/record)@[0-9a-f]{40}", used)
    version = lambda text: re.findall(r"foresight(?:/record)?@(\w+)", code(text))  # noqa: E731
    pull_request = (ROOT / "docs" / "examples" / "foresight-workflow.yml").read_text()
    assert len(version(EXAMPLE)) == 1 and version(EXAMPLE) == version(pull_request)
    assert re.findall(r"(?m)^on:\n((?:  .*\n)+)", EXAMPLE)[0].startswith("  workflow_dispatch:\n")
    assert "pull_request" not in code(EXAMPLE)
    assert "permissions:\n  contents: read\n  actions: read\n\n" in EXAMPLE
    assert "group: foresight-record\n  cancel-in-progress: false\n" in EXAMPLE
    assert re.search(r"max-dollars:\n(        .*\n)*?        required: true", EXAMPLE)
    assert "default:" not in code(EXAMPLE)
    assert "ref: ${{ inputs.commit || github.sha }}" in EXAMPLE
