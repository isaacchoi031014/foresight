import copy
from dataclasses import replace
from types import SimpleNamespace

import pytest
from conftest import FakeClaude, paid_recorder

from foresight.prices import cost_of
from foresight.recorder import PaidCallsDisabled, Recorder
from test_app import agent, chatbot, pipeline, single_turn
from test_app.estimate import Estimate, EstimateError, TokenCounter, estimate
from test_app.versions import VERSIONS, Version

SONNET = "claude-sonnet-5-5"
ORIGINAL = VERSIONS["original"]
COMBINED = VERSIONS["combined-change"]
CHECK = VERSIONS["answer-check"]
THINKING = {"type": "thinking", "thinking": "", "signature": "abc"}

SINGLE_JOB = single_turn.Job("s-01", "doc", "What?")
PIPELINE_JOB = pipeline.Job("p-01", "doc", "a manager")
CHAT_JOB = chatbot.Job("c-01", "Your lamp broke.", "My lamp broke.", 2)
AGENT_JOB = agent.Job("a-01", "Cancel order MP-1032.")


@pytest.fixture(autouse=True)
def test_documents(monkeypatch, tmp_path):
    for module in (single_turn, pipeline):
        monkeypatch.setattr(module, "read_document", lambda name: "The document.")
    policy = tmp_path / "policy.txt"
    policy.write_text("Lamps have a warranty.", encoding="utf-8")
    monkeypatch.setattr(chatbot, "POLICY_FILE", policy)


class Counter:
    """Stands in for token counting, with a simple rule that can be checked by hand.

    1,000 tokens, plus 100 for a system prompt that was made longer, plus 10 for
    each message, plus 7 for each thinking block.
    """

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        assert "max_tokens" not in request
        self.requests.append(copy.deepcopy(request))
        return tokens(
            len(request["messages"]),
            long="guide" in request.get("system", ""),
            thinking=sum(
                block["type"] == "thinking"
                for message in request["messages"]
                if isinstance(message["content"], list)
                for block in message["content"]
            ),
        )


def tokens(messages, long=False, thinking=0):
    return 1000 + 100 * long + 10 * messages + 7 * thinking


