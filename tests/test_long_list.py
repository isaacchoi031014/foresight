"""Tests of the long-list importer and grader, on artificial files only."""

import json
import pathlib
import shutil

import numpy as np
import pytest

from foresight.importers import mini_swe
from foresight.list_prices import LIST_PRICES
from foresight.locked import LockedApplication
from foresight.trace import TieredPrice
from validation import long_list

JOBS = 40
MODELS = dict(
    zip(
        (long_list.ORIGINAL, *long_list.CHANGED),
        (
            "claude-opus-4-5-20251101", "claude-haiku-4-5-20251001", "claude-sonnet-4-5-20250929",
            "claude-opus-4-6", "deepseek/deepseek-v3.2", "gemini-3-flash-preview",
            "gemini-3-pro-preview", "z-ai/glm-5", "gpt-5.2-2025-12-11", "gpt-5-mini-2025-08-07",
            "moonshotai/kimi-k2.5", "minimax/minimax-m2.5",
        ),
    )
)  # fmt: skip
EXPECTED = dict.fromkeys(long_list.CHANGED, JOBS)


def chat(model, tokens_in, tokens_out=7, **usage):
    usage = {
        "prompt_tokens": tokens_in, "completion_tokens": tokens_out,
        "total_tokens": tokens_in + tokens_out,
        "completion_tokens_details": {"reasoning_tokens": 1},
        "prompt_tokens_details": {"cached_tokens": 1, "cache_creation_tokens": 1},
    } | usage  # fmt: skip
    return {
        "role": "assistant",
        "extra": {"response": {"id": "r", "model": model, "usage": usage}},
    }


def responses(model, tokens_in, tokens_out=7):
    usage = {
        "input_tokens": tokens_in, "output_tokens": tokens_out,
        "total_tokens": tokens_in + tokens_out, "input_tokens_details": {"cached_tokens": 1},
    }  # fmt: skip
    return {"object": "response", "id": "r", "model": model, "status": "completed", "usage": usage}


REJECTED = {"role": "user", "extra": {"interrupt_type": "FormatError"}}


def write_job(folder, job, messages, *, api_calls=None, status="Submitted", step_limit=250):
    stored = sum("extra" in m and "response" in m["extra"] or "object" in m for m in messages)
    data = {
        "instance_id": job,
        "info": {
            "model_stats": {"instance_cost": 123.456, "api_calls": api_calls or stored},
            "config": {
                "agent": {
                    "system_template": "s", "instance_template": "i",
                    "step_limit": step_limit, "cost_limit": 3,
                },
                "model": {"model_name": folder.name},
            },
            "mini_version": "2.1.0",
            "exit_status": status,
        },
        "messages": messages,
    }  # fmt: skip
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{job}.traj.json").write_text(json.dumps(data))


def make_records(data, *, noise=0.0, jobs=JOBS):
    assert MODELS == long_list.EXPECTED_MODELS
    """All 12 versions. A changed job reads about twice what the original job reads."""
    generator = np.random.default_rng(0)
    for version, model in MODELS.items():
        make = responses if model.startswith("gpt") else chat
        factor = 1 if version == long_list.ORIGINAL else 2
        for n in range(jobs):
            tokens = int(1000 * (n + 1) * factor * np.exp(generator.normal(0, noise)))
            write_job(data / "external" / "mini-swe" / version, f"job{n:03}", [make(model, tokens)])


def run(data, *args, **settings):
    settings = {
        "expected": EXPECTED, "min_jobs": 30, "repetitions": 4, "jobs": JOBS,
    } | settings  # fmt: skip
    return long_list.main([*args, "--workers", "1"], data=data, **settings)


# The importer.


