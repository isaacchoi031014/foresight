import hashlib
import json
from dataclasses import asdict, replace

import anthropic
import httpx2
import pytest
from conftest import paid_recorder, run_command

import test_app.__main__ as command_line
from foresight.prices import cost_of, format_dollars
from test_app import single_turn
from test_app.common import DOCUMENTS
from test_app.versions import VERSIONS, Version

SONNET = "claude-sonnet-5-5"
OPUS = "claude-opus-5-6"
ORIGINAL = VERSIONS["original"]
SINGLE_CHANGES = [name for name in VERSIONS if name not in ("original", "combined-change")]
JOBS = [
    single_turn.Job("test-01", "2026-25251", "When is the area closed?"),
    single_turn.Job("test-02", "2026-25251", "Who can give permission to enter?"),
]


@pytest.fixture(autouse=True)
def test_jobs(monkeypatch, request):
    """Use jobs defined here, except in the test of the real job file."""
    if "real_job_file" not in request.node.name:
        monkeypatch.setattr(single_turn, "load_jobs", lambda: JOBS)


def run_job(ledger, claude, version, job=JOBS[0]):
    return single_turn.run(job, version=version, recorder=paid_recorder(ledger, claude))


def test_request_contents(ledger, claude):
    answer, job_run = run_job(ledger, claude, ORIGINAL)
    assert answer == "Reply"
    assert job_run.cost == cost_of(SONNET, 100, 50)
    document = (DOCUMENTS / "2026-25251.txt").read_text(encoding="utf-8")
    content = f"<document>\n{document}\n</document>\n\n{JOBS[0].question}"
    assert claude.last_request == {
        "model": SONNET,
        "max_tokens": 4000,
        "output_config": {"effort": "low"},
        "system": (
            "Answer the question using only the document. "
            "If the answer is not in the document, say so. Be concise."
        ),
        "messages": [{"role": "user", "content": content}],
    }


@pytest.mark.parametrize(
    ("name", "sha256"),
    [
        ("original", "ac4aff4a9b53932f1872a9a56c5b01ea1612c159ebf20b62e56348630df2fbff"),
        ("combined-change", "d9a61c014acdccada940ae60d5d3b54565f21d4b3e34cd6704f6b8e9926b482d"),
    ],
)
def test_real_job_file_request_is_unchanged(ledger, claude, name, sha256):
    """Paid answers are saved under the exact request, so it must never change by accident."""
    job = next(job for job in single_turn.load_jobs() if job.job_id == "single-01")
    # A cut-off reply stops answer checking, so the last request is the first one.
    claude.stop_reason = "max_tokens"
    run_job(ledger, claude, VERSIONS[name], job)
    request_json = json.dumps(claude.last_request, sort_keys=True, ensure_ascii=False)
    assert hashlib.sha256(request_json.encode()).hexdigest() == sha256


def test_check_prompt_is_unchanged():
    assert single_turn.CHECK_PROMPT == (
        "Check your answer against the document. "
        "Correct any mistakes, then give only the final answer."
    )


def test_versions_are_listed_in_order():
    assert list(VERSIONS) == [
        "original",
        "sonnet-5-6",
        "opus-5-6",
        "long-instructions",
        "detailed-answers",
        "answer-check",
        "combined-change",
    ]
    assert all(name == version.name for name, version in VERSIONS.items())


@pytest.mark.parametrize("name", SINGLE_CHANGES)
def test_each_version_changes_one_setting(name):
    original, changed = asdict(ORIGINAL), asdict(VERSIONS[name])
    assert [key for key in original if key != "name" and original[key] != changed[key]] == [
        {
            "sonnet-5-6": "model",
            "opus-5-6": "model",
            "long-instructions": "extra_instructions",
            "detailed-answers": "answer_style",
            "answer-check": "check_answer",
        }[name]
    ]


def test_long_instructions_are_a_substantial_guide():
    assert 500 <= len(VERSIONS["long-instructions"].extra_instructions.split()) <= 600