def reply(text, output, stop_reason="end_turn", content=None, input_tokens=100):
    return {
        "content": content or [THINKING, {"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "usage": {"input_tokens": input_tokens, "output_tokens": output},
    }


def record(app, job, ledger, replies):
    """Record a job on the original, then return a recorder that cannot pay."""
    claude = FakeClaude()
    claude.next_replies = list(replies)
    app.run(job, version=ORIGINAL, recorder=paid_recorder(ledger, claude))
    assert not claude.next_replies
    return Recorder(ledger, experiment="estimate")


def test_job_run_keeps_a_copy_of_each_exchange(ledger, claude):
    claude.next_replies = [reply("One", 11), reply("Two", 22)]
    job_run = paid_recorder(ledger, claude).start_job(app_type="a", app_version="v", job_id="j")
    request = {"model": SONNET, "max_tokens": 10, "messages": [{"role": "user", "content": "Hi"}]}
    job_run.send(request)
    request["messages"].append({"role": "user", "content": "More"})
    job_run.send(request)

    first, second = job_run.exchanges
    assert first.request["messages"] == [{"role": "user", "content": "Hi"}]
    assert len(second.request["messages"]) == 2
    assert (first.input_tokens, first.output_tokens) == (100, 11)
    assert first.cost == cost_of(SONNET, 100, 11)
    assert second.response.content[1].text == "Two"


@pytest.mark.parametrize("version", [ORIGINAL, VERSIONS["sonnet-5-6"], CHECK])
def test_unrecorded_job_cannot_be_estimated(ledger, version):
    recorder = Recorder(ledger, experiment="estimate")
    with pytest.raises(PaidCallsDisabled):
        estimate(single_turn, SINGLE_JOB, version, recorder, Counter())


def test_original_version_is_its_own_cost(ledger):
    recorder = record(single_turn, SINGLE_JOB, ledger, [reply("A", 50, input_tokens=300)])
    counter = Counter()
    result = estimate(single_turn, SINGLE_JOB, ORIGINAL, recorder, counter)
    assert result == Estimate(cost_of(SONNET, 300, 50), unchanged=True)
    assert counter.requests == []


def test_identical_requests_need_no_counting(ledger):
    recorder = record(single_turn, SINGLE_JOB, ledger, [reply("A", 50, input_tokens=300)])
    counter = Counter()
    version = Version("same")
    result = estimate(single_turn, SINGLE_JOB, version, recorder, counter)
    assert result == Estimate(cost_of(SONNET, 300, 50), unchanged=True)
    assert counter.requests == []


def test_model_change_counts_and_uses_the_new_price(ledger):
    recorder = record(single_turn, SINGLE_JOB, ledger, [reply("A", 50)])
    counter = Counter()
    result = estimate(single_turn, SINGLE_JOB, VERSIONS["opus-5-6"], recorder, counter)
    assert result == Estimate(cost_of("claude-opus-5-6", tokens(1), 50), unchanged=False)
    assert len(counter.requests) == 1


def test_added_check_has_the_recorded_answer_length(ledger):
    recorder = record(single_turn, SINGLE_JOB, ledger, [reply("A", 50, input_tokens=300)])
    counter = Counter()
    result = estimate(single_turn, SINGLE_JOB, CHECK, recorder, counter)
    # The first request is reused. The check has three messages and one thinking
    # block, and keeps the original settings, so it is counted directly.
    check = cost_of(SONNET, tokens(3, thinking=1), 50)
    assert result == Estimate(cost_of(SONNET, 300, 50) + check, unchanged=False)
    [counted] = counter.requests
    assert counted["messages"][-1]["content"] == single_turn.CHECK_PROMPT
    assert counted["messages"][1]["content"][0] == THINKING


def test_thinking_is_counted_under_the_original_settings(ledger):
    recorder = record(single_turn, SINGLE_JOB, ledger, [reply("A", 50)])
    counter = Counter()
    result = estimate(single_turn, SINGLE_JOB, COMBINED, recorder, counter)

    model = COMBINED.model
    first = tokens(1, long=True)
    # Without thinking on the new settings, plus the thinking block's 7 tokens.
    check = tokens(3, long=True) + tokens(3, thinking=1) - tokens(3)
    assert check == tokens(3, long=True, thinking=1)
    assert result.cost == cost_of(model, first, 50) + cost_of(model, check, 50)

    _, with_thinking, without_thinking, changed = counter.requests
    assert with_thinking["model"] == without_thinking["model"] == SONNET
    assert "guide" not in with_thinking["system"]
    assert with_thinking["messages"][1]["content"][0] == THINKING
    assert without_thinking["messages"] == changed["messages"]
    assert THINKING not in changed["messages"][1]["content"]
    assert changed["model"] == model and "guide" in changed["system"]


def test_cut_off_answer_gets_no_check(ledger):
    cut = reply("A", 4000, stop_reason="max_tokens")
    recorder = record(single_turn, SINGLE_JOB, ledger, [cut])
    result = estimate(single_turn, SINGLE_JOB, CHECK, recorder, Counter())
    assert result == Estimate(cost_of(SONNET, 100, 4000), unchanged=True)


@pytest.mark.parametrize("version", [CHECK, COMBINED])
@pytest.mark.parametrize(
    ("app", "job", "replies"),
    [
        (single_turn, SINGLE_JOB, [reply("", 9)]),
        (single_turn, SINGLE_JOB, [reply("No", 9, stop_reason="refusal")]),
        (pipeline, PIPELINE_JOB, [reply("", 9)]),
        (pipeline, PIPELINE_JOB, [reply("Notes", 9), reply("Fa", 9, stop_reason="max_tokens")]),
        (pipeline, PIPELINE_JOB, [reply("Notes", 9), reply("Facts", 9), reply("", 9)]),
        (chatbot, CHAT_JOB, [reply("", 9)]),
        (chatbot, CHAT_JOB, [reply("Hello", 9), reply("", 9)]),  # The customer is silent.
        (agent, AGENT_JOB, [reply("", 9)]),
    ],
)
def test_jobs_that_ended_early_can_be_estimated(ledger, app, job, replies, version):
    # The chatbot asks for its last recorded reply only when it is needed.
    recorder = record(app, job, ledger, replies)
    result = estimate(app, job, version, recorder, Counter())
    assert result.cost > 0
    # Only the chatbot's "Hello" and nothing else here is worth checking.
    checked = app is chatbot and len(replies) == 2
    assert result.unchanged == (version is CHECK and not checked)


@pytest.mark.parametrize(("calls", "checked"), [(18, True), (19, False)])
def test_agent_near_its_request_limit(ledger, calls, checked):
    replies = agent_replies()
    recorder = record(agent, AGENT_JOB, ledger, [replies[0]] * calls + [replies[1]])
    result = estimate(agent, AGENT_JOB, CHECK, recorder, Counter())
    assert result.unchanged != checked


def test_recorder_that_could_pay_is_refused(ledger, claude):
    with pytest.raises(ValueError, match="must not allow paid calls"):
        estimate(single_turn, SINGLE_JOB, CHECK, paid_recorder(ledger, claude), Counter())
    assert claude.requests_sent == 0


def test_pipeline_keeps_each_step_and_checks_the_last(ledger):
    replies = [reply("Notes", 10), reply("Facts", 20), reply("Report", 30)]
    recorder = record(pipeline, PIPELINE_JOB, ledger, replies)
    counter = Counter()
    result = estimate(pipeline, PIPELINE_JOB, COMBINED, recorder, counter)
    # Each step reads the recorded text of the step before it.
    assert "Notes" in counter.requests[1]["messages"][0]["content"]
    assert "Facts" in counter.requests[2]["messages"][0]["content"]
    model = COMBINED.model
    steps = sum(cost_of(model, tokens(1, long=True), output) for output in (10, 20, 30))
    check = cost_of(model, tokens(3, long=True, thinking=1), 30)
    assert result.cost == steps + check


def chat_replies():
    # The bot, then the AI customer, then the bot again.
    return [reply("Hello", 10), reply("In May.", 99), reply("Covered", 20)]


def test_chatbot_checks_every_reply_and_leaves_out_the_customer(ledger):
    recorder = record(chatbot, CHAT_JOB, ledger, chat_replies())
    counter = Counter()
    result = estimate(chatbot, CHAT_JOB, COMBINED, recorder, counter)
    model = COMBINED.model
    expected = 0
    for messages, output in ((1, 10), (3, 20)):
        expected += cost_of(model, tokens(messages, long=True), output)
        expected += cost_of(model, tokens(messages + 2, long=True, thinking=1), output)
    assert result == Estimate(expected, unchanged=False)
    # The history holds the original replies, and no customer request is counted.
    assert all("playing a customer" not in request["system"] for request in counter.requests)
    assert counter.requests[-1]["messages"][1] == {"role": "assistant", "content": "Hello"}


def agent_replies():
    call = {"type": "tool_use", "id": "t1", "name": "cancel_order", "input": {"order_id": "MP-1032"}}
    return [
        reply("", 30, stop_reason="tool_use", content=[THINKING, call], input_tokens=500),
        reply("Cancelled.", 40, input_tokens=600),
    ]


def test_agent_replays_tool_calls(ledger):
    recorder = record(agent, AGENT_JOB, ledger, agent_replies())
    counter = Counter()
    result = estimate(agent, AGENT_JOB, VERSIONS["sonnet-5-6"], recorder, counter)
    model = "claude-sonnet-5-6"
    first = cost_of(model, tokens(1), 30)
    second = cost_of(model, tokens(3, thinking=1), 40)
    assert result == Estimate(first + second, unchanged=False)
    # The first request holds no thinking. The second is counted in three parts.
    assert [request["model"] for request in counter.requests] == [model, SONNET, SONNET, model]
    tool_result = counter.requests[-1]["messages"][-1]["content"][0]
    assert tool_result["tool_use_id"] == "t1"
    assert all("tools" in request for request in counter.requests)


def test_agent_check_reuses_earlier_requests(ledger):
    recorder = record(agent, AGENT_JOB, ledger, agent_replies())
    result = estimate(agent, AGENT_JOB, CHECK, recorder, Counter())
    reused = cost_of(SONNET, 500, 30) + cost_of(SONNET, 600, 40)
    check = cost_of(SONNET, tokens(5, thinking=2), 40)
    assert result == Estimate(reused + check, unchanged=False)


def test_message_with_only_thinking_is_refused(ledger):
    replies = agent_replies()
    replies[0]["content"] = [THINKING]
    replies[0]["stop_reason"] = "tool_use"
    replies[1]["usage"] = {"input_tokens": 1, "output_tokens": 1}
    recorder = record(agent, AGENT_JOB, ledger, replies)
    with pytest.raises(EstimateError, match="only thinking"):
        estimate(agent, AGENT_JOB, VERSIONS["sonnet-5-6"], recorder, Counter())


class FakeApp:
    """An application that sends one request more or less than on the original."""

    APP_TYPE = "fake"
    CHECK_PROMPT = "Check."

    def __init__(self, original, changed):
        self.steps = {"original": original, "changed": changed}

    def run(self, job, *, version, recorder):
        job_run = recorder.start_job(app_type=self.APP_TYPE, app_version=version.name, job_id=job)
        for text in self.steps["original" if version.name == "original" else "changed"]:
            job_run.send(
                {"model": SONNET, "max_tokens": 10, "messages": [{"role": "user", "content": text}]}
            )
        return "", job_run


@pytest.mark.parametrize(
    ("original", "changed", "message"),
    [
        (["a"], ["a", "b"], "more requests"),
        (["a", "b"], ["a"], "did not use 1"),
        (["a"], ["Check.", "a"], "before any answer"),
    ],
)
def test_requests_that_do_not_fit_the_recording(ledger, claude, original, changed, message):
    app = FakeApp(original, changed)
    app.run("job", version=ORIGINAL, recorder=paid_recorder(ledger, claude))
    recorder = Recorder(ledger, experiment="estimate")
    with pytest.raises(EstimateError, match=message):
        estimate(app, "job", Version("changed"), recorder, Counter())


class CountingClient:
    def __init__(self):
        self.messages = self
        self.calls = 0

    def count_tokens(self, **request):
        self.calls += 1
        self.last_request = request
        return SimpleNamespace(input_tokens=123)


def test_token_counts_are_remembered(tmp_path):
    client = CountingClient()
    path = tmp_path / "new" / "counts.db"
    counter = TokenCounter(path, client)
    assert counter({"model": "m", "messages": [1]}) == 123
    assert counter({"messages": [1], "model": "m"}) == 123  # Key order does not matter.
    assert client.calls == 1
    request = {"model": "other", "messages": [1], "system": "s", "tools": [], "output_config": {}}
    counter(request)
    assert client.last_request == request
    assert client.calls == 2
    counter.close()
    reopened = TokenCounter(path, client)
    assert reopened({"model": "m", "messages": [1]}) == 123
    assert client.calls == 2
    reopened.close()


def test_saved_counts_need_no_client(tmp_path, monkeypatch):
    path = tmp_path / "counts.db"
    first = TokenCounter(path, CountingClient())
    first({"model": "m"})
    first.close()

    def no_client():
        raise AssertionError("No client should be created.")

    monkeypatch.setattr("anthropic.Anthropic", no_client)
    second = TokenCounter(path)
    assert second({"model": "m"}) == 123
    second.close()


@pytest.mark.parametrize(
    ("app", "job", "replies"),
    [(chatbot, CHAT_JOB, chat_replies()), (agent, AGENT_JOB, agent_replies())],
)
def test_original_is_established_as_unchanged_by_running_it(
    ledger, monkeypatch, app, job, replies
):
    recorder = record(app, job, ledger, replies)
    counter = Counter()
    result = estimate(app, job, ORIGINAL, recorder, counter)
    assert result.unchanged and counter.requests == []
    # An original whose request no longer matches its recording is noticed.
    real = app.run

    def altered(job, *, version, recorder, run_number=1):
        if version.name.startswith("estimate"):
            version = replace(version, extra_instructions="A long guide.")
        return real(job, version=version, recorder=recorder, run_number=run_number)

    monkeypatch.setattr(app, "run", altered)
    assert not estimate(app, job, ORIGINAL, recorder, counter).unchanged
