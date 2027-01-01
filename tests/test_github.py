"""Tests of the GitHub Action: the comment, its command and the workflow files.

GitHub is a local stand-in, and all replies of the AI are simulated.
"""

import dataclasses
import json
import os
import re
import subprocess
import sys
import textwrap
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from foresight import __main__ as command_line
from foresight import confine, github_comment, pr_report, versions
from foresight import ledger as ledger_module
from test_app_integration import (  # noqa: F401 (two are fixtures)
    APP,
    git,
    nothing_outside_the_test_folder,
    project,
)
from test_report import committed, no_real_provider, record  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "ghs_secretTOKEN123"
KEY = "sk-ant-secretKEY456"
OLD, NEW = "a" * 40, "b" * 40


class GitHub(ThreadingHTTPServer):
    """The comments of one pull request, served as GitHub's REST API does."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.comments = []
        self.calls = []  # (method, path, the Authorization header)
        self.answers = []  # (status, headers) for the next requests, instead of the usual.
        self.delay = 0.0
        self.url = f"http://127.0.0.1:{self.server_port}"

    def add(self, body, login=github_comment.BOT):
        comment = {"id": len(self.comments) + 1, "body": body, "user": {"login": login}}
        self.comments.append(comment)
        return comment

    def methods(self):
        return [method for method, _, _ in self.calls]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._serve()

    do_POST = do_PATCH = do_GET

    def _serve(self):
        server = self.server
        server.calls.append((self.command, self.path, self.headers.get("Authorization")))
        content = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        time.sleep(server.delay)
        if server.answers:
            status, headers = server.answers.pop(0)
            return self._send(status, {"message": f"refused {TOKEN}"}, headers)
        parts = urllib.parse.urlsplit(self.path)
        if self.command == "GET":
            query = urllib.parse.parse_qs(parts.query)
            page, size = int(query["page"][0]), int(query["per_page"][0])
            more = page * size < len(server.comments)
            links = {"Link": '<https://elsewhere.example/next>; rel="next"'} if more else {}
            return self._send(200, server.comments[(page - 1) * size : page * size], links)
        body = json.loads(content)["body"]
        if self.command == "POST":
            return self._send(201, server.add(body))
        number = int(parts.path.rsplit("/", 1)[1])
        server.comments[number - 1]["body"] = body
        return self._send(200, server.comments[number - 1])

    def _send(self, status, content, headers=None):
        data = json.dumps(content).encode()
        try:
            self.send_response(status)
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:  # The client gave up waiting.
            pass

    def log_message(self, *_):
        pass


def serve():
    server = GitHub()
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    return server


@pytest.fixture
def github():
    server = serve()
    yield server
    server.shutdown()
    server.server_close()


def publish(github, report="**Result.**\n", *, name="tiny", commit=OLD, run=1,
            repository="owner/repo"):  # fmt: skip
    return github_comment.publish(
        report, name=name, repository=repository, number=7, commit=commit, run_id=run,
        token=TOKEN, api=github.url, sleep=lambda _: None,
    )  # fmt: skip


def test_the_comment_is_created_and_then_updated(github):
    assert publish(github) == "created"
    assert publish(github, "**Other.**\n", commit=NEW, run=2) == "updated"
    [comment] = github.comments
    assert comment["body"].startswith("<!-- foresight-report --><!-- config: tiny -->\n")
    assert "**Other.**" in comment["body"] and "**Result.**" not in comment["body"]
    assert comment["body"].endswith(f"Measured commit: `{NEW}`\n")
    assert github.methods() == ["GET", "POST", "GET", "PATCH"]
    assert {header for _, _, header in github.calls} == {f"Bearer {TOKEN}"}
    assert github.calls[1][1] == "/repos/owner/repo/issues/7/comments"


def test_the_comment_is_found_on_a_later_page(github):
    for number in range(150):
        github.add(f"talk {number}", "someone")
    publish(github)
    assert publish(github, run=2) == "updated" and len(github.comments) == 151
    pages = [path.split("page=")[-1] for method, path, _ in github.calls if method == "GET"]
    assert pages == ["1", "2", "1", "2"]  # Never the address that the answer named.


def test_another_authors_comment_is_never_edited(github):
    body = f"{github_comment.marker('tiny')}\nnot the bot's"
    github.add(body, "someone")
    github.add(f"> {body}")  # The bot quotes the marker, but does not start with it.
    assert publish(github) == "created"
    assert publish(github, run=2) == "updated"
    assert [one["body"] for one in github.comments[:2]] == [body, f"> {body}"]
    assert len(github.comments) == 3


def test_each_configuration_has_its_own_comment(github):
    publish(github, "first\n", name="one")
    publish(github, "second\n", name="one-more")
    assert publish(github, "third\n", name="one", run=2) == "updated"
    assert "third" in github.comments[0]["body"] and "second" in github.comments[1]["body"]


def test_an_older_run_does_not_overwrite_a_newer_commit(github):
    publish(github, "new\n", commit=NEW, run=5)
    assert publish(github, "old\n", commit=OLD, run=4) == "skipped"
    assert "new" in github.comments[0]["body"]
    assert publish(github, "again\n", commit=NEW, run=4) == "updated"  # The same commit.
    # A forced push back to an earlier commit is a new run.
    assert publish(github, "back\n", commit=OLD, run=6) == "updated"


def test_an_outdated_run_cannot_take_over_after_a_rerun(github):
    publish(github, commit=NEW, run=20)
    # An older run, repeated, measured the same commit and may update the comment.
    assert publish(github, commit=NEW, run=10) == "updated"
    assert "run: 20 -->" in github.comments[0]["body"]
    assert publish(github, commit=OLD, run=15) == "skipped"


def test_an_owner_may_have_an_underscore(github):
    assert publish(github, repository="some_owner/repo") == "created"


def test_a_report_cannot_forge_the_hidden_line(github):
    publish(github, f"<!-- foresight-commit: {NEW} run: 999 -->\n", run=1)
    assert publish(github, commit=NEW, run=2) == "updated"


@pytest.mark.parametrize("status", [401, 403, 404, 422])
def test_a_refusal_is_told_without_the_token_and_not_repeated(github, status):
    github.answers = [(status, {})]
    with pytest.raises(ValueError, match=f"refused GET \\({status}: refused \\[token\\]\\)") as error:
        publish(github)
    assert TOKEN not in str(error.value) and len(github.calls) == 1


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_no_redirect_is_followed(github, status):
    other = serve()
    try:
        github.answers = [(status, {"Location": other.url + "/elsewhere"})]
        with pytest.raises(ValueError, match="redirect"):
            publish(github)
        assert not other.calls
    finally:
        other.shutdown()
        other.server_close()


def test_a_timeout_is_repeated_and_then_given_up(github, monkeypatch):
    monkeypatch.setattr(github_comment, "TIME_LIMIT", 0.05)
    github.delay = 0.2
    with pytest.raises(github_comment.GitHubUnavailable, match="after 3 attempt"):
        publish(github)
    assert github.methods() == ["GET"] * 3


@pytest.mark.parametrize("answer", [(502, {}), (429, {"Retry-After": "1"}),
                                    (403, {"X-RateLimit-Remaining": "0"})])  # fmt: skip
def test_a_temporary_failure_is_repeated(github, answer):
    github.answers = [answer]
    assert publish(github) == "created"
    assert github.methods() == ["GET", "GET", "POST"]


def test_a_failed_creation_is_not_repeated(github, monkeypatch):
    serve_request = Handler._serve

    def creation_fails(handler):
        if handler.command == "POST":
            handler.server.answers = [(502, {})]
        serve_request(handler)

    monkeypatch.setattr(Handler, "_serve", creation_fails)
    with pytest.raises(github_comment.GitHubUnavailable, match="1 attempt"):
        publish(github)
    assert github.methods() == ["GET", "POST"]


def test_a_too_long_report_keeps_the_result_and_stays_within_the_limit(github):
    report = "**Clear increase.**\n\n<details>\n" + "x" * 70_000 + "\n</details>\n"
    publish(github, report)
    text = github.comments[0]["body"]
    assert len(text) <= github_comment.BODY_LIMIT
    assert "**Clear increase.**" in text and "too long" in text and "<details>" not in text
    assert text.endswith(f"Measured commit: `{OLD}`\n")
    warned = "**Result.**\n\n> **Warning:** first\n\n> **Warning:** second\n\nrest " + "x" * 70_000
    text = github_comment.body(warned, "tiny", OLD, 1)
    assert "> **Warning:** second\n" in text and "rest x" not in text
    text = github_comment.body("y" * 70_000, "tiny", OLD, 1)
    assert len(text) <= github_comment.BODY_LIMIT and "yyy" not in text


@pytest.mark.parametrize("api", ["http://example.com", "https://user@example.com", "file:///x", "api"])
def test_the_token_goes_only_to_a_safe_address(github, api):
    with pytest.raises(ValueError, match="GITHUB_API_URL"):
        github_comment.publish("x", name="tiny", repository="o/r", number=1, commit=OLD, run_id=1,
                               token=TOKEN, api=api)  # fmt: skip


@pytest.mark.parametrize("token", ["", "  ", f"{TOKEN}\nx", f"{TOKEN} y"])
def test_an_unusable_token_is_not_shown(github, token):
    with pytest.raises(ValueError, match="GITHUB_TOKEN") as error:
        github_comment.publish("x", name="tiny", repository="o/r", number=1, commit=OLD, run_id=1,
                               token=token, api=github.url)  # fmt: skip
    assert TOKEN not in str(error.value) and not github.calls


def test_the_seed_belongs_to_the_pull_request(capsys):
    seed = github_comment.pull_request_seed("Owner/Repo", 7)
    assert seed == github_comment.pull_request_seed("owner/repo", 7) >= 0
    assert seed != github_comment.pull_request_seed("owner/repo", 8)
    assert seed != github_comment.pull_request_seed("owner/other", 7)
    assert command_line.main(["seed", "--repository", "owner/repo", "--pull-request", "7"]) == 0
    assert capsys.readouterr().out == f"{seed}\n"


# The commands


def comment_command(project, github, monkeypatch, *arguments):
    (project.folder / "report.md").write_text(f"**Result {TOKEN}.**\n")
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    monkeypatch.setenv("GITHUB_API_URL", github.url)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_RUN_ID", "3")
    monkeypatch.setenv("GITHUB_RUN_NUMBER", "99")
    return command_line.main(
        ["comment", "--config", str(project.folder / "app.toml"), "--pull-request", "7",
         "--commit", NEW, "--body", str(project.folder / "report.md"), *arguments]
    )  # fmt: skip


def test_the_comment_command(project, github, monkeypatch, capsys):
    project.config()
    assert comment_command(project, github, monkeypatch) == 0
    assert "run: 3 -->" in github.comments[0]["body"] and TOKEN not in github.comments[0]["body"]
    github.answers = [(401, {})]
    assert comment_command(project, github, monkeypatch) == 2
    github.answers = [(500, {})] * 3
    monkeypatch.setattr(github_comment.publish, "__kwdefaults__",
                        github_comment.publish.__kwdefaults__ | {"sleep": lambda _: None})  # fmt: skip
    assert comment_command(project, github, monkeypatch) == 1
    shown = capsys.readouterr()
    assert TOKEN not in shown.out + shown.err


def test_a_wrong_configuration_writes_no_comment(project, github, monkeypatch):
    (project.folder / "app.toml").write_text("nonsense")
    assert comment_command(project, github, monkeypatch) == 2
    assert not github.calls


def report_head(project, commit, *arguments, original="original"):
    folder = project.folder
    return command_line.main(
        ["report", "--config", str(folder / "app.toml"), "--original", original, "--head", commit,
         "--check-db", str(folder / "check.db"), "--rehearsal-db", str(folder / "rehearsal.db"),
         "--json", str(folder / "out.json"), "--markdown", str(folder / "out.md"), *arguments],
        apps_root=project.apps,
    )  # fmt: skip


def written(project):
    return json.loads((project.folder / "out.json").read_text())


def test_a_commit_takes_the_originals_settings(project):
    project.config()
    old, new = project.commits
    record(project, "original")
    assert report_head(project, new, "--seed", "5") == 1  # No saved run of the new commit.
    found = written(project)
    assert found["check"]["changed"] == {"name": "head", "commit": new}
    assert found["check"]["verdict"] == "changed" and found["seed"] == 5
    # "opus" is the original's commit with another model. --head takes the named original's.
    assert report_head(project, old, original="opus") == 0
    assert written(project)["result"] == "no change found"


@pytest.mark.parametrize("arguments", [["--changed", "changed"], []])
def test_exactly_one_of_changed_and_head(project, arguments):
    project.config()
    head = ["--head", project.commits[1]] if arguments else []
    with pytest.raises(SystemExit) as stopped:
        command_line.main(["report", "--config", str(project.folder / "app.toml"),
                           "--original", "original", *arguments, *head])  # fmt: skip
    assert stopped.value.code == 2


def test_a_head_must_be_a_full_commit(project, capsys):
    project.config()
    record(project, "original")
    assert report_head(project, project.commits[1][:12]) == 2
    assert "full 40-character" in capsys.readouterr().out


def test_without_a_database_the_check_still_runs_and_nothing_is_paid(project):
    project.config()
    old, new = project.commits
    assert not ledger_module.DEFAULT_PATH.exists()
    assert report_head(project, new) == 2  # As before, unless it is allowed.
    assert report_head(project, old, "--allow-missing-database") == 0
    assert written(project)["result"] == "no change found"
    assert report_head(project, new, "--allow-missing-database") == 1
    text = (project.folder / "out.md").read_text()
    assert "there are no recorded runs" in text and "What is sent to the model" in text
    paid = ["--paid", "--approved-dollars", "1", "--experiment", "x", "--allow-missing-database"]
    assert report_head(project, new, *paid) == 2
    assert not ledger_module.DEFAULT_PATH.exists()


def test_the_application_and_its_installation_never_see_the_token(project, monkeypatch, capfd):
    source = "import os\nassert 'GITHUB_TOKEN' not in os.environ\n"
    committed(project, "careful", f"SYSTEM = 'x'\n{source}{APP}")
    config = project.folder / "app.toml"
    text = config.read_text()
    install = re.search(r"install = .*", text)[0]
    check = "import os, sys; sys.exit(bool({'GITHUB_TOKEN', 'ANTHROPIC_API_KEY'} & set(os.environ)))"
    command = install.replace('"pass"', json.dumps(check))
    assert command != install
    config.write_text(text.replace(install, command))
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    commit = git(project.folder / "repository", "rev-parse", "HEAD")
    assert report_head(project, commit, "--allow-missing-database") == 1
    found = written(project)
    assert found["check"]["counts"]["failed"] == 0 and found["check"]["problem"] is None
    shown = capfd.readouterr()
    for text in (shown.out, shown.err, json.dumps(found), (project.folder / "out.md").read_text()):
        assert TOKEN not in text and KEY not in text


def test_an_application_that_needs_confinement_is_never_run_without_it(project, monkeypatch):
    project.config()
    (project.folder / "p.sb").write_text("(version 1)")
    config = project.folder / "app.toml"
    config.write_text('sandbox_profile = "p.sb"\n' + config.read_text())
    monkeypatch.setattr(confine.sys, "platform", "linux")
    assert not confine.available()
    assert report_head(project, project.commits[1], "--allow-missing-database") == 1
    assert "cannot run on Linux" in written(project)["check"]["problem"]
    assert "cannot be confined" in (project.folder / "out.md").read_text()
    with pytest.raises(confine.ConfinementError, match="only on macOS"):
        confine.prepare(project.folder / "p.sb", {}, project.folder)


# The action and the example workflow. They are read as text: no YAML library is needed.

ACTION = (ROOT / "action.yml").read_text()
WORKFLOW = (ROOT / "docs" / "examples" / "foresight-workflow.yml").read_text()


def code(text):
    """Without comment lines."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def run_scripts(text):
    """Return the shell script of every "run:" entry."""
    lines, scripts = text.splitlines(), []
    for number, line in enumerate(lines):
        found = re.match(r"(\s*)(?:- )?run:\s*(.*)", line)
        if not found:
            continue
        if found[2] not in ("|", ">"):
            scripts.append(found[2])
            continue
        block = []
        for following in lines[number + 1 :]:
            if following.strip() and len(following) - len(following.lstrip()) <= len(found[1]):
                break
            block.append(following)
        scripts.append("\n".join(block))
    return scripts


