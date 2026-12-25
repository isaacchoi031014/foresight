import json

import pytest

from foresight.importers.exgentic import build_traces, read_exgentic, task_key, unpaired_jobs
from foresight.locked import LOCKED_APPS, LockedApplication


def span(span_id="s1", task="What is it?", tokens=(10, 2), code=1, start="2026-01-01T00:00:00+00:00"):
    messages = [{"parts": [{"content": f"Question: {task}\n\nYou must answer."}]}]
    return {
        "span_id": span_id,
        "parent_span_id": "",
        "start_time": start,
        "status": {"code": code, "message": ""},
        "attributes": {
            "gen_ai.operation.name": "chat",
            "gen_ai.input.messages": json.dumps(messages),
            "gen_ai.system_instructions": None,
            "gen_ai.request.model": "m",
            "gen_ai.response.model": "cloud.m-long-name",
            "gen_ai.usage.input_tokens": tokens and tokens[0],
            "gen_ai.usage.output_tokens": tokens and tokens[1],
        },
    }


def session(session_id, spans=None, harness="h1", status="success", benchmark="browsecompplus"):
    return {
        "benchmark": benchmark,
        "harness": harness,
        "models": ["m"],
        "session_id": session_id,
        "status": status,
        "total_tokens": None,
        "spans": [span()] if spans is None else spans,
    }


def build(*rows):
    return build_traces(rows, "browsecompplus")


def test_a_session_becomes_a_trace():
    later = span("s2", tokens=(30, 4), start="2026-01-01T00:00:00.500+00:00")
    data = build(session("a", [span(), later]), session("x", benchmark="appworld"))
    [trace] = data.traces
    assert (trace.app, trace.version, trace.run, trace.ended_early) == (
        "browsecompplus",
        "h1 / m",
        0,
        None,
    )
    assert [(c.model, c.input_tokens, c.order) for c in trace.calls] == [
        ("m", 10, 1),
        ("m", 30, 2),
    ]
    assert len(trace.job_id) == 16


def test_the_same_task_has_the_same_job_id_in_every_version():
    other = span(task="  WHAT is it!  ")
    data = build(session("a"), session("b", [other], harness="h2"))
    assert len({trace.job_id for trace in data.traces}) == 1
    assert data.distinct_tasks == 1
    assert unpaired_jobs(data, "h1 / m", "h2 / m") == (0, 0)


def test_a_repeated_task_is_unmatched_not_chosen_between():
    data = build(session("a"), session("b"), session("c", harness="h2"))
    assert [trace.version for trace in data.traces] == ["h2 / m"]
    report = data.versions["h1 / m"]
    assert (report.repeated_tasks, report.repeated_sessions, report.jobs) == (1, 2, 0)
    assert data.versions["h2 / m"].missing_sessions == 1
    assert unpaired_jobs(data, "h1 / m", "h2 / m") == (0, 1)


def test_missing_sessions_and_unreadable_tasks_are_counted():
    nameless = span()
    nameless["attributes"]["gen_ai.input.messages"] = "[]"
    other = session("c", [span(task="Another?")])
    data = build(session("a"), other, session("b", [nameless], harness="h2"))
    report = data.versions["h2 / m"]
    assert (report.no_task_key, report.missing_sessions, report.jobs) == (1, 1, 0)
    assert data.distinct_tasks == 2


def test_missing_zero_and_failed_calls_are_counted():
    spans = [
        span("s1"),
        span("s2", tokens=None, code=2),
        span("s3", tokens=None),
        span("s4", tokens=(0, 0)),  # Worked, so zero input means no token count.
        span("s5", code=2),  # Failed, but with token counts: kept.
        span("s6", tokens=(5, 0)),  # Zero output is only counted.
    ]
    data = build(session("a", spans, status="limit_reached"))
    report = data.versions["h1 / m"]
    assert (report.spans, report.error_spans) == (6, 2)
    assert (report.missing_usage_with_error, report.missing_usage_without_error) == (1, 2)
    assert (report.zero_input_calls, report.zero_output_calls) == (1, 2)
    assert report.ended_early == {"limit_reached": 1}
    assert data.traces[0].ended_early == "limit_reached"
    assert len(data.traces[0].calls) == 3


def test_token_counts_without_a_response_id_are_not_measured():
    measured = span("s1")
    measured["attributes"]["gen_ai.response.id"] = "r1"
    empty = span("s2")
    empty["attributes"]["gen_ai.response.id"] = ""
    spans = [measured, empty, span("s3"), span("s4", code=2), span("s5", tokens=None)]
    report = build(session("a", spans)).versions["h1 / m"]
    # s2 and s3. Not the failed request, nor the one without token counts.
    assert report.unmeasured_usage == 2


