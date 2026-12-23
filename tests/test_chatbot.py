import anthropic
import httpx2
import pytest
from conftest import paid_recorder, run_command

from foresight.prices import cost_of, format_dollars
from foresight.recorder import Recorder
from test_app import chatbot
from test_app.common import INCOMPLETE
from test_app.versions import VERSIONS

SONNET = "claude-sonnet-5-5"
ORIGINAL = VERSIONS["original"]
STEP_COST = cost_of(SONNET, 100, 50)
JOB = chatbot.Job("test-01", "Your lamp broke.", "My lamp broke.", 3)
SYSTEM = (
    "You are the shop's support assistant. Use only the shop's policy below.\n\n"
    "<policy>\nLamps have a 1-year warranty.\n</policy> Be concise."
)


@pytest.fixture(autouse=True)
def test_data(monkeypatch, request, tmp_path):
    """Use a job and policy defined here, except in the test of the real files."""
    if "real_job_file" not in request.node.name:
        policy = tmp_path / "policy.txt"
        policy.write_text("Lamps have a 1-year warranty.\n", encoding="utf-8")
        monkeypatch.setattr(chatbot, "POLICY_FILE", policy)
        monkeypatch.setattr(chatbot, "load_jobs", lambda: [JOB])


def text_reply(text, stop_reason="end_turn"):
    return {"content": [{"type": "text", "text": text}], "stop_reason": stop_reason}


def original_replies():
    """Replies in the order a first run of the original asks for them."""
    # Recording: bot, customer, bot, customer. Then the run needs only the third bot reply.
    texts = ["When did you buy it?", "In May.", "It is covered.", "What now?", "Send photos."]
    return [text_reply(text) for text in texts]


def run_job(ledger, claude, version=ORIGINAL, job=JOB, run_number=1):
    return chatbot.run(
        job, version=version, recorder=paid_recorder(ledger, claude), run_number=run_number
    )


def record_original(ledger, claude):
    claude.next_replies = original_replies()
    result = run_job(ledger, claude)
    claude.requests.clear()
    return result


def bot_request(*turns, model=SONNET, system=SYSTEM):
    """A bot request. The turns alternate between customer and bot."""
    return {
        "model": model,
        "max_tokens": 4000,
        "output_config": {"effort": "low"},
        "system": system,
        "messages": [
            {"role": "assistant" if number % 2 else "user", "content": text}
            for number, text in enumerate(turns)
        ],
    }


def rows(ledger, columns="app_type, app_version, step, run_number"):
    query = f"SELECT {columns} FROM requests ORDER BY id"
    return [tuple(row) for row in ledger._db.execute(query)]


def test_exact_bot_and_customer_requests(ledger, claude):
    claude.next_replies = original_replies()
    transcript, _ = run_job(ledger, claude)
    assert len(claude.requests) == 5
    assert claude.requests[0] == bot_request("My lamp broke.")
    assert claude.requests[1] == {
        "model": SONNET,
        "max_tokens": 1000,
        "output_config": {"effort": "low"},
        "system": (
            "You are playing a customer who is chatting with a shop's support assistant. "
            "Your situation: Your lamp broke.\n\n"
            "Reply only with your next message to the assistant. Stay in character, keep it "
            "short and natural, and reveal details only when they are relevant. If your problem is solved, "
            "ask a related question that fits your situation."
        ),
        "messages": [
            {
                "role": "user",
                "content": (
                    "<transcript>\nCustomer: My lamp broke.\n\n"
                    "Assistant: When did you buy it?\n</transcript>\n\nWrite your next message."
                ),
            }
        ],
    }
    assert claude.requests[2] == bot_request("My lamp broke.", "When did you buy it?", "In May.")
    assert transcript == (
        "Customer: My lamp broke.\nAssistant: When did you buy it?\n"
        "Customer: In May.\nAssistant: It is covered.\n"
        "Customer: What now?\nAssistant: Send photos."
    )


def test_original_pays_for_each_request_once(ledger, claude):
    _, job_run = record_original(ledger, claude)
    assert claude.requests_sent == 5
    assert ledger.amount_used() == 5 * STEP_COST
    assert rows(ledger) == [
        ("chatbot", "original", 1, 1),
        ("chatbot_customer", "original", 1, 1),
        ("chatbot", "original", 2, 1),
        ("chatbot_customer", "original", 2, 1),
        ("chatbot", "original", 3, 1),
    ]
    # The job's cost leaves out the customer.
    assert job_run.cost == 3 * STEP_COST
    assert (job_run.input_tokens, job_run.output_tokens) == (300, 150)
    assert job_run.notes == []
    recorder = paid_recorder(ledger, claude)
    assert chatbot.customer_messages(JOB, recorder) == ["My lamp broke.", "In May.", "What now?"]
    assert claude.requests_sent == 5