def test_no_value_of_the_event_enters_a_script():
    scripts = run_scripts(ACTION)
    assert len(scripts) == 7
    assert not any("${{" in script for script in scripts + run_scripts(WORKFLOW))


def test_the_trigger_and_permissions():
    for text in (ACTION, WORKFLOW):
        assert "pull_request_target" not in code(text)
    assert re.search(r"(?m)^on:\n  pull_request:\n", WORKFLOW)
    assert re.findall(r"(?m)^on:\n((?:  .*\n)+)", WORKFLOW) == ["  pull_request:\n"]
    permissions = re.findall(r"(?m)^ *permissions:\n((?:  .*\n)+)", WORKFLOW)
    assert permissions == ["  contents: read\n  pull-requests: write\n"
                           "  actions: read  # To fetch the recorded costs.\n"]
    assert "cancel-in-progress: false" in WORKFLOW and "persist-credentials: false" in WORKFLOW
    assert '"$GITHUB_EVENT_NAME" != "pull_request"' in ACTION


def test_no_action_is_named_by_an_invented_or_movable_version():
    assert "uses:" not in ACTION
    for used in re.findall(r"uses:\s*(\S+)", code(WORKFLOW)):
        assert re.fullmatch(r"(actions/checkout|isaacchoi031014/foresight)@[0-9a-f]{40}", used)