def test_both_formats_and_rejected_answers(tmp_path):
    folder = tmp_path / "v"
    write_job(folder, "a", [chat("m", 100), REJECTED, chat("m", 200, 9)], api_calls=3)
    write_job(folder, "b", [responses("g", 50), REJECTED], api_calls=5, status="LimitsExceeded")
    assert mini_swe.extract_version(folder, tmp_path / "t", 1) == "saved 2 jobs"
    table = mini_swe.load_table(tmp_path / "t", "v")
    assert table["a"]["requests"] == [[100, 7, "m", 1], [200, 9, "m", 2]]
    assert table["b"]["requests"] == [[50, 7, "g", 1]]
    assert (table["a"]["stored"], table["a"]["rejected"], table["a"]["api_calls"]) == (2, 1, 3)
    assert len(table["a"]["sha256"]) == 64 and "123.456" not in json.dumps(table)
    counts = long_list.version_counts(table)
    assert (counts["rejected_answers"], counts["mismatched_jobs"]) == (2, 1)
    assert counts["rejected_share"] == pytest.approx(2 / 5)
    assert counts["exits"] == {"LimitsExceeded": 1, "Submitted": 1}
    with pytest.raises(LockedApplication):
        mini_swe.traces(table, "v")
    traces = mini_swe.traces(table, "v", allow_locked=True)
    assert [t.ended_early for t in traces] == [None, "LimitsExceeded"]
    assert {t.app for t in traces} == {"swebench-verified"}


def test_incomplete_requests_and_field_violations_are_counted(tmp_path):
    no_id = chat("m", 10)
    del no_id["extra"]["response"]["id"]
    no_usage = chat("m", 10)
    del no_usage["extra"]["response"]["usage"]
    failed = responses("g", 1) | {"status": "failed", "usage": None}
    messages = [
        no_id,
        no_usage,
        failed,
        chat("m", 0, total_tokens=99),
        chat("m", 10, cache_read_input_tokens=10, cache_creation_input_tokens=1),
        chat("m", 10, completion_tokens_details={"reasoning_tokens": 8}),
    ]
    write_job(tmp_path / "v", "a", messages)
    entry = mini_swe.read_job(tmp_path / "v" / "a.traj.json")
    names = (*mini_swe.MISSING, *mini_swe.VIOLATIONS, "failed", "stored")
    assert [entry[n] for n in names] == [1, 1, 1, 1, 2, 1, 1, 5]


def test_a_table_is_not_replaced_by_less(tmp_path):
    folder, tables = tmp_path / "v", tmp_path / "t"
    write_job(folder, "a", [chat("m", 10)])
    write_job(folder, "b", [chat("m", 10)])
    mini_swe.extract_version(folder, tables, 2)
    (folder / "b.traj.json").write_text("{half")
    assert "cannot be read" in mini_swe.extract_version(folder, tables, 1)
    (folder / "b.traj.json").unlink()
    assert "have no file" in mini_swe.extract_version(folder, tables, 1)
    shutil.rmtree(folder)  # The raw files are deleted after extraction.
    assert "kept" in mini_swe.extract_version(folder, tables, 1)
    assert set(mini_swe.load_table(tables, "v")) == {"a", "b"}


def test_the_prices_of_the_document():
    prices = {
        "claude-opus-4-5-20251101": (5_000, 25_000),
        "claude-haiku-4-5-20251001": (1_000, 5_000),
        "claude-sonnet-4-5-20250929": TieredPrice(200_000, (3_000, 15_000), (6_000, 22_500)),
        "claude-opus-4-6": (5_000, 25_000),
        "deepseek/deepseek-v3.2": (280, 420),
        "gemini-3-flash-preview": (500, 3_000),
        "gemini-3-pro-preview": TieredPrice(200_000, (2_000, 12_000), (4_000, 18_000)),
        "z-ai/glm-5": (1_000, 3_200),
        "gpt-5.2-2025-12-11": (1_750, 14_000),
        "gpt-5-mini-2025-08-07": (250, 2_000),
        "moonshotai/kimi-k2.5": (600, 3_000),
        "minimax/minimax-m2.5": (300, 1_200),
    }
    assert set(prices) == set(long_list.EXPECTED_MODELS.values())
    assert {model: LIST_PRICES[model] for model in prices} == prices


# The command.


