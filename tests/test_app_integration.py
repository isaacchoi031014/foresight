"""Tests of the connection to an external application. All replies are simulated."""

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anthropic
import httpx2
import pytest

from foresight import __main__ as command_line
from foresight import app_config, ledger as ledger_module, runner as runner_module, versions
from foresight.app_config import ConfigError
from foresight.app_predict import predict, report_text
from foresight.gateway import BLOCKED, Gateway
from foresight.prices import PRICES, cost_of
from foresight.recorder import Recorder
from foresight.runner import Runner, database_lock, saved_run, saved_traces
from foresight.simulated import SimulatedClaude
from foresight.trace import cost_of_trace

MODEL = "claude-sonnet-5-5"

# A small application. Its job file says what to do; "system" can differ by version.
APP = """
import json, os, subprocess, sys, time, urllib.request, urllib.error
job = open(sys.argv[1]).read()
words = job.split()
if "env" in words:
    print(json.dumps(dict(os.environ)))
if "child" in words:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    open(sys.argv[2], "w").write(str(child.pid))
    time.sleep(60)
if "silent" in words:
    sys.exit(0)
body = {"model": os.environ.get("MODEL", "claude-sonnet-5-5"), "max_tokens": 500,
        "system": SYSTEM, "messages": [{"role": "user", "content": job}]}
if "cached" in words:
    body["system"] = [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}]
for attempt in range(2 if "retry" in words else 1):
    request = urllib.request.Request(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages",
                                     json.dumps(body).encode())
    try:
        urllib.request.urlopen(request).read()
        break
    except urllib.error.HTTPError as error:
        print(error.code, error.read().decode())
else:
    sys.exit(0 if "swallow" in words else 1)
"""