@pytest.mark.parametrize("name", SINGLE_CHANGES)
def test_each_version_changes_the_request_only_as_intended(ledger, claude, name):
    run_job(ledger, claude, ORIGINAL)
    original = claude.last_request
    version = VERSIONS[name]
    run_job(ledger, claude, version)
    task = original["system"].removesuffix(" Be concise.")
    expected = {
        "sonnet-5-6": {"model": "claude-sonnet-5-6"},
        "opus-5-6": {"model": OPUS},
        "long-instructions": {"system": f"{original['system']}\n\n{version.extra_instructions}"},
        "detailed-answers": {"system": f"{task} {version.answer_style}"},
        # The first request is the original's; this is the second one.
        "answer-check": {
            "messages": [
                *original["messages"],
                {"role": "assistant", "content": claude.content},
                {"role": "user", "content": single_turn.CHECK_PROMPT},
            ]
        },
    }[name]
    assert claude.last_request == original | expected


def test_combined_change_sends_the_complete_changed_application(ledger, claude):
    run_job(ledger, claude, ORIGINAL)
    original = claude.last_request
    combined = VERSIONS["combined-change"]
    assert combined.extra_instructions == VERSIONS["long-instructions"].extra_instructions
    _, job_run = run_job(ledger, claude, combined)
    # Both of its requests are new: one for the original, then two more.
    assert claude.requests_sent == 3
    assert claude.last_request == original | {
        "model": "claude-sonnet-5-6",
        "system": f"{original['system']}\n\n{combined.extra_instructions}",
        "messages": [
            *original["messages"],
            {"role": "assistant", "content": claude.content},
            {"role": "user", "content": single_turn.CHECK_PROMPT},
        ],
    }
    assert job_run.cost == 2 * cost_of("claude-sonnet-5-6", 100, 50)


def test_version_identical_to_the_original_costs_nothing_new(ledger, claude):
    _, first = run_job(ledger, claude, ORIGINAL)
    spent = ledger.amount_used()
    _, copy = run_job(ledger, claude, replace(ORIGINAL, name="copy"))
    assert claude.requests_sent == 1
    assert ledger.amount_used() == spent
    assert copy.cost == first.cost


def test_answer_check_reuses_the_first_answer(ledger, claude):
    run_job(ledger, claude, ORIGINAL)
    claude.next_replies = [
        {
            "content": [{"type": "text", "text": "Checked reply"}],
            "usage": {"input_tokens": 200, "output_tokens": 30},
        }
    ]
    answer, job_run = run_job(ledger, claude, VERSIONS["answer-check"])
    assert answer == "Checked reply"
    assert claude.requests_sent == 2
    assert job_run.cost == cost_of(SONNET, 100, 50) + cost_of(SONNET, 200, 30)
    assert (job_run.input_tokens, job_run.output_tokens) == (300, 80)
    assert job_run.finish_reasons == ["end_turn", "end_turn"]
    assert ledger.amount_used() == job_run.cost
    rows = ledger._db.execute("SELECT step, app_version FROM requests ORDER BY id")
    assert [tuple(row) for row in rows] == [(1, "original"), (2, "answer-check")]


@pytest.mark.parametrize(
    "stop_reason", ["max_tokens", "refusal", "model_context_window_exceeded"]
)
def test_incomplete_first_answer_is_not_checked(ledger, claude, stop_reason):
    claude.stop_reason = stop_reason
    _, job_run = run_job(ledger, claude, VERSIONS["answer-check"])
    assert claude.requests_sent == 1
    assert job_run.finish_reasons == [stop_reason]


@pytest.mark.parametrize(
    ("stop_reason", "flag"),
    [("max_tokens", "CUT OFF"), ("refusal", "REFUSED"), ("pause_turn", "ENDED EARLY (pause_turn)")],
)
def test_incomplete_checked_answers_are_flagged(ledger, claude, capsys, stop_reason, flag):
    claude.next_replies = [{}, {"stop_reason": stop_reason}]
    assert run_command(ledger, claude, "--jobs", "test-01", version="answer-check") == 0
    output = capsys.readouterr().out
    assert flag in output
    assert "Flagged jobs: 1" in output


