"""Tests of the grade command, with simulated answers."""

from dataclasses import replace

import pytest
from conftest import paid_recorder

from foresight.grader import CHANGED_VERSIONS
from foresight.prices import cost_of
from test_app import agent, chatbot, estimate, grade, pipeline, single_turn
from test_app.versions import VERSIONS

JOBS = {
    single_turn: single_turn.Job("s-01", "doc", "What?"),
    pipeline: pipeline.Job("p-01", "doc", "a manager"),
    chatbot: chatbot.Job("c-01", "Your lamp broke.", "My lamp broke.", 2),
    agent: agent.Job("a-01", "Find order MP-1032."),
}


@pytest.fixture(autouse=True)
def one_job_each(monkeypatch, tmp_path):
    for app, job in JOBS.items():
        monkeypatch.setattr(app, "load_jobs", lambda job=job: [job])
    for app in (single_turn, pipeline):
        monkeypatch.setattr(app, "read_document", lambda name: "The document.")
    policy = tmp_path / "policy.txt"
    policy.write_text("Lamps have a warranty.", encoding="utf-8")
    monkeypatch.setattr(chatbot, "POLICY_FILE", policy)


def record(ledger, claude, version, apps=tuple(JOBS)):
    for app in apps:
        app.run(JOBS[app], version=VERSIONS[version], recorder=paid_recorder(ledger, claude))


def run(ledger, version, *extra):
    argv = ["--version", version] if version else []
    return grade.main(
        [*argv, *extra], ledger=ledger, count_tokens=lambda request: 100, workers=1
    )


def test_lists_everything_that_is_missing(ledger, claude, capsys):
    record(ledger, claude, "original", apps=(single_turn,))
    sent = claude.requests_sent
    assert run(ledger, "opus-5-6") == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "s-01 on opus-5-6" in output.err
    assert "s-01 on original" not in output.err
    for job_id in ("p-01", "c-01", "a-01"):
        assert f"{job_id} on original" in output.err
        assert f"{job_id} on opus-5-6" in output.err
    assert claude.requests_sent == sent


def test_grades_saved_answers(ledger, claude, capsys):
    record(ledger, claude, "original")
    claude.stop_reason = "max_tokens"
    record(ledger, claude, "opus-5-6", apps=(single_turn,))
    claude.stop_reason = "end_turn"
    record(ledger, claude, "opus-5-6", apps=(pipeline, chatbot, agent))
    used = ledger.amount_used()
    # One job of each type is too few to judge.
    assert run(ledger, "opus-5-6") == 1
    report = capsys.readouterr().out
    assert "Jobs: 4" in report
    assert "Jobs flagged on the original: 0" in report
    assert "Jobs flagged on this version: 1" in report
    assert "  single_turn/s-01: CUT OFF" in report
    assert "CANNOT BE JUDGED" in report
    assert "Extra runs" not in report
    assert ledger.amount_used() == used


def test_only_the_original_cut_off(ledger, claude, capsys):
    claude.stop_reason = "max_tokens"
    record(ledger, claude, "original", apps=(single_turn,))
    claude.stop_reason = "end_turn"
    record(ledger, claude, "original", apps=(pipeline, chatbot, agent))
    record(ledger, claude, "opus-5-6")
    run(ledger, "opus-5-6")
    lines = capsys.readouterr().out.splitlines()
    original = next(i for i, line in enumerate(lines) if line.startswith("Jobs flagged on the original: 1"))
    assert lines[original + 1] == "  single_turn/s-01: CUT OFF"
    assert lines[original + 2].startswith("Jobs flagged on this version: 0")
    assert lines[original + 3].startswith("Jobs with possible drift")


def test_drift_is_reported(ledger, claude, capsys):
    record(ledger, claude, "original")
    claude.content = [{"type": "text", "text": "Why?"}]
    record(ledger, claude, "opus-5-6")
    run(ledger, "opus-5-6")
    assert "possible drift (a warning only): 1\n  chatbot/c-01" in capsys.readouterr().out


def test_extra_runs_are_mentioned(ledger, claude, capsys):
    record(ledger, claude, "original")
    single_turn.run(
        JOBS[single_turn], version=VERSIONS["original"],
        recorder=paid_recorder(ledger, claude), run_number=2,
    )
    assert run(ledger, "original") == 0
    assert "They were not used; only run 1 is graded.\n  single_turn/s-01" in capsys.readouterr().out


def test_original_is_the_no_change_control(ledger, claude, capsys):
    record(ledger, claude, "original")
    assert run(ledger, "original", "--seed", "2") == 0
    report = capsys.readouterr().out
    assert "Predicted change in cost: $0.0000" in report
    assert "Actual change in cost: $0.0000" in report
    assert "Leave-one-out" not in report


