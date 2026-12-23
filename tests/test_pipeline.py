import json

import anthropic
import httpx2
import pytest
from conftest import paid_recorder, run_command

from foresight.prices import cost_of, format_dollars
from test_app import pipeline
from test_app.common import DOCUMENTS, read_document
from test_app.versions import VERSIONS

SONNET = "claude-sonnet-5-5"
ORIGINAL = VERSIONS["original"]
JOBS = [
    pipeline.Job("test-01", "2026-25251", "boat owners"),
    pipeline.Job("test-02", "2026-25251", "local reporters"),
]
STEP_COST = cost_of(SONNET, 100, 50)


@pytest.fixture(autouse=True)
def test_jobs(monkeypatch, request):
    """Use jobs defined here, except in the test of the real job file."""
    if "real_job_file" not in request.node.name:
        monkeypatch.setattr(pipeline, "load_jobs", lambda: JOBS)


def text_reply(text):
    return {"content": [{"type": "text", "text": text}]}


def step_replies():
    return [text_reply("The notes"), text_reply("The facts"), text_reply("The report")]


def run_job(ledger, claude, version):
    """Run the first job with a different reply for each of the three steps."""
    claude.next_replies = step_replies()
    return pipeline.run(JOBS[0], version=version, recorder=paid_recorder(ledger, claude))


def request_for(system, content):
    return {
        "model": SONNET,
        "max_tokens": 4000,
        "output_config": {"effort": "low"},
        "system": system,
        "messages": [{"role": "user", "content": content}],
    }


def test_three_requests_each_read_the_step_before(ledger, claude):
    report, job_run = run_job(ledger, claude, ORIGINAL)
    document = read_document("2026-25251")
    assert claude.requests == [
        request_for(
            "Analyze the document. Use only what it says. Be concise.",
            f"<document>\n{document}\n</document>\n\nWrite notes on the document's purpose, "
            "its main points, who is affected, and important dates and amounts.",
        ),
        request_for(
            "Extract facts from the notes. Use only what they say. Be concise.",
            "<notes>\nThe notes\n</notes>\n\nList the key facts, one per line, "
            'as "label: value", using only the notes.',
        ),
        request_for(
            "Write reports from lists of facts. Use only the facts you are given. Be concise.",
            "<facts>\nThe facts\n</facts>\n\n"
            "Write a short report for boat owners, using only the facts.",
        ),
    ]
    assert report == "The report"
    assert job_run.finish_reasons == ["end_turn"] * 3
    assert job_run.cost == 3 * STEP_COST
    assert (job_run.input_tokens, job_run.output_tokens) == (300, 150)
    assert ledger.amount_used() == job_run.cost
    rows = ledger._db.execute("SELECT app_type, step FROM requests ORDER BY id")
    assert [tuple(row) for row in rows] == [("pipeline", 1), ("pipeline", 2), ("pipeline", 3)]


def test_document_is_sent_only_once(ledger, claude):
    run_job(ledger, claude, VERSIONS["answer-check"])
    document = read_document("2026-25251")
    holding = [
        number
        for number, request in enumerate(claude.requests, start=1)
        if any(document in str(message["content"]) for message in request["messages"])
    ]
    assert holding == [1]


@pytest.mark.parametrize(
    "name", ["sonnet-5-6", "opus-5-6", "long-instructions", "detailed-answers"]
)
def test_version_settings_apply_to_every_step(ledger, claude, name):
    run_job(ledger, claude, ORIGINAL)
    original = claude.requests.copy()
    claude.requests.clear()
    version = VERSIONS[name]
    run_job(ledger, claude, version)
    assert len(claude.requests) == 3
    for before, after in zip(original, claude.requests):
        system = f"{before['system'].removesuffix(' Be concise.')} {version.answer_style}"
        if version.extra_instructions:
            system += f"\n\n{version.extra_instructions}"
        assert after == before | {"model": version.model, "system": system}


def check_turns(request):
    """The request that checks the report continues the third step's conversation."""
    return request | {
        "messages": [
            *request["messages"],
            {"role": "assistant", "content": [{"type": "text", "text": "The report"}]},
            {"role": "user", "content": pipeline.CHECK_PROMPT},
        ]
    }


def test_answer_check_reuses_three_answers_and_adds_one_request(ledger, claude):
    run_job(ledger, claude, ORIGINAL)
    third = claude.last_request
    claude.next_replies = [text_reply("The checked report")]
    report, job_run = pipeline.run(
        JOBS[0], version=VERSIONS["answer-check"], recorder=paid_recorder(ledger, claude)
    )
    assert report == "The checked report"
    assert claude.requests_sent == 4
    assert claude.last_request == check_turns(third)
    assert job_run.cost == 4 * STEP_COST
    assert ledger.amount_used() == job_run.cost


def test_combined_change_sends_four_new_requests(ledger, claude):
    run_job(ledger, claude, ORIGINAL)
    claude.requests.clear()
    combined = VERSIONS["combined-change"]
    _, job_run = run_job(ledger, claude, combined)
    assert len(claude.requests) == 4
    for request in claude.requests:
        assert request["model"] == combined.model
        assert request["system"].endswith(combined.extra_instructions)
    assert claude.requests[3] == check_turns(claude.requests[2])
    assert job_run.cost == 4 * cost_of(combined.model, 100, 50)