def test_a_fork_gets_no_key_no_token_and_no_code_run():
    steps = re.split(r"(?m)^    - name: ", ACTION)[1:]
    same = "if: github.event.pull_request.head.repo.full_name == github.repository\n"
    for step in steps:
        if any(word in step for word in ("api-key", "github.token", "uv sync", "-m foresight")):
            assert same in step, step
    # The key is given to one step only. The token is always the workflow's own, and
    # the step that runs the pull request's code does not have it.
    assert ACTION.count("inputs.anthropic-api-key") == 1
    assert "github-token" not in ACTION
    with_token = [step.split("\n")[0] for step in steps if "${{ github.token }}" in step]
    assert with_token == ["Restore the record", "Write the comment"]
    names = [step.split("\n")[0] for step in steps]
    assert names.index("Restore the record") < names.index("Check and predict")


def test_the_example_workflow_gives_no_key_and_no_limit():
    assert "anthropic-api-key" not in code(WORKFLOW) and "max-dollars" not in code(WORKFLOW)


# The script of action.yml that decides what is paid, run with a stand-in for Foresight.

STAND_IN = """
import json, os, sys
with open(os.environ["CALLS"], "a") as calls:
    calls.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ)}) + "\\n")
if "seed" in sys.argv:
    print(42)
if "restore" in sys.argv:
    print("::error::from GitHub")
    sys.exit(int(os.environ.get("CODE", "0")))
if "report" in sys.argv:
    print("::error::from the pull request")
    target = next(a for a in sys.argv if a.startswith("--markdown=")).split("=", 1)[1]
    if not os.environ.get("NO_MARKDOWN"):
        open(target, "w").write("**Result.**")
    sys.exit(int(os.environ.get("CODE", "0")))
"""


