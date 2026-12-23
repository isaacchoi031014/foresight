import pytest
from conftest import paid_recorder, run_command

from foresight.prices import cost_of, format_dollars
from foresight.recorder import Recorder
from test_app import agent
from test_app.common import INCOMPLETE
from test_app.shop import TOOLS, Shop
from test_app.versions import VERSIONS

SONNET = "claude-sonnet-5-5"
ORIGINAL = VERSIONS["original"]
STEP_COST = cost_of(SONNET, 100, 50)
JOB = agent.Job("test-01", "Cancel order MP-1032.")
SYSTEM = (
    "You are an assistant for the staff of Maple & Pine, an online shop. The user is a shop "
    "employee who gives you one task. Complete it with the tools. Take only the actions the "
    "task asks for. You cannot ask follow-up questions. Finish by reporting what you did and "
    "what you found. Today is Tuesday, 2026-12-15, and the time is 12:00 Eastern. Be concise."
)
THINKING = {"type": "thinking", "thinking": "", "signature": "abc"}


@pytest.fixture(autouse=True)
def test_jobs(monkeypatch, request):
    """Use a job defined here, except in the test of the real job file."""
    if "real_job_file" not in request.node.name:
        monkeypatch.setattr(agent, "load_jobs", lambda: [JOB])


def call(tool_id, name, **tool_input):
    return {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}


def tool_reply(*calls, stop_reason="tool_use"):
    return {"content": [THINKING, *calls], "stop_reason": stop_reason}


def text_reply(text, stop_reason="end_turn"):
    return {"content": [{"type": "text", "text": text}], "stop_reason": stop_reason}


CANCEL = call("toolu_1", "cancel_order", order_id="MP-1032")
LOOK = call("toolu_2", "get_order", order_id="MP-9999")


def result(tool_id, name, is_error=False, **tool_input):
    """The tool result expected from a fresh shop."""
    content, failed = Shop().use(name, tool_input)
    assert failed == is_error
    block = {"type": "tool_result", "tool_use_id": tool_id, "content": content}
    return block | {"is_error": True} if is_error else block


def run_job(ledger, claude, version=ORIGINAL, run_number=1):
    return agent.run(
        JOB, version=version, recorder=paid_recorder(ledger, claude), run_number=run_number
    )


def base_request(version=ORIGINAL):
    system = f"{SYSTEM.removesuffix(' Be concise.')} {version.answer_style}"
    if version.extra_instructions:
        system += f"\n\n{version.extra_instructions}"
    return {
        "model": version.model,
        "max_tokens": 4000,
        "output_config": {"effort": "low"},
        "system": system,
        "messages": [{"role": "user", "content": JOB.task}],
        "tools": TOOLS,
    }


def test_exact_requests_with_several_tools_and_an_error(ledger, claude):
    first = tool_reply(CANCEL, LOOK)
    claude.next_replies = [first, text_reply("Done")]
    transcript, job_run = run_job(ledger, claude)

    assert claude.requests[0] == base_request()
    assert claude.requests[1] == base_request() | {
        "messages": [
            {"role": "user", "content": JOB.task},
            # Unchanged, thinking included.
            {"role": "assistant", "content": first["content"]},
            {
                "role": "user",
                "content": [
                    result("toolu_1", "cancel_order", order_id="MP-1032"),
                    result("toolu_2", "get_order", is_error=True, order_id="MP-9999"),
                ],
            },
        ]
    }
    assert transcript == (
        'Tool: cancel_order {"order_id": "MP-1032"}\n'
        'Tool: get_order {"order_id": "MP-9999"} (failed)\n'
        "Reply: Done"
    )
    assert job_run.finish_reasons == ["tool_use", "end_turn"]
    assert job_run.cost == 2 * STEP_COST == ledger.amount_used()
    assert (job_run.input_tokens, job_run.output_tokens) == (200, 100)
    assert job_run.notes == []


def test_history_only_grows(ledger, claude):
    claude.next_replies = [tool_reply(LOOK), tool_reply(CANCEL), text_reply("Done")]
    run_job(ledger, claude)
    for before, after in zip(claude.requests, claude.requests[1:]):
        assert after["messages"][: len(before["messages"])] == before["messages"]
        assert len(after["messages"]) == len(before["messages"]) + 2
        assert after["tools"] == TOOLS


def test_each_run_gets_a_fresh_shop(ledger, claude):
    for run_number in (1, 2):
        claude.next_replies = [tool_reply(CANCEL), text_reply("Done")]
        transcript, _ = run_job(ledger, claude, run_number=run_number)
        assert "(failed)" not in transcript
    assert claude.requests[1] == claude.requests[3]


@pytest.mark.parametrize(
    "name",
    ["sonnet-5-6", "opus-5-6", "long-instructions", "detailed-answers", "combined-change"],
)
def test_version_settings_apply_to_every_request(ledger, claude, name):
    version = VERSIONS[name]
    claude.next_replies = [tool_reply(LOOK), text_reply("Done"), text_reply("Checked")]
    _, job_run = run_job(ledger, claude, version)
    assert len(claude.requests) == 2 + version.check_answer
    base = base_request(version)
    for request in claude.requests:
        assert request | {"messages": None} == base | {"messages": None}
    assert job_run.cost == len(claude.requests) * cost_of(version.model, 100, 50)