def test_second_run_costs_nothing(ledger, claude, capsys):
    assert run_command(ledger, claude) == 0
    spent = ledger.amount_used()
    first_output = capsys.readouterr().out
    assert run_command(ledger, claude, paid=False) == 0
    assert claude.requests_sent == 2
    assert ledger.amount_used() == spent
    second_output = capsys.readouterr().out
    assert "Spent or held by this command: $0.0000" in second_output
    first_jobs = [line for line in first_output.splitlines() if line.startswith("test-")]
    second_jobs = [line for line in second_output.splitlines() if line.startswith("test-")]
    assert len(first_jobs) == 2
    assert second_jobs == first_jobs


def test_another_model_version_uses_its_price(ledger, claude, capsys):
    run_command(ledger, claude, "--jobs", "test-01")
    capsys.readouterr()
    assert run_command(ledger, claude, "--jobs", "test-01", version="opus-5-6") == 0
    assert f"cost {format_dollars(cost_of(OPUS, 100, 50))}" in capsys.readouterr().out
    assert ledger.amount_used() == cost_of(SONNET, 100, 50) + cost_of(OPUS, 100, 50)


def test_new_run_number_makes_a_new_call(ledger, claude, capsys):
    run_command(ledger, claude, "--jobs", "test-01")
    capsys.readouterr()
    run_command(ledger, claude, "--jobs", "test-01", "--run-number", "2")
    assert claude.requests_sent == 2
    assert f"cost {format_dollars(cost_of(SONNET, 100, 50))}" in capsys.readouterr().out


def test_job_without_a_completed_request_is_not_counted(ledger, claude, capsys):
    claude.error = anthropic.APITimeoutError(httpx2.Request("POST", "https://example.com"))
    assert run_command(ledger, claude) == 1
    output = capsys.readouterr()
    assert "APITimeoutError" in output.err
    assert "Total for 0 of 2 jobs: $0.0000" in output.out
    assert "test-01" not in output.out


def test_retried_job_is_flagged_and_counts_only_the_response_it_used(ledger, claude, capsys):
    claude.error = anthropic.APITimeoutError(httpx2.Request("POST", "https://example.com"))
    assert run_command(ledger, claude, "--jobs", "test-01") == 1
    held = ledger.amount_used()
    claude.error = None
    capsys.readouterr()
    assert run_command(ledger, claude, "--jobs", "test-01") == 0
    cost = cost_of(SONNET, 100, 50)
    output = capsys.readouterr().out
    assert f"input 100  output 50  cost {format_dollars(cost)}  1 earlier attempt(s)" in output
    assert "Flagged jobs: 1" in output
    assert ledger.amount_used() == held + cost


@pytest.mark.parametrize(
    ("stop_reason", "flag"),
    [("max_tokens", "CUT OFF"), ("refusal", "REFUSED"), ("pause_turn", "ENDED EARLY (pause_turn)")],
)
def test_incomplete_answers_are_flagged(ledger, claude, capsys, stop_reason, flag):
    claude.stop_reason = stop_reason
    assert run_command(ledger, claude) == 0
    output = capsys.readouterr().out
    assert output.count(flag) == 2
    assert "Flagged jobs: 2" in output


def test_budget_stops_the_run_and_it_can_resume(ledger, claude, capsys):
    # Enough to reserve for one job (at most about $0.0406), but not for a second.
    assert run_command(ledger, claude, dollars="0.041") == 1
    captured = capsys.readouterr()
    assert claude.requests_sent == 1
    assert "BudgetExceeded" in captured.err
    assert "Finished jobs are saved" in captured.err
    assert "Total for 1 of 2 jobs" in captured.out

    assert run_command(ledger, claude) == 0
    assert claude.requests_sent == 2
    assert "Total for 2 of 2 jobs" in capsys.readouterr().out