def git(folder, *arguments):
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.com"]
    return subprocess.run(
        ["git", "-C", str(folder), *identity, *arguments],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture(autouse=True)
def nothing_outside_the_test_folder(tmp_path, monkeypatch):
    """Keep rehearsals away from the project's data folder, and do not wait to retry."""
    main = tmp_path / "main" / "foresight.db"
    main.parent.mkdir()
    monkeypatch.setattr(ledger_module, "DEFAULT_PATH", main)
    monkeypatch.setattr(runner_module, "RETRY_WAIT", 0)


class Project:
    """An application repository with two commits, its jobs and its configuration."""

    def __init__(self, folder: Path):
        self.folder = folder
        repository = folder / "repository"
        repository.mkdir()
        git(repository, "init", "--quiet")
        self.commits = []
        for system in ("Review the change.", "Review the change and offer a fix. " * 20):
            (repository / "app.py").write_text(f"SYSTEM = {system!r}\n{APP}")
            git(repository, "add", "app.py")
            git(repository, "commit", "--quiet", "-m", "version")
            self.commits.append(git(repository, "rev-parse", "HEAD"))
        (folder / "jobs").mkdir()
        self.database = folder / "runs.db"
        self.apps = folder / "apps"
        self.add_job("a.txt", "hello " * 50)

    def add_job(self, name, text):
        (self.folder / "jobs" / name).write_text(text)

    def config(self, time_limit=30, extra=""):
        old, new = self.commits
        run = json.dumps([sys.executable, "{source}/app.py", "{input}", "{output_dir}/child"])
        path = self.folder / "app.toml"
        path.write_text(f"""
name = "tiny"
repository = "repository"
install = [{json.dumps(sys.executable)}, "-c", "pass"]
run = {run}
time_limit_seconds = {time_limit}
[jobs]
folder = "jobs"
pattern = "*.txt"
[env]
MODEL = "claude-sonnet-5-5"
[versions.original]
commit = "{old}"
[versions.same]
commit = "{old}"
[versions.changed]
commit = "{new}"
[versions.opus]
commit = "{old}"
env = {{ MODEL = "claude-opus-5-5" }}
{extra}""")
        return app_config.load(path)


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


def recorder_for(ledger, client, dollars="10", paid=True):
    return Recorder(
        ledger, experiment="test", allow_paid_calls=paid,
        approved_dollars=dollars, client=client,
    )


def run_jobs(project, client, version="original", jobs=None, *, config=None, paid=True,
             dollars="10", **options):
    config = config or project.config()
    ledger = ledger_module.Ledger(project.database)
    try:
        with Gateway(recorder_for(ledger, client, dollars, paid)) as gateway:
            runner = Runner(config, gateway, project.database, apps_root=project.apps)
            return runner.run_jobs(version, jobs or list(config.job_files()), **options)
    finally:
        ledger.close()


def statuses(database):
    with sqlite3.connect(database) as db:
        return [row[0] for row in db.execute("SELECT status FROM requests ORDER BY id")]


def post(url, body=None, headers=None, path="/v1/messages"):
    if body is None:
        body = request_body()
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    request = urllib.request.Request(url + path, data, headers or {})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def request_body(**changes):
    return {"model": MODEL, "max_tokens": 500,
            "messages": [{"role": "user", "content": "Hi"}]} | changes


@pytest.fixture
def served(ledger):
    """A gateway and a simulated provider, without any application."""
    client = SimulatedClaude()
    with Gateway(recorder_for(ledger, client)) as gateway:
        yield gateway, client, ledger


def http_error(error_type, status):
    response = httpx2.Response(
        status, request=httpx2.Request("POST", "https://example.com"),
        json={"type": "error", "error": {"type": "simulated", "message": "Simulated"}},
    )
    response.read()
    return error_type("Simulated", response=response, body=response.json())


# The gateway


def test_answer_is_recorded_and_saved_for_a_repeated_run(served):
    gateway, client, ledger = served
    first = gateway.register("app", "v1", "job", 1)
    status, answer = post(first)
    assert status == 200 and answer["type"] == "message"
    report = gateway.close(first)
    assert (report.requests, len(report.keys), report.problem) == (1, 1, None)

    again = gateway.register("app", "v1", "job", 1)
    assert post(again) == (200, answer)
    assert gateway.close(again).keys == report.keys
    assert len(client.requests) == 1


@pytest.mark.parametrize("other", [("app", "v2", "job", 1), ("app", "v1", "other", 1),
                                   ("app", "v1", "job", 2), ("app2", "v1", "job", 1)])
def test_another_version_job_run_or_app_never_reuses_answers(served, other):
    gateway, client, _ = served
    post(gateway.register("app", "v1", "job", 1))
    post(gateway.register(*other))
    assert len(client.requests) == 2


def test_identical_requests_at_once_are_two_occurrences(ledger):
    barrier = threading.Barrier(2, timeout=10)

    class Slow(SimulatedClaude):
        def create(self, **request):
            barrier.wait()  # Both are in progress at the same time.
            return super().create(**request)

    client = Slow()
    with Gateway(recorder_for(ledger, client)) as gateway:
        url = gateway.register("app", "v1", "job", 1)
        with ThreadPoolExecutor(2) as pool:
            assert [status for status, _ in pool.map(post, [url, url])] == [200, 200]
        assert len(set(gateway.close(url).keys)) == 2
    assert len(client.requests) == 2
    assert statuses(ledger.path) == ["completed", "completed"]


def test_guard_blocks_before_sending(ledger):
    client = SimulatedClaude()
    with Gateway(recorder_for(ledger, client, dollars="0.0001")) as gateway:
        url = gateway.register("app", "v1", "job", 1)
        status, answer = post(url)
        assert status == 400 and BLOCKED in answer["error"]["message"]
        assert gateway.close(url).problem.startswith(BLOCKED)
        assert gateway.halted.startswith(BLOCKED)
    assert client.requests == [] and ledger.amount_used() == 0


@pytest.mark.parametrize(
    ("error", "code", "status"),
    [
        (http_error(anthropic.RateLimitError, 429), 429, "rejected"),
        (http_error(anthropic.BadRequestError, 400), 400, "rejected"),
        (http_error(anthropic.InternalServerError, 500), 500, "uncertain"),
        (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x.test")),
         502, "uncertain"),
    ],
)
def test_provider_errors_are_passed_on_and_recorded(served, error, code, status):
    gateway, client, ledger = served
    client.errors = [error]
    url = gateway.register("app", "v1", "job", 1)
    got, answer = post(url)
    assert got == code and answer["type"] == "error"
    if code != 502:
        assert answer["error"]["message"] == "Simulated"
    assert gateway.close(url).problem
    assert statuses(ledger.path) == [status]
    assert (ledger.amount_used() > 0) == (status == "uncertain")


def test_each_retry_reserves_and_a_success_clears_the_problem(served):
    gateway, client, ledger = served
    client.errors = [http_error(anthropic.InternalServerError, 500)]
    url = gateway.register("app", "v1", "job", 1)
    assert [post(url)[0], post(url)[0]] == [500, 200]
    report = gateway.close(url)
    assert report.problem is None and len(report.keys) == 1
    assert statuses(ledger.path) == ["uncertain", "completed"]
    again = gateway.register("app", "v1", "job", 1)
    assert post(again)[0] == 200
    assert len(client.requests) == 2  # The retry's answer was found again.


@pytest.mark.parametrize(
    ("body", "headers", "path"),
    [
        (request_body(stream=True), {}, "/v1/messages"),
        (request_body(system=[{"type": "text", "text": "x",
                               "cache_control": {"type": "persistent"}}]), {}, "/v1/messages"),
        (request_body(temperature=0.5), {}, "/v1/messages"),
        (request_body(model="claude-unknown"), {}, "/v1/messages"),
        (request_body(tools=["nonsense"]), {}, "/v1/messages"),
        (request_body(), {"anthropic-beta": "something"}, "/v1/messages"),
        (request_body(), {}, "/v1/messages?beta=true"),
        (b"not json", {}, "/v1/messages"),
    ],
)
def test_requests_that_cannot_be_priced_are_refused(served, body, headers, path):
    gateway, client, ledger = served
    url = gateway.register("app", "v1", "job", 1)
    status, answer = post(url, body, headers, path)
    assert status == 400 and answer["error"]["type"] == "invalid_request_error"
    assert "Foresight refused" in gateway.close(url).problem
    assert client.requests == [] and ledger.amount_used() == 0


def test_stream_false_is_not_streaming(served):
    gateway, _, _ = served
    assert post(gateway.register("app", "v1", "job", 1), request_body(stream=False))[0] == 200


def test_unknown_or_closed_addresses_get_404(served):
    gateway, client, _ = served
    url = gateway.register("app", "v1", "job", 1)
    assert post(url.rsplit("/", 1)[0] + "/guess")[0] == 404
    assert post(url, path="/v1/messages/count_tokens")[0] == 404
    gateway.close(url)
    assert post(url)[0] == 404
    assert client.requests == []


def test_uncertain_reply_cost_stops_all_further_payment(ledger):
    class Cached(SimulatedClaude):
        def create(self, **request):
            reply = super().create(**request)
            reply.usage.cache_read_input_tokens = 5
            return reply

    client = Cached()
    with Gateway(recorder_for(ledger, client)) as gateway:
        url = gateway.register("app", "v1", "job", 1)
        assert post(url)[0] == 400
        assert post(url, request_body(system="Second"))[0] == 400
        assert gateway.halted
    assert len(client.requests) == 1


def test_the_same_request_written_differently_is_a_second_occurrence(served):
    gateway, client, ledger = served
    url = gateway.register("app", "v1", "job", 1)
    other = json.dumps(request_body() | {"stream": False}, indent=2).encode()
    assert [post(url)[0], post(url, other)[0]] == [200, 200]
    assert len(set(gateway.close(url).keys)) == 2
    assert statuses(ledger.path) == ["completed", "completed"]


# The runner


def test_run_is_saved_and_not_repeated(project):
    client = SimulatedClaude()
    batch = run_jobs(project, client)
    run = batch.runs["a.txt"]
    assert (run.problem, run.exit_code, run.finished, run.requests) == (None, 0, True, 1)
    assert run.commit_hash == project.commits[0] and run.ended_at
    again = run_jobs(project, client)
    assert again.reused == ("a.txt",) and len(client.requests) == 1


def test_interrupted_or_unfinished_run_pays_nothing_twice(project):
    client = SimulatedClaude()
    run_jobs(project, client)
    with sqlite3.connect(project.database) as db:  # As if the program had died.
        db.execute("UPDATE app_runs SET finished = 0, ended_at = NULL")
    batch = run_jobs(project, client)
    assert batch.reused == () and batch.runs["a.txt"].problem is None
    assert len(client.requests) == 1


def test_changed_version_never_reuses_the_original_answers(project):
    project.add_job("m.txt", "model only")
    client = SimulatedClaude()
    run_jobs(project, client)
    run_jobs(project, client, "same")  # The same commit under another name.
    assert len(client.requests) == 4


def test_without_payment_only_saved_answers_are_used(project):
    client = SimulatedClaude()
    batch = run_jobs(project, client, paid=False)
    run = batch.runs["a.txt"]
    assert "paid calls are off" in run.problem and not run.finished
    assert client.requests == []


def test_no_request_is_a_problem_and_swallowed_errors_are_seen(project):
    project.add_job("s.txt", "silent")
    project.add_job("w.txt", "retry swallow")
    client = SimulatedClaude()
    client.errors = [http_error(anthropic.BadRequestError, 400)] * 2
    silent = run_jobs(project, client, jobs=["s.txt"]).runs["s.txt"]
    assert silent.problem == "no model request reached the gateway"
    swallowed = run_jobs(project, client, jobs=["w.txt"]).runs["w.txt"]
    assert swallowed.exit_code == 0 and "HTTP 400" in swallowed.problem
    assert not swallowed.counted and swallowed.finished
    assert statuses(project.database) == ["rejected", "rejected"]


def test_spending_block_stops_new_jobs(project):
    for number in range(5):
        project.add_job(f"j{number}.txt", "hello")
    client = SimulatedClaude()
    batch = run_jobs(project, client, dollars="0.0001", workers=1)
    assert batch.stopped.startswith(BLOCKED)
    assert len(batch.runs) == 1 and len(batch.not_started) == 5
    assert not next(iter(batch.runs.values())).finished
    assert client.requests == []


def test_application_never_sees_the_users_variables(project, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-real-secret")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "real-token")
    monkeypatch.setenv("MY_SECRET", "hidden")
    project.add_job("e.txt", "env")
    run = run_jobs(project, SimulatedClaude(), jobs=["e.txt"]).runs["e.txt"]
    env = json.loads(run.output_tail.splitlines()[0])
    assert env["ANTHROPIC_API_KEY"] == "placeholder"
    assert env["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:")
    assert "MY_SECRET" not in env and "ANTHROPIC_AUTH_TOKEN" not in env
    assert env["HOME"] != os.environ["HOME"] and "secret" not in run.output_tail
    assert env["PYTHON_DOTENV_DISABLED"] == "1"


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_time_limit_kills_child_processes(project):
    note = project.folder / "child.pid"
    project.add_job("c.txt", "child")
    project.config(time_limit=2)
    path = project.folder / "app.toml"
    # The application writes the child's process number here.
    path.write_text(path.read_text().replace("{output_dir}/child", str(note)))
    config = app_config.load(path)
    run = run_jobs(project, SimulatedClaude(), jobs=["c.txt"], config=config).runs["c.txt"]
    assert run.timed_out and "time limit" in run.problem
    pid = int(note.read_text())
    for _ in range(50):
        if not alive(pid):
            break
        time.sleep(0.1)
    assert not alive(pid)


def test_interrupt_stops_running_jobs_and_keeps_them_unfinished(project):
    for number in range(3):
        project.add_job(f"c{number}.txt", "child")
    config = project.config()
    ledger = ledger_module.Ledger(project.database)
    with Gateway(recorder_for(ledger, SimulatedClaude())) as gateway:
        runner = Runner(config, gateway, project.database, apps_root=project.apps)
        versions.prepare(config, "original", project.apps)
        timer = threading.Timer(1.0, runner.interrupt)
        timer.start()
        batch = runner.run_jobs("original", ["c0.txt", "c1.txt", "c2.txt"], workers=2)
        timer.join()
    ledger.close()
    assert batch.stopped == "interrupted" and batch.not_started == ("c2.txt",)
    assert all(run.problem == "interrupted" and not run.finished for run in batch.runs.values())


def test_costs_in_traces_equal_the_ledger(project):
    project.add_job("b.txt", "another job " * 30)
    batch = run_jobs(project, SimulatedClaude())
    traces = saved_traces(project.database, list(batch.runs.values()))
    ledger = ledger_module.Ledger(project.database)
    assert sum(cost_of_trace(trace, PRICES) for trace in traces) == ledger.amount_used()
    assert all(trace.ended_early is None and len(trace.calls) == 1 for trace in traces)
    ledger.close()


def test_uncertain_requests_are_flagged(project):
    client = SimulatedClaude()
    client.errors = [http_error(anthropic.InternalServerError, 500)]
    project.add_job("a.txt", "retry")
    run = run_jobs(project, client).runs["a.txt"]
    saved = saved_run(project.database, run)
    assert saved.uncertain == 1 and saved.succeeded
    assert saved.spent > cost_of_trace(saved.trace, PRICES)


def test_modified_or_wrong_version_folder_is_refused(project):
    config = project.config()
    source = versions.prepare(config, "original", project.apps)
    assert versions.prepare(config, "original", project.apps) == source
    (source / "app.py").write_text("changed")
    with pytest.raises(versions.VersionError, match="modified"):
        versions.prepare(config, "original", project.apps)
    git(source, "commit", "--quiet", "-am", "other")
    with pytest.raises(versions.VersionError, match="holds commit"):
        versions.prepare(config, "original", project.apps)


def test_failed_install_leaves_no_marker(project):
    project.config()
    path = project.folder / "app.toml"
    path.write_text(path.read_text().replace('"-c", "pass"', '"-c", "raise SystemExit(1)"'))
    with pytest.raises(versions.VersionError, match="install command failed"):
        versions.prepare(app_config.load(path), "original", project.apps)
    assert not list(project.apps.glob("*/*.installed"))


# The prediction


def run_prediction(project, client, changed, **options):
    config = project.config()
    run_jobs(project, client, config=config)
    ledger = ledger_module.Ledger(project.database)
    with Gateway(recorder_for(ledger, client, **options)) as gateway:
        runner = Runner(config, gateway, project.database, apps_root=project.apps)
        report = predict(config, runner, original="original", changed=changed)
    ledger.close()
    return report


def several_jobs(project, count=6):
    for number in range(count - 1):
        project.add_job(f"job{number}.txt", "line of code\n" * (20 * (number + 1)))


def test_prediction_from_end_to_end(project):
    several_jobs(project)
    report = run_prediction(project, SimulatedClaude(), "changed")
    assert report["jobs_in_list"] == 6 and len(report["jobs_run"]) == 6
    assert report["target_reached"] and report["stop_reason"] == "all jobs run"
    assert report["predicted_total"] > report["original_total"]
    ledger = ledger_module.Ledger(project.database)
    assert report["predicted_total"] == report["analysis_cost"]
    assert report["analysis_cost"] + report["original_runs_cost"] == ledger.amount_used()
    ledger.close()
    text = report_text(report)
    assert "Predicted total" in text and "90% range" in text


def test_unchanged_version_predicts_about_no_change(project):
    several_jobs(project)
    report = run_prediction(project, SimulatedClaude(), "same")
    assert abs(report["change_percent"]) < 1


def test_model_change_uses_the_new_price(project):
    several_jobs(project)
    report = run_prediction(project, SimulatedClaude(), "opus")
    assert report["model_changes"] == {MODEL: "claude-opus-5-5"}
    assert report["change_percent"] > 50


def test_failed_jobs_keep_their_cost_and_are_reported(project):
    several_jobs(project, 3)
    client = SimulatedClaude()
    run_jobs(project, client)
    client.errors = [http_error(anthropic.BadRequestError, 400)]
    report = run_prediction(project, client, "changed")
    assert report["predicted_total"] is None and report["stop_reason"] == "incomplete step"
    assert len(report["failures"]) == 1 and report["failures"][0]["cost"] == 0
    assert "Failed jobs" in report_text(report)


def test_prediction_needs_original_runs(project):
    config = project.config()
    with Gateway(recorder_for(ledger_module.Ledger(project.database), SimulatedClaude())) as g:
        runner = Runner(config, g, project.database, apps_root=project.apps)
        with pytest.raises(ValueError, match="original version first"):
            predict(config, runner, original="original", changed="changed")


def test_an_edited_job_is_left_out_of_the_prediction(project):
    several_jobs(project, 3)
    client = SimulatedClaude()
    run_jobs(project, client)
    project.add_job("a.txt", "a different input")
    config = project.config()
    ledger = ledger_module.Ledger(project.database)
    with Gateway(recorder_for(ledger, client)) as gateway:
        runner = Runner(config, gateway, project.database, apps_root=project.apps)
        report = predict(config, runner, original="original", changed="changed")
    ledger.close()
    assert report["jobs_in_list"] == 2
    assert report["not_covered"][0]["reason"] == "the input changed since the original run"


def test_an_edited_job_does_not_inherit_the_old_cost(project):
    client = SimulatedClaude()
    run_jobs(project, client)
    project.add_job("a.txt", "a different input")
    run = run_jobs(project, client).runs["a.txt"]
    saved = saved_run(project.database, run)
    assert saved.spent == saved.used_cost == cost_of_trace(saved.trace, PRICES)


def test_a_later_price_rise_does_not_break_a_prediction(project, monkeypatch):
    several_jobs(project, 3)
    client = SimulatedClaude()
    run_jobs(project, client)
    run_jobs(project, client, "changed")
    monkeypatch.setitem(PRICES, MODEL, (4_000, 20_000))
    report = run_prediction(project, client, "changed")
    assert report["predicted_total"] > 0


def test_only_one_command_at_a_time_uses_a_database(project, capsys, monkeypatch):
    monkeypatch.setattr(ledger_module, "DEFAULT_PATH", project.folder / "main.db")
    with database_lock(project.database):
        code = command(project, "run", "--version", "original", "--simulated",
                       "--db", str(project.database))
    assert code == 2 and "Another Foresight command" in capsys.readouterr().out


@pytest.mark.parametrize("amount", ["abc", "inf", "nan", "-1"])
def test_approved_amount_must_be_a_number(project, capsys, monkeypatch, amount):
    monkeypatch.setattr(ledger_module, "DEFAULT_PATH", project.folder / "main.db")
    code = command(project, "run", "--version", "original", "--paid",
                   "--approved-dollars", amount, "--experiment", "x")
    assert code == 2 and "number of dollars" in capsys.readouterr().out


# Configuration and commands


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('name = "tiny"', 'name = "../x"', "name may only"),
        ('name = "tiny"', 'name = "tiny"\ntypo = 1', "Unknown entries"),
        ('pattern = "*.txt"', 'pattern = "../*"', "file names only"),
        ("time_limit_seconds = 30", "time_limit_seconds = 0", "above zero"),
        ('"{input}"', '"{inptu}"', "Unknown placeholders"),
        ('MODEL = "claude-opus-5-5"', 'ANTHROPIC_API_KEY = "x"', "cannot set"),
        ('commit = "', 'commit = "main', "full 40-character"),
        ("[jobs]", "[jobs", "Cannot read"),
    ],
)
def test_config_errors_are_clear(project, old, new, message):
    project.config()
    path = project.folder / "app.toml"
    path.write_text(path.read_text().replace(old, new, 1))
    with pytest.raises(ConfigError, match=message):
        app_config.load(path)