def test_rejected_answers_are_left_out_of_costs_and_reported(tmp_path, capsys):
    make_records(tmp_path)
    model = MODELS["gpt-5-mini"]
    folder = tmp_path / "external" / "mini-swe" / "gpt-5-mini"
    run(tmp_path, "--extract")
    tables = tmp_path / "external" / "mini-swe-tokens"
    before = long_list.prepare({v: mini_swe.load_table(tables, v) for v in MODELS},
                               "gpt-5-mini", 30)  # fmt: skip
    write_job(folder, "job000", [responses(model, 2000), REJECTED, REJECTED], api_calls=3)
    capsys.readouterr()
    run(tmp_path, "--extract")
    assert "rejected answers 2 (4.76% of requests)" in capsys.readouterr().out
    after = long_list.prepare({v: mini_swe.load_table(tables, v) for v in MODELS},
                              "gpt-5-mini", 30)  # fmt: skip
    assert (after.changed == before.changed).all()
    assert run(tmp_path, "--grade") == 0
    text = capsys.readouterr().out
    assert "only recorded requests are counted" in text
    assert "rejected answers 2 (4.76% of requests)" in text
    [saved] = (tmp_path / "results").glob("long-list-*.json")
    records = json.loads(saved.read_text())["records"]["gpt-5-mini"]
    assert records["rejected_answers"] == 2
    assert records["rejected_share"] == pytest.approx(2 / 42)


def test_extract_and_check_print_counts_only(tmp_path, capsys):
    make_records(tmp_path)
    original = tmp_path / "external" / "mini-swe" / long_list.ORIGINAL
    write_job(original, "extra", [chat(MODELS[long_list.ORIGINAL], 987654)], step_limit=9)
    assert run(tmp_path, "--extract") == 0
    first = capsys.readouterr().out
    assert run(tmp_path, "--check") == 0
    text = capsys.readouterr().out
    assert text in first
    assert "shared jobs 40" in text and "1 in this version" in text
    assert f"{long_list.ORIGINAL}: 41 jobs (NOT 40 JOBS)" in text
    assert "gpt-5-mini: 40 jobs, 0 without" in text
    assert "step_limit in 1 jobs" in text and "rejected answers 0 (0.00%" in text
    for figure in ("$", "987654", "123.456", "1000", "2000", "error", "cost "):
        assert figure not in text
    assert not (tmp_path / "results").exists()


def test_grading_refusals(tmp_path, capsys, monkeypatch):
    make_records(tmp_path)
    monkeypatch.setattr(long_list, "SHARED_JOBS", None)  # As before it is set.
    monkeypatch.setattr(long_list, "player", None)  # Nothing may be graded.
    run(tmp_path, "--extract")
    capsys.readouterr()

    def refused(message, **settings):
        assert run(tmp_path, "--grade", **settings) == 1
        printed = capsys.readouterr()
        assert message in printed.err + printed.out
        assert "$" not in printed.out and not (tmp_path / "results").exists()

    refused("SHARED_JOBS", expected=None)
    refused("40 jobs are shared, not 41", expected=EXPECTED | {"gpt-5-mini": 41})
    refused("the table has 40 jobs, not 500", jobs=500)
    refused("Only 40 jobs are shared", min_jobs=475)
    table = tmp_path / "external" / "mini-swe-tokens" / "gpt-5-mini.json"
    saved = table.read_text()
    table.write_text(saved.replace("gpt-5-mini-2025-08-07", "gpt-unknown"))
    refused("the records name gpt-unknown, not gpt-5-mini-2025-08-07")
    # The original's model is checked too.
    original = tmp_path / "external" / "mini-swe-tokens" / f"{long_list.ORIGINAL}.json"
    kept = original.read_text()
    original.write_text(kept.replace("claude-opus-4-5-20251101", "claude-opus-4-6"))
    table.write_text(saved)
    refused("not claude-opus-4-5-20251101")
    original.write_text(kept)
    table.write_text(saved.replace('"missing_usage": 0', '"missing_usage": 1', 1))
    refused("missing_usage")
    table.unlink()
    refused("no table for gpt-5-mini")


@pytest.mark.parametrize("name", long_list.TOKEN_PROBLEMS)
@pytest.mark.parametrize("version", [long_list.ORIGINAL, "gpt-5-mini"])
def test_a_token_problem_stops_grading_unless_its_count_is_accepted(
    tmp_path, capsys, monkeypatch, name, version
):
    make_records(tmp_path)
    run(tmp_path, "--extract")
    path = tmp_path / "external" / "mini-swe-tokens" / f"{version}.json"
    data = json.loads(path.read_text())
    entry = data["jobs"]["job000"]
    entry["api_calls" if name == "mismatched_jobs" else name] += 1
    path.write_text(json.dumps(data))
    capsys.readouterr()
    with monkeypatch.context() as patched:
        patched.setattr(long_list, "player", None)  # Nothing may be graded.
        for accepted in ({}, {version: {name: 2}}, {"glm-5-high": {name: 1}}):
            assert run(tmp_path, "--grade", accepted=accepted) == 1
            text = capsys.readouterr().out
            assert f"{version}: {name} 1 is not accepted" in text and "$" not in text
    assert not (tmp_path / "results").exists()
    assert run(tmp_path, "--grade", accepted={version: {name: 1}}) == 0