def test_missing_api_key_gives_a_readable_message(ledger, claude, capsys):
    claude.error = TypeError("Could not resolve authentication method.")
    assert run_command(ledger, claude) == 1
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_nothing_is_called_without_paid(ledger, claude, capsys):
    assert run_command(ledger, claude, paid=False) == 1
    assert claude.requests_sent == 0
    assert ledger.amount_used() == 0
    assert "--paid" in capsys.readouterr().err


def test_no_ledger_file_is_created_without_paid(tmp_path, monkeypatch, claude, capsys):
    path = tmp_path / "data" / "foresight.db"
    monkeypatch.setattr(command_line, "DEFAULT_PATH", path)
    assert command_line.main(["--version", "original", "--experiment", "test"], client=claude) == 1
    assert not path.parent.exists()
    assert claude.requests_sent == 0
    assert "no saved answers" in capsys.readouterr().err


def test_paid_needs_an_approved_amount(ledger, claude):
    with pytest.raises(SystemExit):
        command_line.main(
            ["--version", "original", "--experiment", "test", "--paid"], ledger=ledger, client=claude
        )
    assert claude.requests_sent == 0


def test_unknown_job_id_is_an_error(ledger, claude, capsys):
    assert run_command(ledger, claude, "--jobs", "test-01", "nope") == 1
    assert "Unknown job id: nope" in capsys.readouterr().err
    assert claude.requests_sent == 0


def test_real_job_file():
    jobs = single_turn.load_jobs()
    listed = json.loads((DOCUMENTS / "sources.json").read_text(encoding="utf-8"))
    listed_documents = {source["document"] for source in listed}
    assert len(jobs) == 25
    assert len({job.job_id for job in jobs}) == len(jobs)
    for job in jobs:
        assert job.question.strip()
        assert job.document in listed_documents
        document = (DOCUMENTS / f"{job.document}.txt").read_text(encoding="utf-8")
        assert document.strip()
        assert "\x00" not in document


def test_repeated_job_ids_run_once(ledger, claude, capsys):
    assert run_command(ledger, claude, "--jobs", "test-01", "test-01") == 0
    assert "Total for 1 of 1 jobs" in capsys.readouterr().out


def test_single_job_shows_the_answer(ledger, claude, capsys):
    run_command(ledger, claude, "--jobs", "test-01")
    assert "Answer: Reply" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("usage", "error"),
    [
        ({"input_tokens": 100, "output_tokens": 50, "speed": "fast"}, "UncertainCost"),
        ({"input_tokens": 90_000, "output_tokens": 50}, "CostAboveReservation"),
    ],
)
def test_cost_problems_name_the_job_and_do_not_suggest_a_rerun(
    ledger, claude, capsys, usage, error
):
    claude.usage = usage
    assert run_command(ledger, claude) == 1
    output = capsys.readouterr()
    assert f"Run stopped at job test-01: {error}" in output.err
    assert "Find the cause" in output.err
    assert "continues from there" not in output.err
    held = format_dollars(ledger.amount_used())
    assert f"Spent or held by this command: {held}" in output.out


def test_answer_check_with_the_real_library(ledger, capsys):
    """Uses Anthropic's real library with a simulated network connection."""
    first_reply = [
        {"type": "thinking", "thinking": "", "signature": "abc"},
        {"type": "text", "text": "From 5 p.m. to 9 p.m.", "citations": None},
    ]
    replies = [first_reply, [{"type": "text", "text": "From 5 p.m. to 9:30 p.m."}]]
    sent = []

    def respond(request):
        if request.url.path.endswith("count_tokens"):
            return httpx2.Response(200, json={"input_tokens": 3_000})
        sent.append(json.loads(request.content))
        reply = {
            "id": f"msg_{len(sent)}",
            "type": "message",
            "role": "assistant",
            "model": SONNET,
            "content": replies[len(sent) - 1],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 3_010, "output_tokens": 40, "service_tier": "standard"},
        }
        return httpx2.Response(200, json=reply)

    network = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(respond))
    client = anthropic.Anthropic(
        api_key="not-a-real-key", base_url="https://example.com", http_client=network
    )
    assert run_command(ledger, client, "--jobs", "test-01", version="answer-check") == 0
    assert "Answer: From 5 p.m. to 9:30 p.m." in capsys.readouterr().out
    assert len(sent) == 2
    assert sent[1]["messages"][1] == {"role": "assistant", "content": first_reply}
    assert ledger.amount_used() == 2 * cost_of(SONNET, 3_010, 40)