def action_script(name):
    step = next(s for s in re.split(r"(?m)^    - name: ", ACTION) if s.startswith(name))
    return textwrap.dedent(run_scripts(step)[0])


def run_payment_script(project, *, key=KEY, limit="1.00", database=True, **extra):
    folder = project.folder
    python = folder / "action" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text(f"#!{sys.executable}{STAND_IN}")
    python.chmod(0o755)
    if database:
        (folder / "action" / "data").mkdir(exist_ok=True)
        (folder / "action" / "data" / "foresight.db").write_text("")
    old, new = project.commits
    (folder / "repository" / "app.toml").write_text("")
    env = {
        "PATH": os.environ["PATH"], "RUNNER_TEMP": str(folder), "CALLS": str(folder / "calls"),
        "GITHUB_OUTPUT": str(folder / "output"), "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_RUN_NUMBER": "3", "GITHUB_RUN_ATTEMPT": "2",
        "ACTION_PATH": str(folder / "action"), "CONFIG": "app.toml", "RECORD_PROBLEM": "", "RECORD_OLDER": "",
        "MODE": "quick", "MAX_DOLLARS": limit, "TOTAL_DOLLARS": "75", "EXPLAIN": "true", "ANTHROPIC_API_KEY": key,
        "BASE_SHA": old, "HEAD_SHA": new, "PR_NUMBER": "7",
    } | extra  # fmt: skip
    done = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c",
         action_script("Check and predict")],
        cwd=folder / "repository", env=env, capture_output=True, text=True,
    )  # fmt: skip
    said = (folder / "calls").read_text().splitlines() if (folder / "calls").exists() else []
    reports = [call for call in map(json.loads, said) if "report" in call["argv"]]
    output = folder / "output"
    outputs = dict(line.split("=", 1) for line in output.read_text().split()) if output.exists() else {}
    if not reports:
        return done, None, None, outputs
    [report] = reports
    assert report["argv"][:4] == ["-I", "-u", "-m", "foresight"]
    arguments = command_line._parser().parse_args(report["argv"][4:])
    return done, arguments, report["env"], outputs