def test_an_assistant_message_without_a_response_is_counted(tmp_path):
    silent = {"role": "assistant", "content": "x"}
    write_job(tmp_path / "v", "a", [chat("m", 10), silent, REJECTED], api_calls=2)
    entry = mini_swe.read_job(tmp_path / "v" / "a.traj.json")
    assert (entry["missing_response"], entry["rejected"], entry["stored"]) == (1, 1, 1)
    counts = long_list.version_counts({"a": entry})
    assert counts["mismatched_jobs"] == 0  # 2 reported = 1 stored + 1 rejected.


def test_a_table_that_reads_back_differently_is_not_saved(tmp_path, monkeypatch):
    write_job(tmp_path / "v", "a", [chat("m", 10)])
    real = pathlib.Path.write_text

    def damaged(path, text, **kwargs):
        if path.suffix == ".tmp":
            text = text.replace("[[10,", "[[11,")
        return real(path, text, **kwargs)

    monkeypatch.setattr(pathlib.Path, "write_text", damaged)
    assert "NOT saved" in mini_swe.extract_version(tmp_path / "v", tmp_path / "t", 1)
    assert not (tmp_path / "t" / "v.json").exists()


def test_cost_and_simple_estimate_by_hand(tmp_path):
    original = [chat(MODELS[long_list.ORIGINAL], 1_000, 10),
                chat(MODELS[long_list.ORIGINAL], 250_000, 20)]  # fmt: skip
    changes = {
        "claude-4-5-sonnet-high": [chat(MODELS["claude-4-5-sonnet-high"], 201_000, 30)],
        "gpt-5-mini": [responses(MODELS["gpt-5-mini"], 500, 40)],
    }
    write_job(tmp_path / long_list.ORIGINAL, "a", original)
    for version, messages in changes.items():
        write_job(tmp_path / version, "a", messages)
    for version in (long_list.ORIGINAL, *changes):
        mini_swe.extract_version(tmp_path / version, tmp_path / "t", 1)
    tables = {
        v: mini_swe.load_table(tmp_path / "t", v) for v in (long_list.ORIGINAL, *changes)
    }
    sonnet = long_list.prepare(tables, "claude-4-5-sonnet-high", 1)
    assert sonnet.original[0, 0] == 251_000 * 5_000 + 30 * 25_000
    # The second request is above 200,000 input tokens: the long price.
    assert sonnet.simple[0, 0] == 1_000 * 3_000 + 10 * 15_000 + 250_000 * 6_000 + 20 * 22_500
    assert sonnet.changed[0, 0] == 201_000 * 6_000 + 30 * 22_500
    mini = long_list.prepare(tables, "gpt-5-mini", 1)
    assert mini.simple[0, 0] == 251_000 * 250 + 30 * 2_000
    assert mini.changed[0, 0] == 500 * 250 + 40 * 2_000


def test_the_expected_shared_jobs_when_set():
    if long_list.SHARED_JOBS is None:
        pytest.skip("Not set yet.")
    assert set(long_list.SHARED_JOBS) == set(long_list.CHANGED)
    assert all(count >= 475 for count in long_list.SHARED_JOBS.values())


