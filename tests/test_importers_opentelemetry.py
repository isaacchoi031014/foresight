import pytest

from foresight.importers.opentelemetry import read_spans


def span(span_id, start=1, parent=None, status="OK", **attributes):
    names = {
        "model": "gen_ai.request.model",
        "answered_by": "gen_ai.response.model",
        "operation": "gen_ai.operation.name",
        "tokens_in": "gen_ai.usage.input_tokens",
        "tokens_out": "gen_ai.usage.output_tokens",
    }
    return {
        "span_id": span_id,
        "parent_span_id": parent,
        "start_time": start,
        "status_code": status,
        "attributes": {names.get(key, key): value for key, value in attributes.items()},
    }


def chat(span_id, start=1, **extra):
    settings = {"operation": "chat", "model": "m", "tokens_in": 10, "tokens_out": 2} | extra
    return span(span_id, start, **settings)


def read(*spans):
    return read_spans(list(spans), app="a", version="v", job_id="j")


def test_requests_are_ordered_by_start_time_and_other_spans_skipped():
    result = read(
        span("web", **{"http.method": "GET"}),
        chat("second", 20, answered_by="m-exact", parent="web"),
        chat("first", 10),
        span("tool", operation="execute_tool"),
    )
    assert [(c.call_id, c.model, c.order, c.parent_id) for c in result.trace.calls] == [
        ("first", "m", 1, None),
        ("second", "m-exact", 2, "web"),
    ]
    assert result.problems == ()


def test_requests_without_token_counts_are_reported():
    result = read(
        chat("good"),
        span("no-usage", operation="chat", model="m"),
        span("failed", status="ERROR", model="m"),
        span("half", model="m", tokens_in=4),
        span("nameless", tokens_in=4, tokens_out=1),
    )
    assert len(result.trace.calls) == 1
    assert [(p.span_id, p.reason, p.failed) for p in result.problems] == [
        ("no-usage", "no token usage", False),
        ("failed", "no token usage", True),
        ("half", "no token usage", False),
        ("nameless", "no model name", False),
    ]


def test_a_failed_request_with_token_counts_is_kept():
    result = read(chat("a") | {"status_code": None, "status": {"code": "ERROR"}})
    assert len(result.trace.calls) == 1


def test_embeddings_need_no_output_tokens():
    result = read(span("e", operation="embeddings", model="m", tokens_in=7))
    assert result.trace.calls[0].output_tokens == 0


def test_an_agent_total_is_not_counted_twice():
    total = span("agent", operation="invoke_agent", tokens_in=10, tokens_out=2)
    result = read(total, span("step", parent="agent"), chat("c", parent="step"))
    assert len(result.trace.calls) == 1
    assert result.problems == ()


def test_an_agent_total_without_requests_is_reported():
    result = read(span("agent", operation="invoke_agent", tokens_in=10, tokens_out=2))
    assert result.trace.calls == ()
    assert result.problems[0].reason == "counts more tokens than the requests recorded inside it"


def test_an_agent_total_larger_than_its_requests_is_reported():
    total = span("agent", operation="invoke_agent", tokens_in=1000, tokens_out=2)
    result = read(total, chat("c", parent="agent"))
    assert [problem.span_id for problem in result.problems] == ["agent"]


@pytest.mark.parametrize("outer", [chat("outer"), span("outer", model="m", tokens_in=1, tokens_out=1)])
def test_a_request_inside_a_request_is_an_error(outer):
    with pytest.raises(ValueError, match="counted twice"):
        read(outer, span("middle", parent="outer"), chat("inner", parent="middle"))


def test_bad_records_are_errors():
    with pytest.raises(ValueError, match="span_id appears twice"):
        read(chat("a"), chat("a"))
    with pytest.raises(ValueError, match="no start_time"):
        read(chat("a", start=None))
    with pytest.raises(ValueError, match="whole number"):
        read(chat("a", tokens_in=-1))


def test_zero_input_tokens_on_a_successful_request_count_as_no_token_count():
    spans = [
        {"span_id": "a", "start_time": 1, "attributes": {
            "gen_ai.request.model": "m", "gen_ai.usage.input_tokens": 0,
            "gen_ai.usage.output_tokens": 4}},
        {"span_id": "b", "start_time": 2, "status_code": "ERROR", "attributes": {
            "gen_ai.request.model": "m", "gen_ai.usage.input_tokens": 0,
            "gen_ai.usage.output_tokens": 0}},
    ]  # fmt: skip
    result = read_spans(spans, app="a", version="v", job_id="j")
    assert [(p.span_id, p.reason, p.failed) for p in result.problems] == [
        ("a", "no token usage", False)
    ]
    assert [c.call_id for c in result.trace.calls] == ["b"]  # The failed one stays free.