def test_changed_version_pays_only_for_its_own_replies(ledger, claude):
    record_original(ledger, claude)
    claude.next_replies = [text_reply(text) for text in ["A?", "B", "C"]]
    version = VERSIONS["sonnet-5-6"]
    _, job_run = run_job(ledger, claude, version)
    model = version.model
    assert claude.requests == [
        bot_request("My lamp broke.", model=model),
        bot_request("My lamp broke.", "A?", "In May.", model=model),
        bot_request("My lamp broke.", "A?", "In May.", "B", "What now?", model=model),
    ]
    assert job_run.cost == 3 * cost_of(model, 100, 50)
    assert ledger.amount_used() == 5 * STEP_COST + job_run.cost
    assert job_run.notes == []


@pytest.mark.parametrize(
    ("name", "new_requests"),
    # answer-check reuses the original's first draft. The checked text differs, so the
    # history changes and every later request is new.
    [("answer-check", 5), ("combined-change", 6)],
)
def test_checked_replies(ledger, claude, name, new_requests):
    record_original(ledger, claude)
    draft = {
        "content": [
            {"type": "thinking", "thinking": "", "signature": "abc"},
            {"type": "text", "text": "Draft"},
        ]
    }
    checked = [text_reply(f"Checked {turn}") for turn in (1, 2, 3)]
    claude.next_replies = [draft, checked[0], draft, checked[1], draft, checked[2]]
    if name == "answer-check":
        del claude.next_replies[0]  # The first draft is the original's saved reply.
    version = VERSIONS[name]
    transcript, job_run = run_job(ledger, claude, version)

    assert len(claude.requests) == new_requests
    assert job_run.finish_reasons == ["end_turn"] * 6
    assert "Draft" not in transcript
    last_check = claude.requests[-1]["messages"]
    assert last_check[:5] == [
        {"role": "user", "content": "My lamp broke."},
        {"role": "assistant", "content": "Checked 1"},
        {"role": "user", "content": "In May."},
        {"role": "assistant", "content": "Checked 2"},
        {"role": "user", "content": "What now?"},
    ]
    # Only the reply being checked keeps its thinking.
    assert last_check[5:] == [
        {"role": "assistant", "content": draft["content"]},
        {"role": "user", "content": chatbot.CHECK_PROMPT},
    ]
    assert claude.requests[-2]["messages"] == last_check[:5]
    if name == "combined-change":
        assert job_run.cost == 6 * cost_of(version.model, 100, 50)
    else:
        assert job_run.cost == 6 * STEP_COST


def test_new_run_number_replays_the_same_customer(ledger, claude):
    record_original(ledger, claude)
    claude.next_replies = [text_reply(text) for text in ["New?", "Other", "Last"]]
    _, job_run = run_job(ledger, claude, run_number=2)
    assert [request["messages"][-1]["content"] for request in claude.requests] == [
        "My lamp broke.",
        "In May.",
        "What now?",
    ]
    assert claude.requests[1]["messages"][1]["content"] == "New?"
    assert rows(ledger, "app_type, run_number")[5:] == [("chatbot", 2)] * 3
    assert job_run.cost == 3 * STEP_COST
    assert job_run.notes == []


@pytest.mark.parametrize(
    ("texts", "notes"),
    [
        # The original's first two replies are "When did you buy it?" and "It is covered."
        (["Sure?", "Fine", "Bye?"], []),
        (["Sure", "Fine", "Bye"], ["possible drift in 1 of 2 replies"]),
        (["Sure", "Why?", "Bye"], ["possible drift in 2 of 2 replies"]),
    ],
)
def test_drift_is_counted_and_does_not_flag_the_job(ledger, claude, capsys, texts, notes):
    record_original(ledger, claude)
    claude.next_replies = [text_reply(text) for text in texts]
    assert run_command(ledger, claude, "--app", "chatbot", version="sonnet-5-6") == 0
    output = capsys.readouterr().out
    for note in notes:
        assert note in output
    assert ("drift" in output) == bool(notes)
    assert "Flagged jobs: 0" in output


