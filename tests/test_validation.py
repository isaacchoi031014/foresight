"""Tests of the validation command on artificial files. They read no real records."""

import json
from dataclasses import replace

import pytest

from foresight import evaluate
from foresight.locked import LockedApplication
from test_importers_exgentic import session, span
from validation import __main__ as command
from validation.comparisons import COMPARISONS, Listed
from validation.load import load


def test_the_list_is_the_one_in_the_document():
    assert len(COMPARISONS) == evaluate.COMPARISONS == len({c.name for c in COMPARISONS})
    assert [c.kind for c in COMPARISONS].count("agent") == 4
    counts = {}
    for item in COMPARISONS:
        counts[item.app] = counts.get(item.app, 0) + 1
    assert counts == {"appworld": 4, "browsecompplus": 4, "airline": 3, "retail": 3}
    assert all(item.original != item.changed for item in COMPARISONS)


def write_file(path, model, tokens, runs=4, jobs=8):
    simulations = [
        {
            "task_id": str(job),
            "trial": run,
            "termination_reason": "user_stop" if job else "max_steps",
            "messages": [
                {
                    "role": "assistant",
                    "usage": {
                        "prompt_tokens": tokens * (job + 1) + run,
                        "completion_tokens": 10 * (job + 1),
                    },
                }
            ],
        }
        for job in range(jobs)
        for run in range(runs)
    ]
    data = {
        "info": {
            "environment_info": {"domain_name": "airline"},
            "agent_info": {"llm": model},
        },
        "tasks": [{"id": str(job)} for job in range(jobs)],
        "simulations": simulations,
    }
    path.write_text(json.dumps(data))


ITEM = Listed(
    "airline: test", "airline", "model", "tau2", "a.json", "b.json",
    (("gpt-4.1-2025-04-14", "o4-mini-2025-04-16"),), 4, 8,
)  # fmt: skip


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "external" / "tau2").mkdir(parents=True)
    write_file(tmp_path / "external" / "tau2" / "a.json", "gpt-4.1-2025-04-14", 1000)
    write_file(tmp_path / "external" / "tau2" / "b.json", "o4-mini-2025-04-16", 1400)
    return tmp_path


def run(folder, *args, listed=None):
    return command.main(
        ["--workers", "1", *args],
        listed=listed or [ITEM],
        data=folder,
        repetitions=10,
        draws=20,
        list_repetitions=2,
    )


def test_check_prints_counts_only(folder, capsys):
    assert run(folder, "--check") == 0
    text = capsys.readouterr().out
    assert "complete, 8 jobs, 4 run(s) each" in text and "max_steps" in text
    assert "$" not in text and "error" not in text
    assert not (folder / "results").exists()


def test_check_reports_an_incomplete_file(folder, capsys):
    write_file(folder / "external" / "tau2" / "b.json", "o4-mini-2025-04-16", 1400, runs=3)
    assert run(folder, "--check") == 1
    assert "CANNOT BE GRADED" in capsys.readouterr().out


def test_a_full_run_saves_the_results(folder, capsys, monkeypatch):
    # More than 30 jobs, so that there is an overall result.
    write_file(folder / "external" / "tau2" / "a.json", "gpt-4.1-2025-04-14", 1000, jobs=33)
    write_file(folder / "external" / "tau2" / "b.json", "o4-mini-2025-04-16", 1400, jobs=33)
    monkeypatch.setattr(evaluate, "COMPARISONS", 1)
    monkeypatch.setattr(evaluate, "COMPARISONS_NEEDED", 1)
    assert run(folder) == 0
    printed = capsys.readouterr()
    assert "OVERALL RESULT:" in printed.out and "Leave-one-out" in printed.out
    assert "NOT THE OFFICIAL RESULT" in printed.out and "Seed 2" in printed.out
    assert "Leave-one-out" in printed.err
    [saved] = (folder / "results").glob("*.json")
    complete = json.loads(saved.read_text())
    assert set(complete["comparisons"][0]["sizes"]) == {"3", "5", "10", "20", "30"}
    assert saved.with_suffix(".txt").exists()