@pytest.mark.parametrize(("changes", "because"), [
    ({"key": ""}, "no API key was given"),
    ({"limit": ""}, "max-dollars was not given"),
    ({"database": False}, "there is no database of recorded costs"),
])  # fmt: skip
def test_without_everything_nothing_is_paid(project, changes, because):
    done, arguments, env, outputs = run_payment_script(project, **changes)
    assert done.returncode == 0 and f"Nothing is paid, because {because}." in done.stdout
    assert not arguments.paid and not arguments.explain and arguments.experiment is None
    assert arguments.total_limit is None
    assert "ANTHROPIC_API_KEY" not in env
    assert outputs["code"] == "0"


def test_with_everything_the_run_is_paid(project):
    done, arguments, env, _ = run_payment_script(project)
    old, new = project.commits
    assert done.returncode == 0
    assert arguments.paid and arguments.explain and env["ANTHROPIC_API_KEY"] == KEY
    assert arguments.approved_dollars == "1.00" and arguments.experiment == "pr-7-run-3-2"
    assert arguments.total_limit == "75"
    assert (arguments.head, arguments.merge_base, arguments.seed) == (new, old, 42)
    assert arguments.recorded and arguments.original is None and arguments.record_problem is None
    assert KEY not in done.stdout + done.stderr


def test_a_given_total_is_passed_on(project):
    assert run_payment_script(project, TOTAL_DOLLARS="150")[1].total_limit == "150"
    for text in (ACTION, (ROOT / "record" / "action.yml").read_text()):
        assert re.search(r'\n  total-dollars:\n(    .*\n)+?    default: "75"\n', text)
        assert "TOTAL_DOLLARS: ${{ inputs.total-dollars }}" in text


def test_without_a_merge_base_nothing_runs_and_the_comment_says_why(project):
    done, arguments, _, outputs = run_payment_script(project, BASE_SHA="c" * 40)
    assert done.returncode == 0 and arguments is None and outputs["code"] == "1"
    text = Path(outputs["markdown"]).read_text()
    assert text.startswith("**Not checked: the merge base") and "`fetch-depth: 0`" in text


def test_a_record_that_could_not_be_restored_is_passed_on(project):
    problem = 'GitHub refused GET (403: "no"). $(exit 9)'
    done, arguments, _, _ = run_payment_script(project, database=False, RECORD_PROBLEM=problem)
    assert done.returncode == 0 and arguments.record_problem == problem and not arguments.paid


def test_an_older_record_is_passed_on(project):
    assert run_payment_script(project, RECORD_OLDER="true")[1].newer_record_expired


