import anthropic
import httpx2
import pytest

from foresight.ledger import BudgetExceeded
from foresight.prices import cost_of
from foresight.recorder import (
    CostAboveReservation,
    PaidCallsDisabled,
    Recorder,
    UncertainCost,
    as_conversation_turn,
)

MODEL = "claude-sonnet-5-5"
JOB = {"app_type": "single_turn", "app_version": "original", "job_id": "job-1"}
HIGHEST_COST = cost_of(MODEL, 100 + 10 + 200, 1_000)


def make_request(**changes):
    request = {
        "model": MODEL,
        "max_tokens": 1_000,
        "messages": [{"role": "user", "content": "Hello"}],
    }
    return request | changes


def paid_recorder(ledger, claude, approved_dollars=1):
    return Recorder(
        ledger,
        experiment="test",
        allow_paid_calls=True,
        approved_dollars=approved_dollars,
        client=claude,
    )


def send(recorder, request, **changes):
    """Send one request as the first step of a new job run."""
    return recorder.start_job(**JOB | changes).send(request)


def http_error(error_type, status):
    http_request = httpx2.Request("POST", "https://example.com")
    response = httpx2.Response(status, request=http_request)
    return error_type("Simulated", response=response, body=None)


def statuses(ledger):
    return [row["status"] for row in ledger._db.execute("SELECT status FROM requests ORDER BY id")]


def test_response_and_cost_are_saved(ledger, claude):
    response = send(paid_recorder(ledger, claude), make_request())
    assert response.content[1].text == "Reply"
    assert ledger.amount_used() == cost_of(MODEL, 100, 50)
    assert statuses(ledger) == ["completed"]


def test_same_request_is_paid_for_once(ledger, claude):
    recorder = paid_recorder(ledger, claude)
    first = send(recorder, make_request())
    second = send(recorder, make_request())
    assert claude.requests_sent == 1
    assert first == second


def test_new_run_job_or_step_gets_a_new_response(ledger, claude):
    recorder = paid_recorder(ledger, claude)
    send(recorder, make_request())
    send(recorder, make_request(), run_number=2)
    send(recorder, make_request(), job_id="job-2")
    job = recorder.start_job(**JOB)
    job.send(make_request())  # Step 1 is already saved.
    job.send(make_request())  # Step 2 is new.
    send(recorder, make_request(), app_type="agent")
    assert claude.requests_sent == 5


def test_paid_calls_are_off_by_default(ledger, claude):
    recorder = Recorder(ledger, experiment="test", client=claude)
    with pytest.raises(PaidCallsDisabled):
        send(recorder, make_request())
    assert claude.requests_sent == 0


def test_saved_responses_work_with_paid_calls_off(ledger, claude):
    send(paid_recorder(ledger, claude), make_request())
    response = send(Recorder(ledger, experiment="test"), make_request())
    assert response.content[1].text == "Reply"


def test_paid_calls_need_an_approved_amount(ledger, claude):
    with pytest.raises(ValueError, match="approved_dollars"):
        Recorder(ledger, experiment="test", allow_paid_calls=True, client=claude)


def test_automatic_retries_are_off(ledger, claude):
    paid_recorder(ledger, claude)
    assert claude.max_retries == 0


def test_request_is_not_sent_if_it_could_pass_the_limit(ledger, claude):
    recorder = paid_recorder(ledger, claude, approved_dollars="0.0001")
    with pytest.raises(BudgetExceeded):
        send(recorder, make_request())
    assert claude.requests_sent == 0
    assert ledger.amount_used() == 0


