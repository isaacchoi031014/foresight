"""Tests of which jobs count, of repeating them, and of the rehearsal. All simulated."""

import json
import signal
import sqlite3
import time

import anthropic
import httpx2
import pytest

from conftest import paid_recorder
from foresight import __main__ as command_line
from foresight import ledger as ledger_module, versions
from foresight.app_predict import predict, report_text
from foresight.gateway import Gateway
from foresight.ledger import BudgetExceeded
from foresight.prices import PRICES, cost_of
from foresight.rehearsal import (
    BASELINE,
    REHEARSED,
    rehearse,
    request_size,
    simple_estimates,
)
from foresight.runner import Runner, SavedRun, find_run, saved_run
from foresight.simulated import SimulatedClaude
from foresight.trace import Call, Trace
from test_app_integration import (  # noqa: F401 (two are fixtures)
    MODEL,
    Project,
    command,
    http_error,
    nothing_outside_the_test_folder,
    project,
    recorder_for,
    run_jobs,
    statuses,
)


def server_error():
    return http_error(anthropic.InternalServerError, 500)


def one_run(project, client, job="a.txt", **options):
    return run_jobs(project, client, jobs=[job], **options).runs[job]


class Cut(SimulatedClaude):
    """Every answer is cut off at the length limit."""

    def create(self, **request):
        reply = super().create(**request)
        reply.stop_reason = "max_tokens"
        return reply


class Slow(SimulatedClaude):
    """Answers only after the application has been stopped."""

    def __init__(self, seconds, **options):
        super().__init__(**options)
        self.seconds = seconds

    def create(self, **request):
        time.sleep(self.seconds)
        return super().create(**request)


# Which jobs count


def test_an_answered_job_counts_even_if_the_answer_was_cut_off(project):
    run = one_run(project, Cut())
    saved = saved_run(project.database, run)
    assert run.counted and run.finished and saved.counts
    assert saved.trace.ended_early == "max_tokens"


def test_an_answered_job_counts_even_if_the_application_then_fails(project):
    project.config()
    path = project.folder / "app.toml"
    # The application's last line runs, then this wrapper exits with an error.
    wrapper = "import runpy,sys; sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0]); sys.exit(3)"
    path.write_text(path.read_text().replace(
        '"{source}/app.py"', f'"-c", {json.dumps(wrapper)}, "{{source}}/app.py"'
    ))
    from foresight import app_config

    run = one_run(project, SimulatedClaude(), config=app_config.load(path))
    saved = saved_run(project.database, run)
    assert run.exit_code == 3 and run.problem
    assert run.counted and run.finished and saved.counts and not saved.succeeded


def test_a_temporary_failure_is_repeated_once_and_its_cost_reported(project):
    client = SimulatedClaude()
    client.errors = [server_error()]
    run = one_run(project, client)
    saved = saved_run(project.database, run)
    assert saved.counts and saved.succeeded
    assert run.temporary_failures == 1 and "HTTP 500" in run.first_problem
    assert statuses(project.database) == ["uncertain", "completed"]
    assert saved.spent > saved.used_cost > 0


def test_a_second_temporary_failure_is_final(project):
    client = SimulatedClaude()
    client.errors = [server_error(), server_error()]
    run = one_run(project, client)
    assert not run.counted and run.finished and run.temporary_failures == 2
    again = run_jobs(project, client)
    assert again.reused == ("a.txt",) and len(client.requests) == 2


@pytest.mark.parametrize(
    ("error", "requests", "finished", "cut_short"),
    [
        (http_error(anthropic.BadRequestError, 400), 1, True, False),
        (http_error(anthropic.APIStatusError, 413), 1, True, False),
        (http_error(anthropic.AuthenticationError, 401), 1, False, True),
        (http_error(anthropic.RateLimitError, 429), 2, True, False),
        (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x.test")),
         2, True, False),
    ],
)
def test_only_temporary_errors_are_repeated(project, error, requests, finished, cut_short):
    client = SimulatedClaude()
    client.errors = [error]
    run = one_run(project, client)
    assert len(client.requests) == requests
    assert run.counted == (requests == 2)
    assert (run.finished, run.cut_short) == (finished, cut_short)


def test_time_limit_without_a_request_is_repeated(project):
    project.add_job("c.txt", "child")
    run = one_run(project, SimulatedClaude(), "c.txt", config=project.config(time_limit=1))
    assert run.timed_out and run.temporary_failures == 2 and not run.counted


def test_no_request_does_not_count(project):
    project.add_job("s.txt", "silent")
    run = one_run(project, SimulatedClaude(), "s.txt")
    assert not (run.counted or run.finished or run.cut_short)