def test_fresh_runs_the_app_again(ledger, claude, capsys):
    run_command(ledger, claude, "--jobs", "test-01")
    assert run_command(ledger, claude, "--jobs", "test-01", "--fresh") == 0
    assert claude.requests_sent == 2
    assert "Run number: 2" in capsys.readouterr().out
    # The new answers are saved too, so reading them again is free.
    run_command(ledger, claude, "--jobs", "test-01", "--run-number", "2", paid=False)
    assert claude.requests_sent == 2


def test_fresh_run_that_stops_says_how_to_continue(ledger, claude, capsys):
    run_command(ledger, claude)
    claude.error = anthropic.APITimeoutError(httpx2.Request("POST", "https://example.com"))
    assert run_command(ledger, claude, "--fresh") == 1
    assert "replace --fresh with --run-number 2" in capsys.readouterr().err


def test_fresh_needs_paid_calls(ledger, claude):
    with pytest.raises(SystemExit):
        run_command(ledger, claude, "--fresh", paid=False)
    assert claude.requests_sent == 0


@pytest.mark.parametrize(
    "versions",
    [("answer-check", "original", "original"), ("original", "answer-check", "answer-check")],
)
def test_fresh_never_reuses_another_versions_answers(ledger, claude, versions):
    # These two versions send the same first request, so they can share saved answers.
    run_command(ledger, claude, "--jobs", "test-01")
    for version in versions:
        sent_before = claude.requests_sent
        run_command(ledger, claude, "--jobs", "test-01", "--fresh", version=version)
        expected = 2 if version == "answer-check" else 1
        assert claude.requests_sent - sent_before == expected


def test_fresh_uses_a_new_number_for_every_job(ledger, claude, capsys):
    run_command(ledger, claude)
    run_command(ledger, claude, "--jobs", "test-02", "--fresh")
    capsys.readouterr()
    run_command(ledger, claude, "--fresh")
    assert "Run number: 3" in capsys.readouterr().out
    assert claude.requests_sent == 5


def test_stopped_fresh_run_can_be_continued(ledger, claude):
    run_command(ledger, claude)
    # Only the first job is finished in run 2, as if the run had stopped there.
    run_command(ledger, claude, "--jobs", "test-01", "--fresh")
    assert claude.requests_sent == 3
    run_command(ledger, claude, "--run-number", "2")
    assert claude.requests_sent == 4


def test_run_number_and_fresh_cannot_be_combined(ledger, claude):
    with pytest.raises(SystemExit):
        run_command(ledger, claude, "--run-number", "1", "--fresh")
    assert claude.requests_sent == 0


@pytest.mark.parametrize("version", ["original", "answer-check"])
def test_empty_answer_is_flagged_and_not_checked(ledger, claude, capsys, version):
    claude.content = [{"type": "text", "text": ""}]
    run_command(ledger, claude, "--jobs", "test-01", version=version)
    assert claude.requests_sent == 1
    assert "Flagged jobs: 1" in capsys.readouterr().out


def test_empty_check_is_flagged(ledger, claude, capsys):
    claude.next_replies = [{}, {"content": [{"type": "text", "text": " "}]}]
    run_command(ledger, claude, "--jobs", "test-01", version="answer-check")
    assert claude.requests_sent == 2
    assert "Flagged jobs: 1" in capsys.readouterr().out