@pytest.mark.parametrize("step", [1, 2, 3])
@pytest.mark.parametrize(
    ("stop_reason", "flag"),
    [("max_tokens", "CUT OFF"), ("refusal", "REFUSED"), ("pause_turn", "ENDED EARLY (pause_turn)")],
)
def test_incomplete_step_stops_the_pipeline_and_is_flagged(
    ledger, claude, capsys, step, stop_reason, flag
):
    replies = step_replies()[:step]
    replies[-1]["stop_reason"] = stop_reason
    claude.next_replies = replies
    # answer-check shows that an incomplete report is not checked either.
    assert run_command(
        ledger, claude, "--app", "pipeline", "--jobs", "test-01", version="answer-check"
    ) == 0
    output = capsys.readouterr().out
    assert claude.requests_sent == step
    assert f"cost {format_dollars(step * STEP_COST)}  {flag}" in output
    assert "Flagged jobs: 1" in output
    assert f"Report: {['The notes', 'The facts', 'The report'][step - 1]}" in output


def test_second_run_costs_nothing(ledger, claude, capsys):
    assert run_command(ledger, claude, "--app", "pipeline") == 0
    spent = ledger.amount_used()
    first_output = capsys.readouterr().out
    assert run_command(ledger, claude, "--app", "pipeline", paid=False) == 0
    second_output = capsys.readouterr().out
    assert claude.requests_sent == 6
    assert ledger.amount_used() == spent == 6 * STEP_COST
    assert "Spent or held by this command: $0.0000" in second_output
    assert f"Total for 2 of 2 jobs: {format_dollars(spent)}" in first_output
    assert f"Total for 2 of 2 jobs: {format_dollars(spent)}" in second_output


def test_resuming_after_a_failure_pays_only_for_the_missing_steps(
    ledger, claude, capsys, monkeypatch
):
    create = claude.create

    def fail_on_second_request(**request):
        if claude.requests_sent == 1:
            claude.error = anthropic.APITimeoutError(
                httpx2.Request("POST", "https://example.com")
            )
        return create(**request)

    monkeypatch.setattr(claude, "create", fail_on_second_request)
    claude.next_replies = [text_reply("The notes")]
    command = ("--app", "pipeline", "--jobs", "test-01")
    assert run_command(ledger, claude, *command) == 1
    used_before = ledger.amount_used()
    capsys.readouterr()

    monkeypatch.setattr(claude, "create", create)
    claude.error = None
    claude.requests.clear()
    claude.next_replies = step_replies()[1:]
    assert run_command(ledger, claude, *command) == 0
    assert [request["messages"][0]["content"].split(">")[0] for request in claude.requests] == [
        "<notes",
        "<facts",
    ]
    assert ledger.amount_used() == used_before + 2 * STEP_COST
    output = capsys.readouterr().out
    assert f"cost {format_dollars(3 * STEP_COST)}  1 earlier attempt(s)" in output


def test_app_option_chooses_the_application(ledger, claude, capsys):
    claude.next_replies = step_replies()
    assert run_command(ledger, claude, "--app", "pipeline", "--jobs", "test-01") == 0
    output = capsys.readouterr().out
    assert "\nAudience: boat owners\nReport: The report\n" in output
    assert "Question:" not in output


def test_single_turn_is_the_default_app(ledger, claude, capsys):
    assert run_command(ledger, claude, "--jobs", "test-01", paid=False) == 1
    assert "Unknown job id: test-01" in capsys.readouterr().err


def test_unknown_app_is_an_error(ledger, claude):
    with pytest.raises(SystemExit):
        run_command(ledger, claude, "--app", "robot")
    assert claude.requests_sent == 0


def test_real_job_file():
    jobs = pipeline.load_jobs()
    listed = json.loads((DOCUMENTS / "sources.json").read_text(encoding="utf-8"))
    listed_documents = {source["document"] for source in listed}
    assert len(jobs) == 25
    assert len({job.job_id for job in jobs}) == len(jobs)
    for job in jobs:
        assert job.job_id.startswith("pipeline-")
        assert job.audience.strip()
        assert job.document in listed_documents
        assert read_document(job.document).strip()


@pytest.mark.parametrize("empty_step", [1, 2, 3])
def test_empty_step_stops_the_pipeline_and_is_flagged(ledger, claude, capsys, empty_step):
    claude.next_replies = step_replies()[: empty_step - 1] + [text_reply(" ")]
    run_command(
        ledger, claude, "--app", "pipeline", "--jobs", "test-01", version="answer-check"
    )
    assert claude.requests_sent == empty_step
    assert "Flagged jobs: 1" in capsys.readouterr().out


def test_empty_check_is_flagged(ledger, claude, capsys):
    claude.next_replies = [*step_replies(), text_reply("")]
    run_command(
        ledger, claude, "--app", "pipeline", "--jobs", "test-01", version="answer-check"
    )
    assert claude.requests_sent == 4
    assert "Flagged jobs: 1" in capsys.readouterr().out