def test_grading_works_only_once(tmp_path, capsys):
    make_records(tmp_path, noise=0.3)
    run(tmp_path, "--extract")
    shutil.rmtree(tmp_path / "external" / "mini-swe")  # Grading needs only the tables.
    capsys.readouterr()
    assert run(tmp_path, "--grade") == 0
    text = capsys.readouterr().out
    [saved] = (tmp_path / "results").glob("long-list-*.json")
    assert saved.with_suffix(".txt").read_text() == text
    complete = json.loads(saved.read_text())
    assert set(complete["seeds"]) == {"0", "1", "2"} and len(complete["tables_sha256"]) == 12
    assert {"list_prices.py", "baseline.py", "trace.py", "predictor.py"} <= set(
        complete["code_sha256"]
    )
    judgement = complete["seeds"]["0"]["judgement"]
    assert {"clearly_good", "clearly_honest", "unseen_errors"} <= set(judgement)
    for wording in (
        "by more than 5 points", "Average errors over the comparisons", "about 400 of 500",
        "For information only", "Criterion 3 is easy", "one application than to 11",
        "recorded costs are too low", "unofficial source", "balanced across size groups",
    ):  # fmt: skip
        assert wording in text
    assert text.count("by this test.") == 1  # Only the claim of the normal limit.
    summary = complete["seeds"]["0"]["summaries"][0]
    assert set(summary) == set(long_list.METHODS)
    assert summary["fixed 150"]["jobs"] == JOBS and "successes" not in summary["v1"]
    assert "OVERALL RESULT:" in text and "The stopping rule" in text and "Seed 2" in text
    assert run(tmp_path, "--grade") == 1
    assert "already exists" in capsys.readouterr().err


def test_the_main_run_uses_100_jobs_and_the_normal_limit_more(tmp_path):
    make_records(tmp_path, noise=1.0, jobs=300)
    run(tmp_path, "--extract")
    folder = tmp_path / "external" / "mini-swe-tokens"
    tables = {v: mini_swe.load_table(folder, v) for v in MODELS}
    jobs = long_list.prepare(tables, "gpt-5-mini", 30)
    found = long_list.player((jobs, 0, 2))
    assert set(found) == set(long_list.METHODS)
    assert list(found["v2"]["jobs"]) == [100, 100]
    assert list(found["fixed 150"]["jobs"]) == [150, 150]
    assert all(found["normal"]["jobs"] > 100)


# The criteria, at their boundaries.


def summary(*, close=800, inside=850, error=0.05, simple=0.20, successes=500, right=450):
    ranged = {
        "repetitions": 1000, "close": close, "inside": inside, "error": error,
        "unseen_error": 2 * error, "successes": successes, "right": right,
    }  # fmt: skip
    # Every other method has clearly different figures, so reading the wrong one shows.
    found = {
        method: {
            "repetitions": 1000, "close": 10 + i, "inside": 20 + i, "error": 0.30 + i / 100,
            "unseen_error": 0.60 + i / 100, "successes": 40 + i, "right": 5 + i,
        }
        for i, method in enumerate(long_list.METHODS)
    }  # fmt: skip
    found["v2"] = dict(ranged)
    # Success reports are right in 90%, other predictions within 10% in 70%.
    found["normal"] = {
        "repetitions": 1000, "close": 780, "inside": 700, "error": 0.25,
        "unseen_error": 0.45, "successes": 400, "right": 360,
    }  # fmt: skip
    found["simple"] |= {"error": simple, "unseen_error": 3 * simple}
    return found


def judge(good, bad=None, count=0):
    return long_list.judge([good] * (11 - count) + [bad] * count)


def test_8_of_11_accurate_and_9_of_11_honest_pass():
    low_close, low_inside = summary(close=799), summary(inside=849)
    assert judge(summary(), low_close, 3)["met"]["1"]
    assert not judge(summary(), low_close, 4)["met"]["1"]
    assert judge(summary(), low_inside, 2)["met"]["2"]
    assert not judge(summary(), low_inside, 3)["met"]["2"]
    assert judge(summary())["passed"] is True  # Exactly 80% and 85% count.
    assert not judge(summary(error=0.2, simple=0.2))["met"]["3"]  # Strictly smaller.
    assert long_list.judge([summary()] * 10)["passed"] is None


def test_judge_averages_each_method_and_both_errors():
    verdict = judge(summary())
    assert verdict["errors"]["v2"] == pytest.approx(0.05)
    assert verdict["errors"]["v1"] == pytest.approx(0.35)
    assert verdict["unseen_errors"]["v2"] == pytest.approx(0.10)
    assert verdict["unseen_errors"]["average"] == pytest.approx(0.67)
    text = "\n".join(long_list._criteria(verdict))
    assert "5.0% (jobs not run 10.0%), simple estimate 20.0% (jobs not run 60.0%)" in text