def test_the_shipped_configuration_loads():
    config = app_config.load(Path(__file__).parents[1] / "apps" / "pr-agent.toml")
    assert set(config.versions) == {"original", "prompt-change", "release", "model-change", "failure-modes"}
    assert config.versions["original"].env["CONFIG__MODEL"].endswith(MODEL)


def command(project, *arguments):
    project.config()
    return command_line.main(
        [arguments[0], "--config", str(project.folder / "app.toml"), *arguments[1:]],
        apps_root=project.apps,
    )


def test_simulated_commands(project, capsys, monkeypatch):
    monkeypatch.setattr(ledger_module, "DEFAULT_PATH", project.folder / "main.db")
    db = ["--simulated", "--db", str(project.database)]
    assert command(project, "run", "--version", "original", *db) == 0
    assert command(project, "predict", "--original", "original", "--changed", "changed", *db) == 0
    out = capsys.readouterr().out
    assert out.count("SIMULATED: these costs are not real") == 4
    assert "Predicted total" in out
    assert not (project.folder / "main.db").exists()


@pytest.mark.parametrize("spelling", ["main.db", "MAIN.DB", "link.db"])
def test_simulated_mode_cannot_use_the_main_database(project, capsys, monkeypatch, spelling):
    main_db = project.folder / "main.db"
    ledger_module.Ledger(main_db).close()
    os.link(main_db, project.folder / "link.db")
    monkeypatch.setattr(ledger_module, "DEFAULT_PATH", main_db)
    before = main_db.read_bytes()
    code = command(project, "run", "--version", "original", "--simulated",
                   "--db", str(project.folder / spelling))
    assert code == 2 and "cannot use the main database" in capsys.readouterr().out
    assert main_db.read_bytes() == before


@pytest.mark.parametrize(
    "options",
    [["--paid"], ["--paid", "--approved-dollars", "1"], ["--simulated", "--paid"],
     ["--db", "x.db"]],
)
def test_paid_requests_need_every_approval(project, monkeypatch, options):
    monkeypatch.setattr(ledger_module, "DEFAULT_PATH", project.folder / "main.db")
    assert command(project, "run", "--version", "original", *options) == 2


def test_no_arguments_shows_spending(project, capsys, monkeypatch):
    monkeypatch.setattr(ledger_module, "DEFAULT_PATH", project.folder / "none.db")
    assert command_line.main([]) == 0
    assert "Hard limit:" in capsys.readouterr().out