def test_all_versions_is_the_default(ledger, claude, capsys):
    for version in VERSIONS:
        record(ledger, claude, version)
    assert run(ledger, None) == 1  # Too few jobs, so there is no overall result.
    report = capsys.readouterr().out
    assert report.startswith("OVERALL RESULT: NONE")
    for version in VERSIONS:
        assert f"Grade for version: {version}" in report
    assert report.count("flagged on the original") == 1


@pytest.mark.parametrize("asked", ["opus-5-6", None])
def test_judged_results_exit_zero(ledger, claude, capsys, monkeypatch, asked):
    # Fifteen jobs of one type are enough. The other types have no jobs.
    jobs = [single_turn.Job(f"s-{n:02}", "doc", f"Question {n}?") for n in range(15)]
    monkeypatch.setattr(single_turn, "load_jobs", lambda: jobs)
    for app in (pipeline, chatbot, agent):
        monkeypatch.setattr(app, "load_jobs", lambda: [])
    for version in [asked, "original"] if asked else VERSIONS:
        for job in jobs:
            single_turn.run(
                job, version=VERSIONS[version], recorder=paid_recorder(ledger, claude)
            )
    # Every job is alike, so the correction is exact. The simple estimate is wrong
    # with 300 tokens, and also exact with 100, and a tie fails the overall result.
    monkeypatch.setattr(grade, "leave_one_out", lambda *args, **settings: checks.append(args))
    monkeypatch.setattr(grade, "format_sensitivity", lambda sensitivity: "The check ran.")
    for tokens, result in ((300, "PASS"), (100, "FAIL")):
        checks = []
        assert grade.main(
            ["--version", asked or "all"],
            ledger=ledger, count_tokens=lambda request: tokens, workers=1,
        ) == 0
        report = capsys.readouterr().out
        assert (f"OVERALL RESULT: {result}" in report) is (asked is None)
        # The leave-one-out check gets the changed versions, without the control.
        [(checked,)] = checks
        assert list(checked) == ([asked] if asked else list(CHANGED_VERSIONS))
        assert "The check ran." in report


def test_version_that_fails_its_checks_exits_zero(ledger, claude, capsys, monkeypatch):
    jobs = [single_turn.Job(f"s-{n:02}", "doc", f"Question {n}?") for n in range(15)]
    monkeypatch.setattr(single_turn, "load_jobs", lambda: jobs)
    for app in (pipeline, chatbot, agent):
        monkeypatch.setattr(app, "load_jobs", lambda: [])
    for name in ("original", "opus-5-6"):
        for number, job in enumerate(jobs):
            # On the changed version, answer lengths vary wildly.
            output = 50 if name == "original" else 20 * 3 ** (number % 5)
            claude.usage = {"input_tokens": 100, "output_tokens": output}
            single_turn.run(job, version=VERSIONS[name], recorder=paid_recorder(ledger, claude))
    assert run(ledger, "opus-5-6", "--skip-leave-one-out") == 0
    assert "OWN CHECKS: NOT MET" in capsys.readouterr().out


def test_there_is_no_way_to_pay():
    with pytest.raises(SystemExit):
        grade.main(["--version", "original", "--paid"])


def test_control_that_is_not_zero_is_an_error(ledger, claude, capsys, monkeypatch):
    record(ledger, claude, "original")
    # As if a price had been edited after the answers were saved.
    monkeypatch.setattr(estimate, "cost_of", lambda *args: cost_of(*args) + 1)
    assert run(ledger, "original") == 1
    output = capsys.readouterr()
    assert output.out.startswith("\nGrading took")
    assert "exactly $0" in output.err


def test_control_that_changes_a_request_is_an_error(ledger, claude, capsys, monkeypatch):
    record(ledger, claude, "original")
    real = grade.estimate
    monkeypatch.setattr(
        grade, "estimate", lambda *args: replace(real(*args), unchanged=False)
    )
    assert run(ledger, "original") == 1
    assert "changed a request" in capsys.readouterr().err


def test_costs_reach_the_right_places(ledger, claude):
    record(ledger, claude, "original")
    claude.usage = {"input_tokens": 700, "output_tokens": 90}
    record(ledger, claude, "opus-5-6", apps=(single_turn,))
    record(ledger, claude, "opus-5-6", apps=(pipeline, chatbot, agent))
    [first, *_] = grade._collect(["opus-5-6"], ledger, lambda request: 300)["opus-5-6"]
    assert first.name == "single_turn/s-01"
    assert first.estimate.original_cost == cost_of("claude-sonnet-5-5", 100, 50)
    assert first.estimate.simple_estimate == cost_of("claude-opus-5-6", 300, 50)
    assert first.actual_cost == cost_of("claude-opus-5-6", 700, 90)