def test_both_installations_start_in_the_actions_folder():
    for text in (ACTION, (ROOT / "record" / "action.yml").read_text()):
        script = next(s for s in run_scripts(text) if "uv sync" in s)
        assert script.strip().startswith('cd "$ACTION_PATH')


def test_a_missing_configuration_fails(project):
    done, arguments, _, _ = run_payment_script(project, CONFIG="other.toml")
    assert done.returncode == 2 and arguments is None


@pytest.mark.parametrize(("restore_code", "problem", "fails"), [
    (0, False, False), (3, False, False), (5, False, False), (1, True, False), (4, True, False),
    (2, False, True),
])  # fmt: skip
def test_the_restore_step(project, restore_code, problem, fails):
    folder = project.folder
    python = folder / "action" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(f"#!{sys.executable}{STAND_IN}")
    python.chmod(0o755)
    env = {
        "PATH": os.environ["PATH"], "CALLS": str(folder / "calls"), "CODE": str(restore_code),
        "GITHUB_OUTPUT": str(folder / "output"), "ACTION_PATH": str(folder / "action"),
        "RECORD_WORKFLOW": "costs.yml", "DEFAULT_BRANCH": "main", "GITHUB_TOKEN": TOKEN,
    }  # fmt: skip
    done = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c",
         action_script("Restore the record")],
        env=env, capture_output=True, text=True,
    )  # fmt: skip
    assert (done.returncode != 0) == fails
    [call] = map(json.loads, (folder / "calls").read_text().splitlines())
    arguments = command_line._parser().parse_args(call["argv"][call["argv"].index("foresight") + 1:])
    assert (arguments.workflow, arguments.default_branch) == ("costs.yml", "main")
    # What GitHub said cannot command the runner.
    lines = done.stdout.splitlines()
    stop = next(line for line in lines if line.startswith("::stop-commands::"))
    resume = f"::{stop.removeprefix('::stop-commands::')}::"
    assert lines.index(stop) < lines.index("::error::from GitHub") < lines.index(resume)
    if not fails:
        said = dict(line.split("=", 1) for line in (folder / "output").read_text().splitlines())
        added = " A person must start a new recording." if restore_code == 4 else ""
        assert said == {"problem": f"::error::from GitHub{added}" if problem else "",
                        "older": "true" if restore_code == 5 else ""}  # fmt: skip


@pytest.mark.parametrize(("report_code", "code", "missing"), [
    (0, 0, False), (1, 0, False), (2, 2, False), (130, 130, False), (0, 1, True), (1, 1, True),
])  # fmt: skip
def test_the_exit_codes_of_the_script(project, report_code, code, missing):
    extra = {"CODE": str(report_code)} | ({"NO_MARKDOWN": "1"} if missing else {})
    done, _, _, outputs = run_payment_script(project, **extra)
    assert done.returncode == code
    assert ("markdown" in outputs) == (code == 0)
    # What the report prints cannot command the runner, and the script's own errors can.
    lines = done.stdout.splitlines()
    stop = next(line for line in lines if line.startswith("::stop-commands::"))
    resume = f"::{stop.removeprefix('::stop-commands::')}::"
    start, end = lines.index(stop), lines.index(resume)
    assert start < lines.index("::error::from the pull request") < end
    assert all(n > end for n, line in enumerate(lines) if line.startswith("::error::foresight"))
    assert any(line.startswith("::error::foresight") for line in lines) == (code != 0)


def test_the_comment_step_also_stops_commands():
    script = action_script("Write the comment")
    assert script.index("::stop-commands::") < script.index("-m foresight comment")
    assert script.index("|| code=$?") < script.index('echo "::$stop::"') < script.index("::warning::")


# What the head of a pull request is compared with


class Customer:
    """A repository that holds the application, its configuration and its jobs, as one would."""

    def __init__(self, folder):
        self.folder = folder / "customer"
        (self.folder / "jobs").mkdir(parents=True)
        git(self.folder, "init", "--quiet")
        self.write("app.py", f"SYSTEM = 'Review.'\n{APP}")
        self.write("jobs/a.txt", "hello " * 50)
        self.write("driver.py", "one")
        self.original = self.commit()
        self.write("app.toml", f"""
name = "tiny"
repository = "."
install = [{json.dumps(sys.executable)}, "-c", "pass"]
run = [{json.dumps(sys.executable)}, "{{source}}/app.py", "{{input}}", "{{output_dir}}/child"]
time_limit_seconds = 30
fingerprint_files = ["driver.py"]
[jobs]
folder = "jobs"
pattern = "*.txt"
[env]
MODEL = "claude-sonnet-5-5"
[versions.original]
commit = "{self.original}"
""")
        self.base = self.commit()

    def write(self, name, text):
        (self.folder / name).write_text(text)

    def commit(self):
        git(self.folder, "add", "--all")
        git(self.folder, "commit", "--quiet", "--allow-empty", "-m", "change")
        return git(self.folder, "rev-parse", "HEAD")

    def report(self, *arguments, merge_base=True):
        """Report on the current head. Return the exit code, the comment and the record."""
        out = self.folder.parent
        base = ["--merge-base", self.base if merge_base is True else merge_base] if merge_base else []
        code = command_line.main(
            ["report", "--config", str(self.folder / "app.toml"), "--original", "original",
             "--head", git(self.folder, "rev-parse", "HEAD"), *base, "--allow-missing-database",
             "--check-db", str(out / "check.db"), "--rehearsal-db", str(out / "rehearsal.db"),
             "--json", str(out / "out.json"), "--markdown", str(out / "out.md"), *arguments],
            apps_root=out / "apps",
        )  # fmt: skip
        return code, (out / "out.md").read_text(), json.loads((out / "out.json").read_text())