def test_an_ungradable_comparison_gives_no_overall_result(folder, capsys, monkeypatch):
    write_file(folder / "external" / "tau2" / "b.json", "o4-mini-2025-04-16", 1400, runs=3)

    def fail(*args, **kwargs):
        raise AssertionError("Something was graded.")

    with monkeypatch.context() as patched:
        patched.setattr(evaluate, "evaluate", fail)
        assert run(folder) == 1
    printed = capsys.readouterr().out
    assert "Nothing was graded" in printed and "airline: test" in printed
    assert not (folder / "results").exists()

    assert run(folder, "--partial", "--skip-leave-one-out") == 0
    text = capsys.readouterr().out
    assert "OVERALL RESULT: NONE" in text and "0 comparisons meet" not in text
    assert "cover only" not in text  # Nothing could be graded, so there are no figures.


def test_a_partial_result_shows_what_could_be_graded(folder, capsys, monkeypatch):
    for name, model, tokens in (
        ("a.json", "gpt-4.1-2025-04-14", 1000),
        ("b.json", "o4-mini-2025-04-16", 1400),
    ):
        write_file(folder / "external" / "tau2" / name, model, tokens, jobs=33)
    bad = replace(ITEM, name="airline: bad", changed="missing.json")
    monkeypatch.setattr(evaluate, "COMPARISONS", 2)
    assert run(folder, "--partial", "--skip-leave-one-out", listed=[ITEM, bad]) == 0
    text = capsys.readouterr().out
    assert "cover only the 1 comparison(s)" in text and "decide nothing" in text
    assert "Both conditions are met by" in text and "Model changes:" in text
    assert "Do not claim that Foresight works for agent changes" in text
    assert "Seed 1: NONE" in text and "0 comparisons meet" not in text


def save_official(folder, monkeypatch, listed=None):
    """Save an "official" result, with the small counts of the tests made official."""
    monkeypatch.setattr(evaluate, "REPETITIONS", 10)
    monkeypatch.setattr(evaluate, "DRAWS", 20)
    assert run(folder, "--skip-leave-one-out", "--partial", listed=listed) == 0


@pytest.mark.parametrize("args", [["--stress"], ["--seed", "1"]])
def test_nothing_else_runs_before_the_official_result(folder, capsys, monkeypatch, args):
    assert run(folder, *args) == 1
    printed = capsys.readouterr()
    assert "first save the official result" in printed.err and not printed.out
    # A run with fewer repetitions than the official one does not count.
    assert run(folder, "--skip-leave-one-out") == 0
    assert run(folder, *args) == 1
    save_official(folder, monkeypatch)
    assert run(folder, *args, "--skip-leave-one-out") == 0
    # Nor does the result of another list of comparisons.
    other = replace(ITEM, name="airline: other")
    assert run(folder, *args, listed=[other]) == 1


def test_the_stress_tests_run(folder, capsys, monkeypatch):
    save_official(folder, monkeypatch)
    capsys.readouterr()
    assert run(folder, "--stress") == 0
    text = capsys.readouterr().out
    assert "unchanged airline" in text and "output tokens doubled" in text
    assert "may still be unreliable" in text


def test_stress_lists_an_unchanged_application_that_cannot_be_graded(folder, capsys, monkeypatch):
    write_file(folder / "external" / "tau2" / "a.json", "gpt-4.1-2025-04-14", 1000, runs=3)
    save_official(folder, monkeypatch)
    capsys.readouterr()
    assert run(folder, "--stress") == 0
    text = capsys.readouterr().out
    assert "Left out" in text and "unchanged airline: " in text


def test_the_results_name_the_record_files(folder, monkeypatch):
    save_official(folder, monkeypatch)
    [saved] = (folder / "results").glob("*.json")
    sources = json.loads(saved.read_text())["sources"]
    assert set(sources["sha256"]) == {"tau2/a.json", "tau2/b.json"}
    assert all(len(digest) == 64 for digest in sources["sha256"].values())


# --- The Exgentic records, from small artificial rows ---

BC = Listed(
    "bc: test", "browsecompplus", "model", "exgentic",
    "tool_calling / claude-opus-4-5", "tool_calling / gemini-3-pro-preview",
    (("claude-opus-4-5", "gemini-3-pro-preview"),), 1, 1,
)  # fmt: skip


def request(task, tokens=(100, 10), *, response_id="r", code=1, span_id="s1"):
    made = span(span_id, task=task, tokens=tokens, code=code)
    made["attributes"]["gen_ai.response.id"] = response_id
    return made


def rows(original=None, changed=None):
    """Sessions of both versions. Each argument maps a session name to its requests."""
    made = []
    for model, sessions in (
        ("claude-opus-4-5", original),
        ("gemini-3-pro-preview", changed),
    ):
        if sessions is None:
            sessions = {"one": [request("one?")], "two": [request("two?")]}
        for name, spans in sessions.items():
            for one in spans:
                one["attributes"]["gen_ai.request.model"] = model
            made.append(
                session(f"{model}-{name}", spans, harness="tool_calling") | {"models": [model]}
            )
    return made