def unfinish(project):
    """As when the application stopped waiting for an answer on its own."""
    with sqlite3.connect(project.database) as db:
        db.execute("UPDATE app_runs SET finished = 0")


def test_a_job_ended_by_the_time_limit_counts_and_is_not_repeated(project):
    config = project.config(time_limit=1)
    client = Slow(2)
    run = one_run(project, client, config=config)
    assert run.timed_out and run.counted and run.finished
    assert saved_run(project.database, run).counts

    again = run_jobs(project, client, config=config)
    assert again.reused == ("a.txt",) and len(client.requests) == 1


def test_a_counted_but_unfinished_run_is_repeated_for_free(project):
    config = project.config(time_limit=1)
    client = Slow(2)
    one_run(project, client, config=config)
    unfinish(project)
    again = run_jobs(project, client, config=config)
    assert again.reused == () and again.runs["a.txt"].problem is None
    assert again.runs["a.txt"].finished and len(client.requests) == 1


def test_a_free_repeat_never_pays_even_if_the_request_changed(project):
    config = project.config(time_limit=1)
    client = Slow(2)
    first = one_run(project, client, config=config)
    unfinish(project)
    with sqlite3.connect(project.database) as db:  # As if the prompt had today's date.
        db.execute("UPDATE requests SET request_key = 'another day'")
    second = one_run(project, client, config=config)
    assert len(client.requests) == 1
    assert (second.counted, second.request_keys) == (True, first.request_keys)


def test_an_answer_that_cannot_be_saved_stops_all_payment(ledger, monkeypatch):
    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(ledger_module.Ledger, "mark_completed", fail)
    client = SimulatedClaude()
    from test_app_integration import post, request_body

    with Gateway(recorder_for(ledger, client)) as gateway:
        url = gateway.register("app", "v1", "job", 1)
        assert post(url)[0] == 500
        assert post(url, request_body(system="Second"))[0] == 400
        assert gateway.halted
    assert len(client.requests) == 1


# Inputs and the main database


def test_an_edit_during_a_prediction_is_refused(project):
    client = SimulatedClaude()
    run_jobs(project, client)
    config = project.config()
    before = find_run(project.database, "tiny", config.label("original"), "a.txt", 1)
    project.add_job("a.txt", "edited while predicting")
    ledger = ledger_module.Ledger(project.database)
    with Gateway(recorder_for(ledger, client)) as gateway:
        runner = Runner(config, gateway, project.database, apps_root=project.apps)
        with pytest.raises(ValueError, match="changed since the original run"):
            runner.run_jobs("changed", ["a.txt"], input_hashes={"a.txt": before.input_hash})
    assert len(client.requests) == 1


def test_an_input_edited_before_it_is_copied_is_not_used(project, monkeypatch):
    original = versions.prepare

    def edit_then_prepare(*args):  # Runs after the checksum and before the copy.
        project.add_job("a.txt", "edited")
        return original(*args)

    monkeypatch.setattr(versions, "prepare", edit_then_prepare)
    client = SimulatedClaude()
    run = one_run(project, client)
    assert "input file changed" in run.problem and run.cut_short
    assert client.requests == []


def test_the_application_reads_a_copy_at_the_same_path_every_time(project):
    project.config()
    path = project.folder / "app.toml"
    text = path.read_text().replace('install = [', 'simulated_reply = "x"\ninstall = [')
    path.write_text(text)
    project.add_job("a.txt", "env")
    from foresight import app_config

    seen = []
    for _ in range(2):
        with sqlite3.connect(project.database) as db:
            if seen:
                db.execute("UPDATE app_runs SET finished = 0, counted = 0")
        run = one_run(project, SimulatedClaude(), config=app_config.load(path))
        seen.append(json.loads(run.output_tail.splitlines()[0])["HOME"])
    assert seen[0] == seen[1]


@pytest.mark.parametrize("extra", [[], ["--paid", "--approved-dollars", "1",
                                       "--experiment", "x"]])
def test_real_mode_refuses_to_start_a_new_ledger(project, capsys, extra):
    assert command(project, "run", "--version", "original", *extra) == 2
    assert "main database is missing" in capsys.readouterr().out
    assert not ledger_module.DEFAULT_PATH.exists()


