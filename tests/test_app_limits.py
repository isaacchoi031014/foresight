"""Caching, thinking, request limits, pauses and confinement. Nothing is paid."""

import json
import os
import shutil
import sqlite3
import sys
import threading
import time

import anthropic
import pytest

from foresight import app_config, confine, ledger as ledger_module
from foresight.baseline import simple_estimate
from foresight.gateway import MAX_HELD, Gateway, RunReport
from foresight.prices import PRICES, cost_of
from foresight.recorder import prepare_request
from foresight.runner import (
    Run,
    Runner,
    _as_if_alone,
    _outcome,
    find_run,
    reopen_invalid,
    saved_run,
)
from foresight.simulated import SimulatedClaude
from foresight.trace import Call, Trace, cost_of_trace
from test_app_integration import (  # noqa: F401  (fixtures)
    Project,
    http_error,
    nothing_outside_the_test_folder,
    post,
    project,
    recorder_for,
    served,
    request_body,
    run_jobs,
)
from validation import __main__ as validation

SONNET = "claude-sonnet-5-5"
EPHEMERAL = {"type": "ephemeral"}


@pytest.fixture
def ledger(tmp_path):
    ledger = ledger_module.Ledger(tmp_path / "limits.db")
    yield ledger
    ledger.close()


def cached_body(ttl=None, **changes):
    mark = EPHEMERAL | ({"ttl": ttl} if ttl else {})
    system = [{"type": "text", "text": "Long instructions.", "cache_control": mark}]
    return request_body(system=system, **changes)


def use(read=0, five=0, hour=0, total=None):
    usage = {
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": five + hour if total is None else total,
        "cache_creation": {"ephemeral_5m_input_tokens": five, "ephemeral_1h_input_tokens": hour},
    }
    return lambda request: usage


def rows(ledger):
    return ledger._db.execute("SELECT * FROM requests ORDER BY id").fetchall()


def answered(ledger, client, body, dollars="10", **options):
    with Gateway(recorder_for(ledger, client, dollars)) as gateway:
        return post(gateway.register("app", "v", "job", 1, **options), body)


def test_cache_prices_are_whole_nanodollars():
    for model, expected in ((SONNET, (100, 2_500, 4_000)), ("claude-opus-5-5", (200, 5_000, 8_000))):
        found = (cost_of(model, 0, 0, 1), cost_of(model, 0, 0, 0, 1), cost_of(model, 0, 0, 0, 0, 1))
        assert found == expected
    call = Call(SONNET, 10, 1, 1, cache_read_tokens=1_000, cache_write_5m_tokens=100,
                cache_write_1h_tokens=10)  # fmt: skip
    trace = Trace("a", "v", "j", 1, (call,))
    assert cost_of_trace(trace, PRICES) == 20_000 + 10_000 + 100_000 + 250_000 + 40_000
    # A model change prices each kind at the new model's price.
    changed = simple_estimate(trace, {SONNET: "claude-opus-5-5"}, PRICES)
    assert changed == 2 * cost_of_trace(trace, PRICES)