@pytest.mark.parametrize(
    "bad",
    [
        text_reply("Partly", "max_tokens"),
        text_reply("No", "refusal"),
        text_reply(""),
        text_reply(" \n"),
        {"content": []},
    ],
)
@pytest.mark.parametrize("failing_request", [1, 2, 3, 4])
def test_incomplete_recording_is_flagged(ledger, claude, capsys, bad, failing_request):
    # Requests 1 and 3 are the bot's; 2 and 4 are the customer's.
    claude.next_replies = original_replies()[: failing_request - 1] + [bad]
    command = ("--app", "chatbot")
    assert run_command(ledger, claude, *command) == 0
    output = capsys.readouterr().out
    assert INCOMPLETE in output
    assert "Flagged jobs: 1" in output
    # Nothing is asked after the failure: run() only replays saved replies.
    assert claude.requests_sent == failing_request
    messages = chatbot.customer_messages(JOB, paid_recorder(ledger, claude))
    assert messages == ["My lamp broke.", "In May."][: (failing_request + 1) // 2]


@pytest.mark.parametrize("bad", [text_reply("Partly", "max_tokens"), text_reply("")])
@pytest.mark.parametrize("turn", [1, 2, 3])
@pytest.mark.parametrize("name", ["sonnet-5-6", "answer-check"])
def test_incomplete_replay_stops_and_is_flagged(ledger, claude, capsys, bad, turn, name):
    record_original(ledger, claude)
    sent = claude.requests_sent
    version = VERSIONS[name]
    # Make the failing request the bot's reply in this turn, or its check.
    # answer-check reuses the original's first draft, then has two new requests a turn.
    before = 2 * turn - 2 if name == "answer-check" else turn - 1
    good = [text_reply(f"Text {number}?") for number in range(before)]
    claude.next_replies = [*good, bad]
    transcript, job_run = run_job(ledger, claude, version)
    assert claude.requests_sent == sent + len(good) + 1
    assert INCOMPLETE in job_run.notes
    assert transcript.count("Customer:") == turn


def test_empty_draft_is_not_checked(ledger, claude):
    job = chatbot.Job("test-01", "Your lamp broke.", "My lamp broke.", 1)
    claude.next_replies = [text_reply("")]
    _, job_run = run_job(ledger, claude, VERSIONS["answer-check"], job)
    assert claude.requests_sent == 1
    assert job_run.notes == [INCOMPLETE]


def test_one_turn_job_makes_no_customer_request(ledger, claude):
    job = chatbot.Job("test-01", "Your lamp broke.", "My lamp broke.", 1)
    _, job_run = run_job(ledger, claude, job=job)
    assert claude.requests == [bot_request("My lamp broke.")]
    assert rows(ledger, "app_type") == [("chatbot",)]
    assert job_run.notes == []


def test_rerun_without_paid_calls_costs_nothing(ledger, claude, capsys):
    claude.next_replies = original_replies()
    command = ("--app", "chatbot")
    assert run_command(ledger, claude, *command) == 0
    first = capsys.readouterr().out
    assert run_command(ledger, claude, *command, paid=False) == 0
    second = capsys.readouterr().out
    assert claude.requests_sent == 5
    assert ledger.amount_used() == 5 * STEP_COST
    assert "Spent or held by this command: $0.0000" in second
    assert f"cost {format_dollars(3 * STEP_COST)}" in first
    assert f"cost {format_dollars(3 * STEP_COST)}" in second
    assert "Situation: Your lamp broke.\nCustomer: My lamp broke." in second
    # The same holds for the function on its own.
    recorder = Recorder(ledger, experiment="test")
    assert chatbot.customer_messages(JOB, recorder) == ["My lamp broke.", "In May.", "What now?"]


@pytest.mark.parametrize("failing_request", [2, 3, 4, 5])
def test_resuming_pays_only_for_the_missing_requests(
    ledger, claude, monkeypatch, failing_request
):
    create = claude.create

    def fail(**request):
        if claude.requests_sent == failing_request - 1:
            claude.error = anthropic.APITimeoutError(
                httpx2.Request("POST", "https://example.com")
            )
        return create(**request)

    monkeypatch.setattr(claude, "create", fail)
    claude.next_replies = original_replies()[: failing_request - 1]
    command = ("--app", "chatbot")
    assert run_command(ledger, claude, *command) == 1
    used_before = ledger.amount_used()

    monkeypatch.setattr(claude, "create", create)
    claude.error = None
    claude.requests.clear()
    claude.next_replies = original_replies()[failing_request - 1 :]
    assert run_command(ledger, claude, *command) == 0
    assert len(claude.requests) == 6 - failing_request
    assert ledger.amount_used() == used_before + (6 - failing_request) * STEP_COST


def test_real_job_file():
    jobs = chatbot.load_jobs()
    assert len(jobs) == 25
    assert len({job.job_id for job in jobs}) == len(jobs)
    for job in jobs:
        assert job.job_id.startswith("chatbot-")
        assert job.situation.strip()
        assert job.opening.strip()
        assert type(job.turns) is int and 1 <= job.turns <= 12
    assert chatbot.POLICY_FILE.read_text(encoding="utf-8").strip()


def test_fresh_gets_new_replies_to_the_same_customer_messages(ledger, claude):
    record_original(ledger, claude)
    assert run_command(ledger, claude, "--app", "chatbot", "--fresh") == 0
    # Three bot replies, and no new customer messages.
    assert len(claude.requests) == 3
    assert claude.requests[-1] == bot_request("My lamp broke.", "Reply", "In May.", "Reply", "What now?")
    assert rows(ledger, "app_type, run_number")[-3:] == [("chatbot", 2)] * 3


def test_empty_check_adds_the_note_once(ledger, claude):
    record_original(ledger, claude)
    claude.next_replies = [text_reply("")]
    _, job_run = run_job(ledger, claude, VERSIONS["answer-check"])
    assert job_run.notes == [INCOMPLETE]