def test_a_hangup_stops_like_a_termination(project, monkeypatch):
    before = signal.getsignal(signal.SIGHUP)
    seen = []
    monkeypatch.setattr(
        command_line, "_command",
        lambda *a: seen.append(signal.getsignal(signal.SIGHUP)) or 0,
    )
    signal.signal(signal.SIGHUP, signal.SIG_DFL)
    try:
        command(project, "run", "--version", "original")
        assert seen == [command_line._interrupt]
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_DFL
    finally:
        signal.signal(signal.SIGHUP, before)


def test_an_interruption_after_the_last_job_is_still_recorded(project, monkeypatch):
    original = Runner._run_one

    def then_interrupt(self, *arguments):
        run = original(self, *arguments)
        self.interrupt()
        return run

    monkeypatch.setattr(Runner, "_run_one", then_interrupt)
    batch = run_jobs(project, SimulatedClaude())
    assert batch.runs["a.txt"].counted and batch.not_started == ()
    assert batch.stopped == "interrupted"


def test_nothing_is_paid_after_an_interrupted_rehearsal(project, monkeypatch):
    client = SimulatedClaude()
    run_jobs(project, client)
    original = Runner._run_one

    def then_interrupt(self, *arguments):
        run = original(self, *arguments)
        self.interrupt()
        return run

    monkeypatch.setattr(Runner, "_run_one", then_interrupt)
    config = project.config()
    ledger = ledger_module.Ledger(project.database)
    with Gateway(recorder_for(ledger, client)) as gateway:
        runner = Runner(config, gateway, project.database, apps_root=project.apps)
        with pytest.raises(KeyboardInterrupt):
            predict(config, runner, original="original", changed="changed")
    ledger.close()
    assert len(client.requests) == 1


def test_the_spending_limit_can_block_the_repeat(project):
    client = SimulatedClaude()
    client.errors = [server_error()]
    # Enough for one reservation, but not for the failed one and a second.
    batch = run_jobs(project, client, dollars="0.008")
    run = batch.runs["a.txt"]
    assert batch.stopped.startswith("blocked") and run.problem.startswith("blocked")
    assert (run.counted, run.finished, run.cut_short) == (False, False, True)
    assert run.temporary_failures == 1 and "HTTP 500" in run.first_problem
    assert len(client.requests) == 1 and statuses(project.database) == ["uncertain"]


def test_paying_needs_a_ledger_with_earlier_requests(project, capsys):
    ledger_module.Ledger(ledger_module.DEFAULT_PATH).close()
    code = command(project, "run", "--version", "original", "--paid",
                   "--approved-dollars", "1", "--experiment", "x")
    assert code == 2 and "no recorded request" in capsys.readouterr().out


def test_the_price_table_records_when_it_was_checked():
    from foresight import prices

    assert prices.PRICES_CHECKED_ON == "2026-12-31"


# The rehearsal


def saved(job, requests, tokens=(1_000, 100), counts=True, model=MODEL):
    """A saved run with one call of these tokens for each request."""
    calls = tuple(Call(model, *tokens, order=n) for n in range(1, len(requests) + 1))
    cost = sum(cost_of(model, *tokens) for _ in calls)
    trace = Trace("app", "v", job, 1, calls)
    return SavedRun(None, trace, 0, cost, cost, cost, counts, counts, tuple(requests))


def asking(characters, model=MODEL):
    return {"model": model, "messages": [{"role": "user", "content": "x" * characters}]}


def test_request_size_counts_system_and_message_text():
    request = {
        "model": MODEL,
        "system": [{"type": "text", "text": "abc"}],
        "messages": [
            {"role": "user", "content": "de"},
            {"role": "assistant", "content": [{"type": "tool_use", "input": {"a": "zzz"}}]},
            {"role": "user", "content": [
                {"type": "text", "text": "f"},
                {"type": "tool_result", "content": "ghij"},
            ]},
        ],
    }  # fmt: skip
    assert request_size(request) == 10


def test_a_ninefold_job_is_estimated_from_the_rehearsal():
    originals = {"big": saved("big", [asking(100)])}
    estimates, rules = simple_estimates(
        originals, {"big": saved("big", [asking(100)])}, {"big": saved("big", [asking(900)])},
        {}, PRICES,
    )  # fmt: skip
    assert rules == {"big": REHEARSED}
    assert estimates[0].simple_estimate == cost_of(MODEL, 9_000, 100)
    assert estimates[0].original_cost == cost_of(MODEL, 1_000, 100)
    assert not estimates[0].unchanged


def test_rounding_happens_once_for_the_whole_job():
    originals = {"j": saved("j", [asking(3), asking(3)], tokens=(1, 0))}
    old = {"j": saved("j", [asking(3), asking(3)])}
    new = {"j": saved("j", [asking(4), asking(4)])}
    estimates, _ = simple_estimates(originals, old, new, {}, PRICES)
    assert estimates[0].simple_estimate == 5_333  # 2 * 4/3 tokens * 2000.


