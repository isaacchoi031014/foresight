import sqlite3

import pytest

from conftest import paid_recorder
from foresight.importers.ledger import ReadOnlyLedger, trace_from_job_run
from foresight.prices import PRICES
from foresight.recorder import Recorder
from foresight.trace import cost_of_trace

REQUEST = {
    "model": "claude-sonnet-5-5",
    "max_tokens": 100,
    "messages": [{"role": "user", "content": "Hi"}],
}


def ask(recorder, *requests, version="original"):
    job_run = recorder.start_job(app_type="demo", app_version=version, job_id="j1")
    for request in requests:
        job_run.send(request)
    return job_run


def convert(job_run, version="original"):
    return trace_from_job_run(job_run, app="demo", version=version, job_id="j1", run=1)


def test_a_job_run_becomes_a_trace_with_the_same_cost(ledger, claude):
    second = REQUEST | {"model": "claude-opus-5-6"}
    job_run = ask(paid_recorder(ledger, claude), REQUEST, second)
    trace = convert(job_run)
    assert [(c.model, c.order, c.call_id) for c in trace.calls] == [
        ("claude-sonnet-5-5", 1, "msg_1"),
        ("claude-opus-5-6", 2, "msg_2"),
    ]
    assert cost_of_trace(trace, PRICES) == job_run.cost
    assert trace.ended_early is None


def test_a_version_that_shares_saved_answers_gets_its_own_trace(ledger, claude):
    recorder = paid_recorder(ledger, claude)
    ask(recorder, REQUEST)
    # Nothing new is paid for, so the ledger has no row under "changed".
    trace = convert(ask(recorder, REQUEST, version="changed"), "changed")
    assert claude.requests_sent == 1
    assert len(trace.calls) == 1


def test_an_unusual_ending_is_recorded(ledger, claude):
    claude.stop_reason = "max_tokens"
    assert convert(ask(paid_recorder(ledger, claude), REQUEST)).ended_early == "max_tokens"


def test_the_read_only_ledger_can_replay_but_not_write(ledger, claude):
    ask(paid_recorder(ledger, claude), REQUEST)
    read_only = ReadOnlyLedger(ledger.path)
    try:
        replayed = ask(Recorder(read_only, experiment="replay"), REQUEST)
        assert len(convert(replayed).calls) == 1
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            read_only._db.execute("DELETE FROM requests")
    finally:
        read_only.close()


def test_stopping_while_a_tool_is_wanted_is_ending_early(ledger, claude):
    claude.stop_reason = "tool_use"
    assert convert(ask(paid_recorder(ledger, claude), REQUEST)).ended_early == "tool_use"


def test_the_read_only_ledger_stops_a_paid_call_before_it_is_sent(ledger, claude):
    read_only = ReadOnlyLedger(ledger.path)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            ask(paid_recorder(read_only, claude), REQUEST)
        assert claude.requests_sent == 0
    finally:
        read_only.close()


def test_a_missing_ledger_is_not_created(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        ReadOnlyLedger(tmp_path / "none.db")
    assert not (tmp_path / "none.db").exists()