@pytest.mark.parametrize(
    ("error", "status", "amount_used"),
    [
        (http_error(anthropic.BadRequestError, 400), "rejected", 0),
        (http_error(anthropic.RateLimitError, 429), "rejected", 0),
        (http_error(anthropic.APIStatusError, 302), "uncertain", HIGHEST_COST),
        (http_error(anthropic.APIStatusError, 408), "uncertain", HIGHEST_COST),
        (http_error(anthropic.ConflictError, 409), "uncertain", HIGHEST_COST),
        (http_error(anthropic.InternalServerError, 500), "uncertain", HIGHEST_COST),
        (
            anthropic.APITimeoutError(httpx2.Request("POST", "https://example.com")),
            "uncertain",
            HIGHEST_COST,
        ),
        (KeyboardInterrupt(), "reserved", HIGHEST_COST),
    ],
)
def test_failed_requests_are_recorded_safely(ledger, claude, error, status, amount_used):
    claude.error = error
    with pytest.raises(type(error)):
        send(paid_recorder(ledger, claude), make_request())
    assert statuses(ledger) == [status]
    assert ledger.amount_used() == amount_used


def test_failed_request_can_be_tried_again(ledger, claude):
    recorder = paid_recorder(ledger, claude)
    claude.error = http_error(anthropic.RateLimitError, 429)
    with pytest.raises(anthropic.RateLimitError):
        send(recorder, make_request())
    claude.error = None
    send(recorder, make_request())
    assert statuses(ledger) == ["rejected", "completed"]


@pytest.mark.parametrize(
    "extra_usage",
    [
        {"cache_read_input_tokens": 5},
        {"inference_geo": "us"},
        {"speed": "fast"},
        {"service_tier": "priority"},
        {"server_tool_use": {"web_search_requests": 1, "web_fetch_requests": 0}},
    ],
)
def test_unexpected_pricing_keeps_the_full_reservation(ledger, claude, extra_usage):
    claude.usage = claude.usage | extra_usage
    with pytest.raises(UncertainCost):
        send(paid_recorder(ledger, claude), make_request())
    assert statuses(ledger) == ["uncertain"]
    assert ledger.amount_used() == HIGHEST_COST


@pytest.mark.parametrize(
    "changes",
    [
        {"model": "claude-unknown"},
        {"max_tokens": 0},
        {"max_tokens": 16_001},
        {"max_tokens": True},
        {"speed": "fast"},
        {"tools": [{"type": "web_search_20260318", "name": "web_search"}]},
        {"system": [{"type": "text", "text": "Hi", "cache_control": {"type": "ephemeral", "ttl": "1d"}}]},
        {"system": ({"type": "text", "text": "Hi", "cache_control": {"type": "ephemeral", "ttl": "1d"}},)},
    ],
)
def test_requests_that_cannot_be_priced_are_refused(ledger, claude, changes):
    with pytest.raises(ValueError):
        send(paid_recorder(ledger, claude), make_request(**changes))
    assert claude.requests_sent == 0


def test_missing_settings_are_refused(ledger, claude):
    with pytest.raises(ValueError, match="missing"):
        send(paid_recorder(ledger, claude), {"model": MODEL})