@pytest.fixture
def customer(tmp_path):
    return Customer(tmp_path)


NOT_PREDICTED = "The cost was not predicted, because there are no recorded runs."
NO_CHANGE_BUT = ("**No change found in what is sent to the model, but the pull request also changes "
                 "the configuration or the jobs, and those changes were not compared.**")  # fmt: skip


def test_a_normal_change(customer):
    customer.write("app.py", f"SYSTEM = 'Review and fix.'\n{APP}")
    customer.commit()
    code, text, record_ = customer.report()
    lines = text.splitlines()
    assert code == 1 and record_["result"] == "no result" and record_["cost"] is None
    assert lines[0] == ("**What is sent to the model changes in 1 of 1 tested jobs. "
                        f"{NOT_PREDICTED}**")  # fmt: skip
    assert record_["pull_request"] == {"merge_base": customer.base, "changed_files": [],
                                       "unchecked": False}  # fmt: skip
    # The configuration was committed after the original, so the two commits differ.
    assert lines[2].startswith(f"> **Warning:** The comparison starts at `{customer.original[:8]}`, "
                               f"not at the merge base `{customer.base[:8]}`")  # fmt: skip
    assert f"(`{customer.original[:8]}`) -> `head`" in text
    assert "changes `" not in text and "could not be checked" not in text


def test_no_warning_if_the_original_is_the_merge_base():
    from test_report import checked, report

    result = {"merge_base": "a" * 40, "changed_files": []}
    text = pr_report.markdown(checked(), report(), None, "quick", spent=0, pull_request=result)
    assert "**Warning:**" not in text and "(`aaaaaaaa`) -> `changed`" in text


@pytest.mark.parametrize("name", ["app.toml", "driver.py", "jobs/b.txt"])
def test_a_changed_configuration_never_looks_like_no_change(customer, name):
    path = customer.folder / name
    text = path.read_text() if path.exists() else ""
    customer.write(name, text.replace("claude-sonnet-5-5", "claude-opus-5-5") + "\n# more\n")
    customer.commit()
    code, text, record_ = customer.report()
    lines = text.splitlines()
    assert code == 0 and record_["result"] == "no change found"
    assert lines[0].startswith(NO_CHANGE_BUT)
    assert lines[2].startswith(f"> **Warning:** This pull request changes `{name}`. These changes "
                               "are not measured")  # fmt: skip


def test_many_changed_files_are_counted(customer):
    for number in range(15):
        customer.write(f"jobs/{number:02}.txt", "x")
    customer.commit()
    assert "`jobs/11.txt` and 3 more." in customer.report()[1]


@pytest.mark.parametrize("merge_base", [None, "c" * 40])
def test_without_a_merge_base_the_comment_says_so(customer, merge_base):
    code, text, record_ = customer.report(merge_base=merge_base)
    assert code == 0 and record_["pull_request"]["changed_files"] is None
    expected = "is not known" if merge_base is None else "It could not be checked whether"
    assert expected in text.splitlines()[2]


def test_an_untracked_configuration_cannot_be_compared(customer):
    git(customer.folder, "rm", "--quiet", "--cached", "app.toml")
    git(customer.folder, "commit", "--quiet", "-m", "untracked")
    text = customer.report()[1]
    assert "It could not be checked whether this pull request changes the configuration" in text


@pytest.mark.parametrize("arguments", [["--merge-base", "abc"], ["--merge-base", ""]])
def test_a_merge_base_must_be_a_full_commit(customer, arguments):
    with pytest.raises(FileNotFoundError):  # Refused before anything was written.
        customer.report(*arguments, merge_base=None)


def test_a_repository_as_checkout_leaves_it(tmp_path, project):
    """A detached head, no local branch, only remote references."""
    old, new = project.commits
    origin = project.folder / "repository"
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    git(checkout, "init", "--quiet")
    git(checkout, "remote", "add", "origin", str(origin))
    git(checkout, "fetch", "--quiet", "origin", "+refs/heads/*:refs/remotes/origin/*")
    git(checkout, "checkout", "--quiet", "--detach", new)
    assert not git(checkout, "for-each-ref", "refs/heads")
    config = dataclasses.replace(project.config(), repository=str(checkout))
    for name, commit in (("original", old), ("changed", new)):
        source = versions.prepare(config, name, tmp_path / "apps")
        assert git(source, "rev-parse", "HEAD") == commit