@pytest.fixture
def exgentic(tmp_path, monkeypatch):
    """Return a function that makes a data folder whose Parquet files hold these rows."""
    records = tmp_path / "external" / "exgentic-v2"
    records.mkdir(parents=True)
    (records / "0.parquet").write_bytes(b"artificial")
    (records / "REVISION").write_text(command.EXGENTIC_REVISION + "\n")

    def make(made):
        monkeypatch.setattr("foresight.importers.exgentic._read_rows", lambda *args: made)
        return tmp_path

    return make


def check(folder, capsys, *, listed=BC):
    code = run(folder, "--check", listed=[listed])
    return code, capsys.readouterr().out


def test_a_normal_exgentic_pair(exgentic, capsys):
    code, text = check(exgentic(rows()), capsys)
    assert code == 0 and "complete, 2 jobs, 1 run(s) each" in text
    assert "unmeasured_usage=0" in text and "other_model_calls=0" in text


def test_a_missing_version(exgentic, capsys):
    listed = replace(BC, changed="openai_solo / claude-opus-4-5")
    code, text = check(exgentic(rows()), capsys, listed=listed)
    assert code == 1 and "is not in the records" in text


@pytest.mark.parametrize(
    ("bad", "reason", "count"),
    [
        (request("one?", None), "have no token count", "successful_requests_without_tokens=1"),
        (request("one?", (0, 10)), "have no token count", "zero_input_calls=1"),
        (request("one?", response_id=None), "token counts are not measured usage",
         "unmeasured_usage=1"),
    ],
)  # fmt: skip
def test_exgentic_requests_that_make_a_comparison_ungradable(exgentic, capsys, bad, reason, count):
    good = request("two?")
    code, text = check(exgentic(rows(changed={"one": [bad], "two": [good]})), capsys)
    assert code == 1 and "CANNOT BE GRADED" in text
    assert reason in text and count in text


def test_a_failed_request_is_free_and_counted(exgentic, capsys):
    failed = request("one?", None, response_id=None, code=2, span_id="s2")
    sessions = {"one": [request("one?"), failed], "two": [request("two?")]}
    code, text = check(exgentic(rows(changed=sessions)), capsys)
    assert code == 0 and "failed_requests=1" in text


def test_a_repeated_task_and_an_unmatched_job(exgentic, capsys):
    original = {name: [request(f"{name}?")] for name in ("one", "two", "three")}
    changed = {"one": [request("one?")], "two": [request("two?")], "again": [request("two?")]}
    folder = exgentic(rows(original, changed))
    code, text = check(folder, capsys)
    assert code == 0 and "complete, 1 jobs" in text
    assert "repeated_tasks=1" in text and "only original 2, only changed 0" in text
    assert run(folder, listed=[BC]) == 0
    report = capsys.readouterr().out
    assert "repeated tasks 1" in report and "sessions with no task key 0" in report


@pytest.mark.parametrize("revision", [None, "something else"])
def test_the_exgentic_revision_must_be_the_one_in_the_document(exgentic, capsys, revision):
    folder = exgentic(rows())
    path = folder / "external" / "exgentic-v2" / "REVISION"
    path.unlink() if revision is None else path.write_text(revision)
    assert run(folder, "--check", listed=[BC]) == 1
    assert "Stopped" in capsys.readouterr().err


def test_a_failed_read_is_not_repeated(exgentic, monkeypatch, capsys):
    reads = []

    def fail(folder, app):
        reads.append(app)
        raise ValueError("broken")

    monkeypatch.setattr("validation.load.read_exgentic", fail)
    comparisons, _ = load(exgentic(rows()) / "external", [BC, replace(BC, name="second")])
    assert reads == ["browsecompplus"]
    assert all("broken" in c.problem for c in comparisons)


def test_only_the_open_applications_are_accepted(tmp_path):
    other = replace(ITEM, app="shop")
    with pytest.raises(ValueError, match="not one of the open applications"):
        load(tmp_path / "nothing", [other])


def test_a_locked_application_is_refused_before_reading(tmp_path):
    locked = Listed("t", "telecom", "model", "tau2", "a.json", "b.json", (), 4, 1)
    with pytest.raises(LockedApplication):
        load(tmp_path / "nothing", [locked])