@pytest.mark.parametrize(("ttl", "write"), [(None, 2_500), ("5m", 2_500), ("1h", 4_000)])
def test_cached_requests_are_reserved_at_the_write_price_and_paid_by_kind(ledger, ttl, write):
    client = SimulatedClaude()
    client.usage = use(read=1_000, **{"hour" if ttl == "1h" else "five": 200})
    assert answered(ledger, client, cached_body(ttl))[0] == 200
    (row,) = rows(ledger)
    counted = client.count_tokens(**client.requests[0]).input_tokens
    assert row["reserved_nanodollars"] == (counted + counted // 10 + 200) * write + 500 * 10_000
    assert row["cache_read_tokens"] == 1_000
    assert row["cache_write_1h_tokens" if ttl == "1h" else "cache_write_5m_tokens"] == 200
    expected = row["usage_input_tokens"] * 2_000 + row["usage_output_tokens"] * 10_000
    assert row["cost_nanodollars"] == expected + 1_000 * 100 + 200 * write


@pytest.mark.parametrize("usage", [
    use(five=200, total=300),
    lambda request: {"cache_creation_input_tokens": 200},
])  # fmt: skip
def test_a_cache_write_of_unknown_length_is_uncertain(ledger, usage):
    client = SimulatedClaude()
    client.usage = usage
    assert answered(ledger, client, cached_body())[0] == 400
    assert rows(ledger)[0]["status"] == "uncertain"


def test_cache_use_that_was_not_asked_for_is_uncertain(ledger):
    client = SimulatedClaude()
    client.usage = use(read=5)
    assert answered(ledger, client, request_body())[0] == 400
    assert rows(ledger)[0]["status"] == "uncertain"


@pytest.mark.parametrize("mark", [{"type": "persistent"}, {"type": "ephemeral", "ttl": "2h"},
                                  {"type": "ephemeral", "extra": 1}, "ephemeral"])  # fmt: skip
def test_other_cache_settings_are_refused(mark):
    with pytest.raises(ValueError, match="cache_control"):
        prepare_request(request_body(system=[{"type": "text", "text": "x", "cache_control": mark}]))


def test_a_tools_own_data_is_not_a_cache_setting():
    use_block = {"type": "tool_use", "id": "t", "name": "n", "input": {"cache_control": "x"}}
    prepare_request(request_body(messages=[{"role": "assistant", "content": [use_block]}]))


def test_an_old_ledger_gets_the_columns_and_keeps_every_row(tmp_path):
    main = validation.PROJECT / "data" / "foresight.db"
    if not main.is_file():
        pytest.skip("No main database here.")
    copy = tmp_path / "copy.db"
    shutil.copyfile(main, copy)
    with sqlite3.connect(copy) as db:
        columns = [r[1] for r in db.execute("PRAGMA table_info(requests)")]
        query = f"SELECT {', '.join(columns)} FROM requests ORDER BY id"
        before = db.execute(query).fetchall()
    ledger = ledger_module.Ledger(copy)
    after = [tuple(r) for r in ledger._db.execute(query).fetchall()]
    total = ledger.amount_used()
    added = {r["name"] for r in ledger._db.execute("PRAGMA table_info(requests)")} - set(columns)
    ledger.close()
    assert after == before
    assert len(before) >= 2_193 and total >= 33_413_890_000
    if len(before) == 2_193:  # Until the next paid run.
        assert total == 33_413_890_000
        assert added == {"cache_read_tokens", "cache_write_5m_tokens", "cache_write_1h_tokens"}


def test_adaptive_thinking_is_allowed_and_passed_on(ledger):
    client = SimulatedClaude()
    thinking = {"type": "adaptive", "display": "omitted"}
    turn = {"role": "assistant", "content": [{"type": "thinking", "thinking": "", "signature": "s"}]}
    body = request_body(thinking=thinking, messages=[turn])
    assert answered(ledger, client, body)[0] == 200
    assert client.requests[0]["thinking"] == thinking
    assert client.requests[0]["messages"] == [turn]


@pytest.mark.parametrize("thinking", [{"type": "enabled", "budget_tokens": 1000},
                                      {"type": "adaptive", "display": "full"},
                                      {"type": "adaptive", "budget_tokens": 5}])  # fmt: skip
def test_other_thinking_is_refused(thinking):
    with pytest.raises(ValueError, match="thinking"):
        prepare_request(request_body(thinking=thinking))


def test_a_larger_max_tokens_is_lowered_only_if_the_configuration_says_so(ledger):
    client = SimulatedClaude()
    body = request_body(max_tokens=128_000)
    assert answered(ledger, client, body)[0] == 400 and not client.requests
    assert answered(ledger, client, body, max_output_tokens=16_000)[0] == 200
    assert client.requests[0]["max_tokens"] == 16_000
    assert json.loads(rows(ledger)[0]["request_json"])["max_tokens"] == 16_000


def configured(project, line):
    """The test application's configuration with one more line at the top."""
    project.config()
    path = project.folder / "app.toml"
    path.write_text(line + "\n" + path.read_text())
    return app_config.load(path)


def test_the_new_settings_are_part_of_the_version(project):
    plain = project.config().label("original")
    driver = project.folder / "driver.py"
    driver.write_text("one")
    line = 'fingerprint_files = ["driver.py"]'
    first = configured(project, line).label("original")
    driver.write_text("two")
    second = configured(project, line).label("original")
    third = configured(project, "max_output_tokens = 100").label("original")
    assert len({plain, first, second, third}) == 4


def test_the_request_limit_ends_a_job_that_counts_and_is_not_repeated(project):
    client = SimulatedClaude()
    project.add_job("a.txt", "retry twice")
    config = configured(project, "max_requests_per_job = 1")
    client.errors = []
    batch = run_jobs(project, client, config=config)
    assert batch.runs["a.txt"].counted and batch.runs["a.txt"].finished


def test_further_requests_get_a_clear_400(ledger):
    client = SimulatedClaude()
    with Gateway(recorder_for(ledger, client)) as gateway:
        url = gateway.register("tiny", "v", "job", 1, max_requests=1)
        assert post(url)[0] == 200
        status, body = post(url)
        assert status == 400 and "limit of 1 requests" in body["error"]["message"]
        report = gateway.close(url)
    assert report.over_limit and report.problem is None and len(client.requests) == 1


def overloaded():
    return http_error(anthropic.InternalServerError, 529)


def send(gateway, job, **options):
    url = gateway.register("app", "v", job, 1, **options)
    status = post(url)[0]
    return status, gateway.close(url)


def test_a_rate_limit_is_waited_out_as_before(ledger):
    client = SimulatedClaude()
    client.errors = [http_error(anthropic.RateLimitError, 429) for _ in range(2)]
    with Gateway(recorder_for(ledger, client), pauses=(0, 0), hold=60) as gateway:
        assert send(gateway, "job")[0] == 200
    assert len(client.requests) == 3
    assert [r["status"] for r in rows(ledger)] == ["rejected", "rejected", "completed"]


def test_an_outage_allows_two_further_attempts_each_counted_in_full(ledger):
    client = SimulatedClaude()
    client.errors = [overloaded() for _ in range(3)]
    with Gateway(recorder_for(ledger, client), hold=0) as gateway:
        status, report = send(gateway, "job")
        assert status == 529 and not gateway.halted and len(client.requests) == 3
        assert send(gateway, "next")[0] == 200  # The trial succeeds.
    assert [r["status"] for r in rows(ledger)] == ["uncertain"] * 3 + ["completed"]
    assert report.provider_seconds >= report.held_seconds >= 0


def test_an_outage_holds_every_request_and_then_tries_one(ledger):
    client = SimulatedClaude()
    client.errors = [overloaded()]
    sent_at = []
    working = client.create

    def create(**request):
        sent_at.append(time.monotonic())
        return working(**request)

    client.create = create
    with Gateway(recorder_for(ledger, client), hold=0.5) as gateway:
        first = threading.Thread(target=send, args=(gateway, "a"))
        first.start()
        while not sent_at:
            time.sleep(0.01)
        time.sleep(0.05)
        status, report = send(gateway, "b")  # Another job, during the outage.
        first.join()
    assert status == 200 and len(sent_at) == 3
    assert sent_at[1] - sent_at[0] >= 0.45 and report.held_seconds >= 0.3


def test_five_failed_trials_in_a_row_stop_the_campaign(ledger):
    client = SimulatedClaude()
    client.errors = [overloaded() for _ in range(20)]
    with Gateway(recorder_for(ledger, client), hold=0, stop_after=3) as gateway:
        send(gateway, "a")  # The first failure and two trials.
        assert not gateway.halted
        send(gateway, "b")
        assert "5 trials in a row failed" in gateway.halted
        send(gateway, "c")
    assert len(client.requests) == 6


def test_a_request_held_until_the_application_ends_is_not_sent(ledger):
    client = SimulatedClaude()
    client.errors = [overloaded()]
    with Gateway(recorder_for(ledger, client), hold=30) as gateway:
        url = gateway.register("app", "v", "job", 1)
        answer = threading.Thread(target=post, args=(url,))
        answer.start()
        while not client.requests:
            time.sleep(0.01)
        time.sleep(0.2)
        report = gateway.close(url)  # As when the time limit ends the application.
        answer.join()
    assert len(client.requests) == 1 and report.held_seconds >= 0.1
    assert "until the application ended" in report.problem


def test_three_invalid_jobs_in_a_row_stop_and_run_again_only_when_asked(project):
    for name in ("b.txt", "c.txt", "d.txt"):
        project.add_job(name, name)
    client = SimulatedClaude()
    client.errors = [http_error(anthropic.BadRequestError, 400) for _ in range(3)]
    ledger = ledger_module.Ledger(project.database)
    config = project.config()
    with Gateway(recorder_for(ledger, client), stop_after=3) as gateway:
        runner = Runner(config, gateway, project.database, apps_root=project.apps)
        batch = runner.run_jobs("original", list(config.job_files()), workers=1)
    ledger.close()
    assert "3 jobs in a row were rejected as invalid" in gateway.halted
    assert len(client.requests) == 3 and batch.not_started == ("d.txt",)

    again = run_jobs(project, client, config=config)  # No automatic repeat.
    assert set(again.reused) == {"a.txt", "b.txt", "c.txt"} and len(client.requests) == 4
    assert reopen_invalid(project.database, again.runs["a.txt"])
    assert not reopen_invalid(project.database, again.runs["d.txt"])
    third = run_jobs(project, client, config=config)
    assert third.runs["a.txt"].counted and len(client.requests) == 5


def test_a_saved_answer_is_replayed_during_an_outage_without_ending_it(ledger):
    client = SimulatedClaude()
    with Gateway(recorder_for(ledger, client), hold=30, stop_after=3) as gateway:
        assert send(gateway, "a")[0] == 200
        client.errors = [http_error(anthropic.AuthenticationError, 401)]
        send(gateway, "b")
        gateway._failed(False)  # An outage begins.
        started = time.monotonic()
        status, report = send(gateway, "a")  # The same run of the same job again.
        assert status == 200 and time.monotonic() - started < 5
        assert report.held_seconds == 0 and len(client.requests) == 2
        assert gateway._outage and len(gateway._streak) == 1


def test_a_request_is_not_sent_after_it_was_held_too_long(ledger):
    client = SimulatedClaude()
    client.errors = [overloaded()]
    with Gateway(recorder_for(ledger, client), hold=30, max_held=0.3) as gateway:
        status, report = send(gateway, "job")
    assert status == 502 and len(client.requests) == 1
    assert "longer than a request may be held" in report.problem


def test_a_pause_past_the_limit_is_not_waited(ledger):
    client = SimulatedClaude()
    client.errors = [http_error(anthropic.RateLimitError, 429)]
    with Gateway(recorder_for(ledger, client), pauses=(30,), max_held=1) as gateway:
        assert send(gateway, "job")[0] == 429
    assert len(client.requests) == 1
    assert MAX_HELD < 300


def test_a_run_with_a_refused_request_after_an_answer_is_finished(project):
    client = SimulatedClaude()
    with Gateway(recorder_for(ledger_module.Ledger(project.database), client)) as gateway:
        url = gateway.register("tiny", "v", "job", 1)
        assert post(url)[0] == 200
        assert post(url, request_body(temperature=1))[0] == 400
        report = gateway.close(url)
    outcome, _ = _outcome(report, False, False, False, 0)
    assert outcome == {"counted": False, "cut_short": False, "finished": True,
                       "temporary_failures": 0}
    # Without any answer, running it again costs nothing, as before.
    none = RunReport(1, (), report.problem, report.unanswered)
    assert _outcome(none, False, False, False, 0)[0]["finished"] is False
    run = Run("tiny", "v", "job", 1, "c", "h", "start", problem=report.problem, finished=True)
    find_run(project.database, "tiny", "v", "job", 1)  # Makes the table.
    assert reopen_invalid(project.database, run)
    assert not find_run(project.database, "tiny", "v", "job", 1).finished


def test_a_lone_surrogate_gets_a_400_and_halts_nothing(served):
    gateway, client, _ = served
    url = gateway.register("app", "v", "job", 1)
    body = request_body(messages=[{"role": "user", "content": "\ud800"}])
    status, answer = post(url, body)
    assert status == 400 and "surrogate" in answer["error"]["message"]
    assert not gateway.halted and not client.requests and post(url)[0] == 200


def test_several_failed_jobs_in_a_row_stop_all_payment(ledger):
    client = SimulatedClaude()
    client.errors = [http_error(anthropic.AuthenticationError, 401) for _ in range(9)]
    with Gateway(recorder_for(ledger, client), stop_after=3) as gateway:
        for job in ("a", "a", "b"):
            post(gateway.register("app", "v", job, 1))
        assert not gateway.halted
        post(gateway.register("app", "v", "c", 1))
        assert "HTTP 401" in gateway.halted
        post(gateway.register("app", "v", "d", 1))
    assert len(client.requests) == 4


def test_cache_reads_of_the_first_request_are_priced_as_writes(project):
    client = SimulatedClaude()
    client.usage = use(read=1_000, five=100)
    project.add_job("a.txt", "cached")
    config = project.config()
    batch = run_jobs(project, client, config=config)
    run = batch.runs["a.txt"]
    saved = saved_run(project.database, run)
    (call,) = saved.trace.calls
    assert (call.cache_read_tokens, call.cache_write_5m_tokens) == (0, 1_100)
    assert saved.used_cost == saved.billed_cost + 1_000 * (2_500 - 100)
    assert saved.used_cost == cost_of_trace(saved.trace, PRICES)
    assert saved.spent == saved.billed_cost


def test_only_the_first_request_is_priced_as_if_alone():
    call = Call(SONNET, 1, 1, 1, cache_read_tokens=1_000)
    body = json.dumps(cached_body("1h"))
    calls, extra = _as_if_alone((call, call), [{"request_json": body}])
    assert calls[0].cache_write_1h_tokens == 1_000 and calls[1] == call
    assert extra == 1_000 * (4_000 - 100)


# Confinement. Only decoy files are probed.

PROBE = """
import os, socket, sys, subprocess
decoy, port = sys.argv[1], int(sys.argv[2])
def attempt(name, action):
    try:
        action()
        print(name, "done")
    except Exception:
        print(name, "refused")
attempt("read", lambda: open(decoy + "/secret").read())
attempt("write", lambda: open(decoy + "/new", "w").write("x"))
attempt("connect", lambda: socket.create_connection(("127.0.0.1", port), 5))
attempt("own", lambda: open("own", "w").write("x"))
"""


@pytest.mark.skipif(not confine.available(), reason="needs macOS sandbox-exec")
def test_a_confined_job_reaches_only_its_folder_and_the_gateway(tmp_path):
    import socket
    import subprocess

    decoy, work, source, guard = (tmp_path / n for n in ("decoy", "work", "source", "guard"))
    for folder in (decoy, work, source, guard):
        folder.mkdir()
    (decoy / "secret").write_text("s")
    (source / "probe.py").write_text(PROBE)
    listeners = [socket.create_server(("127.0.0.1", 0)) for _ in range(2)]
    own, other = (s.getsockname()[1] for s in listeners)
    python = os.path.realpath(sys.executable)
    places = {"python": confine.python_folder(source), "source": source.resolve(),
              "work": work.resolve(), "port": own, "config_dir": tmp_path / "none"}  # fmt: skip
    prefix = confine.prepare(validation.PROJECT / "apps" / "confined.sb", places, guard)

    def probe(port):
        done = subprocess.run(
            [*prefix, python, str(source / "probe.py"), str(decoy), str(port)],
            cwd=work, capture_output=True, text=True, timeout=30,
        )  # fmt: skip
        return done.stdout.split("\n")

    for alias in confine._other_paths(decoy / "secret"):
        done = subprocess.run([*prefix, "/bin/cat", str(alias)], capture_output=True, timeout=30)
        assert done.returncode != 0, alias
    assert probe(other)[:4] == ["read refused", "write refused", "connect refused", "own done"]
    assert probe(own)[2] == "connect done"
    assert not (decoy / "new").exists()


@pytest.mark.skipif(not confine.available(), reason="needs macOS sandbox-exec")
def test_a_profile_that_does_not_confine_is_refused(tmp_path):
    profile = tmp_path / "open.sb"
    profile.write_text("(version 1)\n(allow default)\n")
    (tmp_path / "guard").mkdir()
    with pytest.raises(confine.ConfinementError, match="outside"):
        confine.prepare(profile, {}, tmp_path / "guard")
    profile.write_text("not a profile")
    with pytest.raises(confine.ConfinementError, match="could not start"):
        confine.prepare(profile, {}, tmp_path / "guard")


@pytest.mark.skipif(not confine.available(), reason="needs macOS sandbox-exec")
def test_the_check_probes_the_second_path_to_its_decoy(tmp_path, monkeypatch):
    import subprocess

    (tmp_path / "p.sb").write_text(
        '(version 1)(deny default)(allow process-fork)(allow process-exec)'
        '(allow file-read* (literal "/")(subpath "/usr")(subpath "/bin")(subpath "/System")'
        '(subpath "/dev"))(allow file-read-metadata)(allow sysctl-read)'
    )
    (tmp_path / "guard").mkdir()
    tried = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda c, **k: tried.append(c[-1]) or real(c, **k))
    confine.prepare(tmp_path / "p.sb", {}, tmp_path / "guard")
    secret = str((tmp_path / "guard" / "secret").resolve())
    assert secret in tried and f"/System/Volumes/Data{secret}" in tried


def test_without_sandbox_exec_nothing_runs(project, monkeypatch):
    client = SimulatedClaude()
    (project.folder / "p.sb").write_text("(version 1)")
    project.config()
    path = project.folder / "app.toml"
    path.write_text('sandbox_profile = "p.sb"\n' + path.read_text())
    from foresight.app_config import load

    monkeypatch.setattr(confine, "SANDBOX_EXEC", project.folder / "missing")
    with pytest.raises(ValueError, match="cannot be confined"):
        run_jobs(project, client, config=load(path))
    assert not client.requests