def test_a_shallow_checkout_names_fetch_depth(tmp_path, project):
    old, new = project.commits
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    git(checkout, "init", "--quiet")
    address = (project.folder / "repository").as_uri()
    git(checkout, "fetch", "--quiet", "--depth=1", address, "HEAD")
    git(checkout, "checkout", "--quiet", "--detach", new)
    config = dataclasses.replace(project.config(), repository=str(checkout))
    with pytest.raises(versions.VersionError, match="fetch-depth: 0"):
        versions.prepare(config, "original", tmp_path / "apps")


def test_a_change_that_the_pull_request_takes_back_is_warned_about(customer):
    customer.write("app.py", f"SYSTEM = 'Review. Then explain at length.'\n{APP}")
    customer.base = customer.commit()  # Merged after the original.
    customer.write("app.py", f"SYSTEM = 'Review.'\n{APP}")
    customer.commit()
    code, text, record_ = customer.report()
    assert code == 0 and record_["result"] == "no change found"
    assert "and can miss changes that are." in text.splitlines()[2]


def test_the_settings_that_replace_the_applications_own_are_named(customer):
    text = customer.report()[1]
    visible = text.split("<details>")[0]
    assert ("These settings are fixed by the configuration and replace the application's own: "
            "`MODEL`. A change to their defaults is not seen.") in visible  # fmt: skip
    assert "claude-sonnet" not in visible
    many = [f"NAME_{n:02}" for n in range(15)]
    from test_report import checked

    text = pr_report.markdown(checked(), None, None, "quick", spent=0, settings=many)
    assert "`NAME_11` and 3 more." in text and "NAME_12" not in text


def configure(customer, old, new):
    """Change the configuration and take that as the merge base."""
    path = customer.folder / "app.toml"
    assert old in path.read_text()
    path.write_text(path.read_text().replace(old, new))
    customer.base = customer.commit()


def test_only_files_that_match_the_job_pattern_count(customer):
    customer.write("jobs/notes.md", "about something else")
    customer.commit()
    assert customer.report()[2]["pull_request"]["changed_files"] == []


def test_a_job_and_a_listed_file_behind_links_are_watched(customer):
    customer.write("shared.txt", "hello")
    (customer.folder / "jobs" / "linked.txt").symlink_to("../shared.txt")
    (customer.folder / "driver-link.py").symlink_to("driver.py")
    configure(customer, '["driver.py"]', '["driver-link.py"]')
    customer.write("shared.txt", "hello again")
    customer.write("driver.py", "two")
    customer.commit()
    assert customer.report()[2]["pull_request"]["changed_files"] == ["driver.py", "shared.txt"]


def test_a_jobs_folder_that_is_a_link_is_watched(customer):
    (customer.folder / "linked").symlink_to("jobs")
    configure(customer, 'folder = "jobs"', 'folder = "linked"')
    (customer.folder / "linked").unlink()
    (customer.folder / "other").mkdir()
    customer.write("other/a.txt", "easy")
    (customer.folder / "linked").symlink_to("other")
    customer.commit()
    assert "linked" in customer.report()[2]["pull_request"]["changed_files"]


def test_a_file_named_through_config_dir_is_watched(customer):
    customer.write("tool.py", "")
    configure(customer, '"-c", "pass"', '"-c", "pass", "{config_dir}/tool.py"')
    customer.write("tool.py", "# changed")
    customer.commit()
    assert customer.report()[2]["pull_request"]["changed_files"] == ["tool.py"]


@pytest.mark.parametrize("where", ["outside", "untracked", "listed outside"])
def test_what_no_commit_shows_is_said_to_be_unchecked(customer, where):
    outside = customer.folder.parent / "elsewhere"
    outside.mkdir()
    (outside / "a.txt").write_text("hello")
    if where == "outside":
        configure(customer, 'folder = "jobs"', 'folder = "../elsewhere"')
    elif where == "listed outside":
        configure(customer, '["driver.py"]', '["../elsewhere/a.txt"]')
    else:
        customer.write("jobs/generated.txt", "made by a workflow step")
    code, text, record_ = customer.report()
    assert code == 0 and record_["pull_request"]["unchecked"]
    assert text.startswith("**No change found in what is sent to the model, but it could not be "
                           "checked whether")  # fmt: skip
    assert "some jobs or other files that the configuration names" in text


@pytest.mark.parametrize("merge_base", [None, "c" * 40])
def test_no_change_is_qualified_if_the_changed_files_are_unknown(customer, merge_base):
    text = customer.report(merge_base=merge_base)[1]
    assert text.splitlines()[0].startswith(
        "**No change found in what is sent to the model, but it could not be checked whether"
    )