def test_the_model_the_changed_version_asked_for_sets_the_price():
    originals = {"j": saved("j", [asking(10)])}
    estimates, _ = simple_estimates(
        originals, {"j": saved("j", [asking(10)])},
        {"j": saved("j", [asking(10, "claude-opus-5-5")])}, {}, PRICES,
    )  # fmt: skip
    assert estimates[0].simple_estimate == cost_of("claude-opus-5-5", 1_000, 100)


def test_mixed_rules_in_one_list():
    jobs = ("same", "fewer", "failed", "missing")
    originals = {j: saved(j, [asking(10)]) for j in jobs}
    old = {
        "same": saved("same", [asking(10)]),
        "fewer": saved("fewer", [asking(10)]),
        "failed": saved("failed", [asking(10)], counts=False),
    }
    new = old | {"same": saved("same", [asking(20)]),
                 "fewer": saved("fewer", [asking(20), asking(20)])}
    estimates, rules = simple_estimates(originals, old, new, {}, PRICES)
    assert rules == {"same": REHEARSED, "fewer": BASELINE, "failed": BASELINE,
                     "missing": BASELINE}
    values = {e.job_id: e.simple_estimate for e in estimates}
    assert values["same"] == cost_of(MODEL, 2_000, 100)
    assert values["fewer"] == values["failed"] == values["missing"] == cost_of(MODEL, 1_000, 100)


def test_rehearsal_is_kept_apart_and_reused(project):
    database = project.folder / "rehearsal.db"
    config = project.config()
    found = rehearse(config, ["original", "changed"], ["a.txt"], database=database,
                     apps_root=project.apps)
    assert request_size(found["changed"]["a.txt"].requests[0]) > request_size(
        found["original"]["a.txt"].requests[0]
    )
    rehearse(config, ["original"], ["a.txt"], database=database, apps_root=project.apps)
    assert len(statuses(database)) == 2
    assert not ledger_module.DEFAULT_PATH.exists()
    with pytest.raises(ValueError, match="main database"):
        ledger_module.Ledger(ledger_module.DEFAULT_PATH).close()
        rehearse(config, ["original"], ["a.txt"], database=ledger_module.DEFAULT_PATH)


def prediction(project, **options):
    client = SimulatedClaude()
    config = project.config()
    run_jobs(project, client, config=config)
    ledger = ledger_module.Ledger(project.database)
    with Gateway(recorder_for(ledger, client)) as gateway:
        runner = Runner(config, gateway, project.database, apps_root=project.apps)
        report = predict(config, runner, original="original", changed="changed", **options)
    ledger.close()
    return report


def test_prediction_uses_the_rehearsal_unless_told_not_to(project):
    project.add_job("b.txt", "more " * 40)
    report = prediction(project)
    assert set(report["rules"].values()) == {REHEARSED}
    assert "2 from the rehearsal, 0 from" in report_text(report)


def test_prediction_without_rehearsal(project):
    report = prediction(project, use_rehearsal=False)
    assert set(report["rules"].values()) == {BASELINE}
    assert "no rehearsal" in report_text(report)
    assert not (ledger_module.DEFAULT_PATH.parent / "rehearsal.db").exists()


def test_rehearse_command(project, capsys):
    assert command(project, "rehearse", "--version", "original", "changed") == 0
    out = capsys.readouterr().out
    assert out.count("SIMULATED") == 2 and "1 of them with one request" in out
    assert (ledger_module.DEFAULT_PATH.parent / "rehearsal.db").exists()


def test_simulated_dollars_are_not_limited_but_paid_requests_are(
    project, monkeypatch, ledger, claude
):
    monkeypatch.setattr(ledger_module, "HARD_LIMIT", 1)
    config = project.config()
    database = project.folder / "rehearsal.db"
    rehearse(config, ["original"], ["a.txt"], database=database, apps_root=project.apps)
    with pytest.raises(BudgetExceeded, match="total"):
        paid_recorder(ledger, claude).start_job(
            app_type="t", app_version="v", job_id="j"
        ).send({"model": "claude-sonnet-5-5", "max_tokens": 10, "messages": []})
    assert not claude.requests_sent
    # Only the stand-ins may answer a rehearsal, so none can pay.
    with pytest.raises(ValueError, match="real client"):
        rehearse(config, ["original"], ["a.txt"], database=database, client=claude)