@pytest.mark.parametrize("status", ["success", "unsuccessful", "unknown"])
def test_finished_statuses_are_not_ended_early(status):
    assert build(session("a", status=status)).traces[0].ended_early is None


def test_a_total_that_does_not_match_is_counted():
    data = build(session("a") | {"total_tokens": 12}, session("b", harness="h2") | {"total_tokens": 99})
    assert data.versions["h1 / m"].total_tokens_differ == 0
    assert data.versions["h2 / m"].total_tokens_differ == 1


def test_a_session_listed_twice_is_an_error():
    with pytest.raises(ValueError, match="listed twice"):
        build(session("a"), session("a"))


def test_task_keys_of_the_other_benchmarks():
    def attributes(text):
        return {"gen_ai.input.messages": json.dumps([{"parts": [{"content": text}]}])}

    appworld = "{'email': 'a@b.com'}\nTask from supervisor:\nBuy Milk.\n\nmore"
    assert task_key("appworld", attributes(appworld)) == ("buy milk", "a@b.com")
    assert task_key("appworld", attributes("nothing")) is None
    swe = "Repository directory on the remote machine: /repo Fix it."
    assert task_key("swebench", attributes(swe)) == "repo fix it"


def test_locked_applications_are_refused(tmp_path):
    assert LOCKED_APPS == {
        "swebench", "telecom", "telecom-workflow", "tau2_telecom", "swebench-verified",
    }  # fmt: skip
    for app in LOCKED_APPS:
        with pytest.raises(LockedApplication):
            read_exgentic(tmp_path, app)  # Refused before any file is looked for.
        with pytest.raises(LockedApplication):
            build_traces([], app)
    assert build_traces([], "swebench", allow_locked=True).traces == []


def test_reading_files_and_using_the_cache(tmp_path, monkeypatch):
    pyarrow = pytest.importorskip("pyarrow")
    import pyarrow.parquet

    rows = [session("a"), session("x", benchmark="appworld")]
    pyarrow.parquet.write_table(pyarrow.Table.from_pylist(rows), tmp_path / "0.parquet")
    first = read_exgentic(tmp_path, "browsecompplus")
    assert len(first.traces) == 1

    def fail(*args):
        raise AssertionError("The Parquet files were read again.")

    monkeypatch.setattr("foresight.importers.exgentic._read_rows", fail)
    assert read_exgentic(tmp_path, "browsecompplus") == first


def test_the_cache_is_remade_when_files_or_code_change(tmp_path, monkeypatch):
    reads = []

    def rows(files, benchmark):
        reads.append(1)
        return [session("a")]

    monkeypatch.setattr("foresight.importers.exgentic._read_rows", rows)
    data = tmp_path / "0.parquet"
    code = tmp_path / "code.py"
    data.write_bytes(b"one")
    code.write_text("one")
    monkeypatch.setattr("foresight.importers.exgentic.CODE_FILES", (str(code),))

    def read():
        read_exgentic(tmp_path, "browsecompplus")
        return len(reads)

    assert (read(), read()) == (1, 1)
    data.write_bytes(b"longer")
    assert read() == 2
    (tmp_path / "REVISION").write_text("abc")
    assert read() == 3
    code.write_text("two")
    assert read() == 4


def test_no_sessions_is_an_error_and_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr("foresight.importers.exgentic._read_rows", lambda *args: [])
    (tmp_path / "0.parquet").write_bytes(b"")
    with pytest.raises(ValueError, match="No sessions"):
        read_exgentic(tmp_path, "appworld")
    assert not (tmp_path / "cache").exists()


def test_skipped_spans_other_models_and_statuses_are_counted():
    tool = span("t") | {"attributes": {"gen_ai.operation.name": "execute_tool"}}
    other = span("s2")
    other["attributes"]["gen_ai.request.model"] = "n"
    report = build(session("a", [span(), tool, other], status="unknown")).versions["h1 / m"]
    assert (report.spans, report.skipped_spans, report.other_model_calls) == (3, 1, 1)
    assert report.statuses == {"unknown": 1}
    assert report.sessions_without_total == 1


def test_an_empty_task_text_is_no_key():
    messages = [{"parts": [{"content": "Question: ?!\n\nmore"}]}]
    assert task_key("browsecompplus", {"gen_ai.input.messages": json.dumps(messages)}) is None


def test_a_clear_message_without_pyarrow(tmp_path, monkeypatch):
    (tmp_path / "0.parquet").write_bytes(b"")
    monkeypatch.setitem(__import__("sys").modules, "pyarrow.parquet", None)
    monkeypatch.setitem(__import__("sys").modules, "pyarrow", None)
    with pytest.raises(ImportError, match="uv sync --extra data"):
        read_exgentic(tmp_path, "appworld")