def test_narrow_pass():
    clear = summary(close=900, inside=950)
    assert judge(clear)["narrow"] is False
    assert long_list._verdict(judge(clear)) == ["PASS"]
    near = summary(close=850, inside=950)  # Exactly 5 points above is still inconclusive.
    assert judge(clear, near, 3)["narrow"] is False  # 8 clear ones remain.
    accuracy = judge(clear, near, 4)
    assert (accuracy["narrow"], accuracy["clearly_good"], accuracy["clearly_honest"]) == (
        True, 7, 11,
    )  # fmt: skip
    assert long_list._verdict(accuracy) == [
        "PASS (narrow). Accuracy: 11 of 11 comparisons met the condition, 7 of them by more "
        "than 5 points (8 needed for a clear pass). Range: 11 of 11 met it, 11 by more than "
        "5 points (9 needed)."
    ]
    ranged = long_list._verdict(judge(clear, summary(close=900, inside=900), 3))
    assert "above 90%" in ranged[1] and ranged[2] == "The accuracy criterion was met clearly."
    both = long_list._verdict(judge(summary()))
    assert len(both) == 2 and "not that the range is faulty" in both[1]


def test_a_fail_lists_what_is_just_below():
    low = summary(close=750, inside=799)  # 5 points below; 5.1 points below.
    pairs = [(long_list.listed("glm-5-high"), low), (long_list.listed("gpt-5-mini"), summary())]
    assert long_list._just_below(pairs) == [
        "Below a threshold by 5 points or less (the result remains a FAIL):",
        "  glm-5-high: within 10% 75.0% (needs 80%)",
    ]
    assert long_list._just_below(pairs[1:]) == []
    assert long_list._verdict(judge(summary(close=700))) == ["FAIL"]


def test_the_claims_about_other_methods_and_the_rule():
    errors = {"v2": 0.050, "average": 0.054, "v1": 0.044}
    unseen = {"v2": 0.11, "average": 0.12, "v1": 0.09}
    close = long_list._compared(errors, unseen, "average")
    assert "no clear difference" in close and "version 2 11.0%, plain average 12.0%" in close
    apart = long_list._compared(errors, unseen, "v1")
    assert "version 1 had the smaller average error (0.6 points apart)" in apart
    assert "version 2 11.0%, version 1 9.0%" in apart
    assert judge(summary())["stopping_rule"]["supported"]  # 90% with, 70% without.
    unsupported = summary()
    unsupported["normal"]["close"] = 900  # 90% with and without a success report.
    verdict = judge(unsupported)
    assert not verdict["stopping_rule"]["supported"]
    # The main run is judged apart: its figures are still 90% and 70%.
    assert verdict["main_run_rule"]["pooled"] == pytest.approx(0.2)


def test_the_note_on_the_stopping_rule_appears_only_when_it_is_not_supported():
    def text(one):
        for f in one.values():  # The table also needs these figures.
            f |= {"jobs": 100, "measured_share": 0.2, "width": 0.3, "above": 0.05, "below": 0.05}
        names = list(long_list.CHANGED)
        verdict = {"summaries": [one] * 11, "judgement": judge(one)}
        found = {seed: verdict for seed in long_list.holdout.SEEDS}
        return long_list.report(found, names, dict.fromkeys(names, 500))

    unsupported = summary()
    unsupported["normal"]["close"] = 900
    assert "not evidence that the rule fails" in text(unsupported)
    assert "not evidence that the rule fails" not in text(summary())


def test_a_large_file_gives_the_same_entry(tmp_path, monkeypatch):
    make_records(tmp_path)
    path = next((tmp_path / "external" / "mini-swe").rglob("*.traj.json"))
    data = json.loads(path.read_text())
    data["messages"].insert(0, {"role": "user", "content": 'long \\" \\\\ text ' * 5000})
    path.write_text(json.dumps(data))
    whole = mini_swe.read_job(path)
    monkeypatch.setattr(mini_swe, "LARGE_FILE", 0)
    monkeypatch.setattr(mini_swe, "LONG_TEXT", 50_000)
    shortened = json.loads(mini_swe._without_long_texts(path.read_bytes()))
    assert shortened["messages"][0]["content"] == "CUT"
    assert shortened["messages"][1:] == data["messages"][1:]
    assert mini_swe.read_job(path) == whole