def test_zero_built_in_tool_uses_is_normal(ledger, claude):
    claude.usage |= {"server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0}}
    send(paid_recorder(ledger, claude), make_request())
    assert statuses(ledger) == ["completed"]


def test_editing_a_request_after_paying_does_not_mix_costs(ledger, claude):
    recorder = paid_recorder(ledger, claude)
    before = recorder.start_job(**JOB)
    before.send(make_request())
    claude.usage = {"input_tokens": 200, "output_tokens": 70}
    after = recorder.start_job(**JOB)
    after.send(make_request(system="Edited"))
    again = recorder.start_job(**JOB)
    again.send(make_request())
    assert claude.requests_sent == 2
    assert (before.cost, before.input_tokens, before.output_tokens) == (
        cost_of(MODEL, 100, 50), 100, 50,
    )
    assert (after.cost, after.input_tokens, after.output_tokens) == (
        cost_of(MODEL, 200, 70), 200, 70,
    )
    assert again.cost == before.cost


def test_job_run_numbers_its_steps(ledger, claude):
    job = paid_recorder(ledger, claude).start_job(**JOB)
    for _ in range(3):
        job.send(make_request())
    rows = ledger._db.execute("SELECT step, app_version FROM requests ORDER BY id")
    assert [tuple(row) for row in rows] == [(1, "original"), (2, "original"), (3, "original")]


def test_failed_step_keeps_its_number(ledger, claude):
    job = paid_recorder(ledger, claude).start_job(**JOB)
    claude.error = http_error(anthropic.RateLimitError, 429)
    with pytest.raises(anthropic.RateLimitError):
        job.send(make_request())
    claude.error = None
    job.send(make_request())
    assert [row["step"] for row in ledger._db.execute("SELECT step FROM requests")] == [1, 1]
    assert job.finish_reasons == ["end_turn"]


def test_saved_answers_give_the_same_totals_with_paid_calls_off(ledger, claude):
    claude.next_replies = [
        {"usage": {"input_tokens": 100, "output_tokens": 50}},
        {"usage": {"input_tokens": 300, "output_tokens": 20}, "stop_reason": "max_tokens"},
    ]
    fresh = paid_recorder(ledger, claude).start_job(**JOB)
    saved = Recorder(ledger, experiment="other").start_job(**JOB | {"app_version": "changed"})
    for job in (fresh, saved):
        job.send(make_request())
        job.send(make_request(system="Second"))
        assert job.cost == cost_of(MODEL, 100, 50) + cost_of(MODEL, 300, 20)
        assert (job.input_tokens, job.output_tokens) == (400, 70)
        assert job.finish_reasons == ["end_turn", "max_tokens"]
    assert claude.requests_sent == 2
    assert ledger.amount_used() == fresh.cost


def test_paid_calls_must_use_the_main_ledger(ledger):
    with pytest.raises(ValueError, match="main ledger"):
        Recorder(ledger, experiment="test", allow_paid_calls=True, approved_dollars=1)


def test_cost_above_the_reservation_is_saved_and_reported(ledger, claude):
    claude.usage = {"input_tokens": 50_000, "output_tokens": 50}
    with pytest.raises(CostAboveReservation):
        send(paid_recorder(ledger, claude), make_request())
    assert statuses(ledger) == ["completed"]
    assert ledger.amount_used() == cost_of(MODEL, 50_000, 50)


def test_replies_can_be_sent_back_unchanged(ledger, claude):
    claude.content = [
        {"type": "thinking", "thinking": "", "signature": "abc"},
        {"type": "redacted_thinking", "data": "xyz"},
        {"type": "text", "text": "Checking the order."},
        {"type": "tool_use", "id": "tool_1", "name": "find_order", "input": {"number": 4471}},
    ]
    recorder = paid_recorder(ledger, claude)
    job = recorder.start_job(**JOB)
    fresh = job.send(make_request())
    saved = send(recorder, make_request())
    assert as_conversation_turn(fresh) == {"role": "assistant", "content": claude.content}
    assert as_conversation_turn(saved) == as_conversation_turn(fresh)

    messages = [
        *make_request()["messages"],
        as_conversation_turn(saved),
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tool_1"}]},
    ]
    job.send(make_request(messages=messages))
    assert claude.last_request["messages"] == messages


def test_real_client_makes_only_one_attempt(ledger):
    """Uses Anthropic's real library with a simulated network connection."""
    attempts = []

    def respond(request):
        if request.url.path.endswith("count_tokens"):
            return httpx2.Response(200, json={"input_tokens": 100})
        attempts.append(request)
        return httpx2.Response(500, json={"error": {"message": "Simulated"}})

    network = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(respond))
    client = anthropic.Anthropic(
        api_key="not-a-real-key", base_url="https://example.com", http_client=network
    )
    with pytest.raises(anthropic.InternalServerError):
        send(paid_recorder(ledger, client), make_request())
    assert len(attempts) == 1
    assert statuses(ledger) == ["uncertain"]