def test_answer_check_reuses_the_original_and_may_use_tools(ledger, claude):
    claude.next_replies = [tool_reply(CANCEL), text_reply("Draft")]
    run_job(ledger, claude)
    draft_request = claude.last_request
    claude.requests.clear()
    claude.next_replies = [tool_reply(LOOK), text_reply("Checked")]
    transcript, job_run = run_job(ledger, claude, VERSIONS["answer-check"])

    checking = [
        *draft_request["messages"],
        {"role": "assistant", "content": [{"type": "text", "text": "Draft"}]},
        {"role": "user", "content": agent.CHECK_PROMPT},
    ]
    assert claude.requests[0] == draft_request | {"messages": checking}
    assert claude.requests[1]["messages"] == [
        *checking,
        {"role": "assistant", "content": tool_reply(LOOK)["content"]},
        {
            "role": "user",
            "content": [result("toolu_2", "get_order", is_error=True, order_id="MP-9999")],
        },
    ]
    assert len(claude.requests) == 2
    assert transcript.endswith("(failed)\nReply: Checked")
    assert "Draft" not in transcript
    assert job_run.cost == 4 * STEP_COST == ledger.amount_used()


@pytest.mark.parametrize(
    ("stop_reason", "flag"), [("max_tokens", "CUT OFF"), ("refusal", "REFUSED")]
)
@pytest.mark.parametrize("name", ["original", "answer-check"])
def test_tools_in_a_cut_off_or_refused_reply_are_not_run(
    ledger, claude, capsys, monkeypatch, name, stop_reason, flag
):
    used = []
    real_use = Shop.use
    monkeypatch.setattr(Shop, "use", lambda self, *a: used.append(a) or real_use(self, *a))
    claude.next_replies = [tool_reply(LOOK), tool_reply(CANCEL, stop_reason=stop_reason)]
    assert run_command(ledger, claude, "--app", "agent", version=name) == 0
    output = capsys.readouterr().out
    assert claude.requests_sent == 2
    assert [tool for tool, _ in used] == ["get_order"]
    assert flag in output
    assert INCOMPLETE in output
    assert "Flagged jobs: 1" in output


@pytest.mark.parametrize("name", ["original", "answer-check"])
def test_limit_stops_without_running_more_tools(ledger, claude, capsys, name):
    claude.stop_reason = "tool_use"
    claude.content = [THINKING, LOOK]
    assert run_command(ledger, claude, "--app", "agent", version=name) == 0
    output = capsys.readouterr().out
    assert claude.requests_sent == agent.MAX_REQUESTS == 20
    assert output.count("Tool: get_order") == 19
    assert INCOMPLETE in output
    assert "Flagged jobs: 1" in output
    assert f"cost {format_dollars(20 * STEP_COST)}" in output


@pytest.mark.parametrize(
    ("original_requests", "complete"), [(19, True), (20, False)]
)
def test_the_limit_includes_the_check(ledger, claude, original_requests, complete):
    claude.next_replies = [tool_reply(LOOK)] * (original_requests - 1) + [text_reply("Draft")]
    claude.next_replies.append(text_reply("Checked"))
    transcript, job_run = run_job(ledger, claude, VERSIONS["answer-check"])
    assert claude.requests_sent == 20
    assert transcript.endswith("Reply: Checked" if complete else "Reply: Draft")
    assert job_run.notes == ([] if complete else [INCOMPLETE])


@pytest.mark.parametrize("text", ["", " \n"])
def test_empty_final_reply_is_flagged_and_not_checked(ledger, claude, text):
    claude.next_replies = [text_reply(text)]
    _, job_run = run_job(ledger, claude, VERSIONS["answer-check"])
    assert claude.requests_sent == 1
    assert job_run.notes == [INCOMPLETE]


def test_rerun_without_paid_calls_costs_nothing(ledger, claude, capsys):
    claude.next_replies = [tool_reply(CANCEL), text_reply("Done")]
    assert run_command(ledger, claude, "--app", "agent") == 0
    first = capsys.readouterr().out
    assert run_command(ledger, claude, "--app", "agent", paid=False) == 0
    second = capsys.readouterr().out
    assert claude.requests_sent == 2
    assert ledger.amount_used() == 2 * STEP_COST
    assert "Spent or held by this command: $0.0000" in second
    for output in (first, second):
        assert f"cost {format_dollars(2 * STEP_COST)}\n" in output
        assert "Task: Cancel order MP-1032.\nTool: cancel_order" in output
        assert "ENDED EARLY" not in output
        assert "Flagged jobs: 0" in output
    transcript, _ = agent.run(JOB, version=ORIGINAL, recorder=Recorder(ledger, experiment="t"))
    assert transcript.endswith("Reply: Done")


def test_fresh_runs_the_job_again(ledger, claude, capsys):
    for _ in range(2):
        claude.next_replies = [tool_reply(CANCEL), text_reply("Done")]
        assert run_command(ledger, claude, "--app", "agent", "--fresh") == 0
    assert claude.requests_sent == 4
    assert "Run number: 2" in capsys.readouterr().out


def test_real_job_file():
    jobs = agent.load_jobs()
    assert [job.job_id for job in jobs] == [f"agent-{n:02d}" for n in range(1, 26)]
    assert all(job.task.strip() for job in jobs)
