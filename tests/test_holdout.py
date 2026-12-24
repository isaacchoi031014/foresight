"""Tests of the holdout grader. Its records are artificial or from the open set."""

import json
from pathlib import Path

import numpy as np
import pytest

from foresight import evaluate, predictor_v2
from foresight.locked import LockedApplication
from foresight.predictor import JobEstimate, size_groups
from validation import holdout
from validation.comparisons import COMPARISONS
from validation.load import load

OP, WORKFLOW = holdout.HOLDOUT[7], holdout.HOLDOUT[6]
MINI = holdout.HOLDOUT[4]
JOBS = 82


def write_file(path, model, *, domain="telecom", factor=1.0, noise=0.0, seed=0, jobs=JOBS, runs=4):
    """A tau2 file. Job n reads about 1,000 * (n + 1) tokens, times factor."""
    generator = np.random.default_rng(seed)

    def tokens(job):
        return int(1000 * (job + 1) * factor * np.exp(generator.normal(0, noise)))

    simulations = [
        {
            "task_id": str(job),
            "trial": run,
            "termination_reason": "user_stop",
            "messages": [
                {
                    "role": "assistant",
                    "usage": {"prompt_tokens": tokens(job), "completion_tokens": 0},
                }
            ],
        }
        for job in range(jobs)
        for run in range(runs)
    ]
    data = {
        "info": {"environment_info": {"domain_name": domain}, "agent_info": {"llm": model}},
        "tasks": [{"id": str(job)} for job in range(jobs)],
        "simulations": simulations,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def records(folder, listed, **changed):
    """Write the original and changed file of each comparison."""
    for item in listed:
        domain = holdout.DOMAINS.get(item.changed, "telecom")
        models = dict(item.model_changes)
        old = holdout.GPT_4_1
        write_file(folder / "external" / "tau2" / item.original, old)
        write_file(
            folder / "external" / "tau2" / item.changed,
            models.get(old, old),
            domain=domain,
            **changed,
        )
    return folder


def run(folder, *args, listed, repetitions=5, jobs=JOBS):
    return holdout.main(
        [*args, "--workers", "1"],
        listed=listed,
        data=folder,
        repetitions=repetitions,
        shared_jobs={item.name: jobs for item in holdout.HOLDOUT},
    )


def test_every_item_is_exactly_as_in_the_document():
    def name(model, app, setup):
        return f"{model}_{app}_{setup}_gpt-4.1-2025-04-14_4trials.json"

    deepseek, gpt = "DeepSeek-V3.2", "gpt-4.1-2025-04-14"
    swe = f"tool_calling / {deepseek}"
    telecom = name(gpt, "telecom", "default")
    sonnet, mini, o4 = (
        "claude-3-7-sonnet-20250219", "gpt-4.1-mini-2025-04-14", "o4-mini-2025-04-16",
    )  # fmt: skip
    assert [(i.original, i.changed, i.model_changes) for i in holdout.HOLDOUT] == [
        (swe, "tool_calling / Kimi-K2.5", ((deepseek, "Kimi-K2.5"),)),
        (swe, f"openai_solo / {deepseek}", ()),
        (swe, f"smolagents_code / {deepseek}", ()),
        (telecom, name(sonnet, "telecom", "default"), ((gpt, sonnet),)),
        (telecom, name(mini, "telecom", "base"), ((gpt, mini),)),
        (telecom, name(o4, "telecom", "default"), ((gpt, o4),)),
        (telecom, name(gpt, "telecom-workflow", "default"), ()),
        (telecom, name(gpt, "telecom", "op"), ()),
    ]
    assert all(i.min_jobs == 80 for i in holdout.HOLDOUT)
    assert [i.runs_per_job for i in holdout.HOLDOUT] == [1] * 3 + [4] * 5
    assert list(holdout.SHARED_JOBS) == [i.name for i in holdout.HOLDOUT]
    assert list(holdout.SHARED_JOBS.values()) == [98, 100, 100, 114, 114, 114, 114, 114]


def test_the_list_is_the_one_in_the_document():
    assert len(holdout.HOLDOUT) == 8 == len({item.name for item in holdout.HOLDOUT})
    assert [item.app for item in holdout.HOLDOUT] == ["swebench"] * 3 + ["telecom"] * 5
    kinds = [item.kind for item in holdout.HOLDOUT]
    assert (kinds.count("model"), kinds.count("agent"), kinds.count("policy")) == (4, 3, 1)
    assert holdout.HOLDOUT[3].original == (
        "gpt-4.1-2025-04-14_telecom_default_gpt-4.1-2025-04-14_4trials.json"
    )
    assert [item.changed.removesuffix("_gpt-4.1-2025-04-14_4trials.json")
            for item in holdout.HOLDOUT[3:]] == [
        "claude-3-7-sonnet-20250219_telecom_default",
        "gpt-4.1-mini-2025-04-14_telecom_base",
        "o4-mini-2025-04-16_telecom_default",
        "gpt-4.1-2025-04-14_telecom-workflow_default",
        "gpt-4.1-2025-04-14_telecom_op",
    ]  # fmt: skip


# Locked records stay locked.


def test_locked_records_are_refused_unless_allowed(tmp_path):
    records(tmp_path, [WORKFLOW])
    with pytest.raises(LockedApplication):
        load(tmp_path / "external", [WORKFLOW])
    [comparison], _ = load(
        tmp_path / "external", [WORKFLOW], allow_locked=True, domains=holdout.DOMAINS
    )
    assert {t.app for t in comparison.changed} == {"telecom"}
    with pytest.raises(LockedApplication):
        evaluate.prepare(comparison, holdout.LIST_PRICES)
    assert evaluate.prepare(comparison, holdout.LIST_PRICES, allow_locked=True).count == JOBS


def test_without_grade_nothing_is_read(tmp_path, capsys, monkeypatch):
    records(tmp_path, [OP])

    def fail(*args, **kwargs):
        raise AssertionError("Records were read.")

    monkeypatch.setattr(holdout, "load", fail)
    assert run(tmp_path, listed=[OP]) == 0
    text = capsys.readouterr().out
    assert "files present" in text and "$" not in text and "%" not in text
    assert not (tmp_path / "results").exists()
    assert run(tmp_path, listed=[WORKFLOW]) == 1
    assert "MISSING" in capsys.readouterr().out


def test_an_ungradable_comparison_shows_no_numbers(tmp_path, capsys, monkeypatch):
    records(tmp_path, [OP])
    write_file(tmp_path / "external" / "tau2" / MINI.changed, holdout.GPT_4_1_MINI, runs=3)
    monkeypatch.setattr(holdout, "play", None)  # Nothing may be graded.
    assert run(tmp_path, "--grade", listed=[OP, MINI]) == 1
    text = capsys.readouterr().out
    assert "cannot be graded" in text and MINI.name in text
    assert "$" not in text and "%" not in text and "error" not in text
    assert not (tmp_path / "results").exists()


def test_grading_saves_the_result_and_works_only_once(tmp_path, capsys):
    records(tmp_path, [OP, WORKFLOW], noise=0.3)
    assert run(tmp_path, "--grade", listed=[OP, WORKFLOW]) == 0
    text = capsys.readouterr().out
    assert "OVERALL RESULT: no verdict" in text and "Seed 2" in text
    assert "Usefulness, telecom" in text and "policy (1)" in text
    [saved] = (tmp_path / "results").glob("holdout-*.json")
    assert saved.with_suffix(".txt").read_text() == text
    assert set(json.loads(saved.read_text())["seeds"]) == {"0", "1", "2"}

    assert run(tmp_path, "--grade", listed=[OP, WORKFLOW]) == 1
    printed = capsys.readouterr()
    assert "already exists" in printed.err and not printed.out


# Grading.


def jobs_from(tmp_path, listed, **changed):
    records(tmp_path, [listed], **changed)
    ready, problems, _ = holdout._prepare(tmp_path / "external", [listed], allow_locked=True)
    assert not problems
    return ready[listed.name]


def test_a_perfect_prediction(tmp_path):
    # Every changed run costs exactly 1.5 times its original.
    jobs = jobs_from(tmp_path, OP, factor=1.5)
    summary = holdout.summarise(holdout.play((jobs, 0, 5)))
    v2 = summary["v2"]
    # 82 jobs: half is 41, so the first step with enough jobs is 50.
    assert v2["jobs"] == 50
    assert (v2["successes"], v2["right"], v2["inside"], v2["close"]) == (5, 5, 5, 5)
    for method in ("v2", "fixed 30", "fixed 75", "v1", "v1 30"):
        assert summary[method]["error"] == pytest.approx(0, abs=1e-9)
    assert summary["fixed 30"]["successes"] == 0  # Too few jobs to report success.
    assert summary["fixed 75"]["jobs"] == 75
    # The simple estimate is 1/1.5 of the true cost for the jobs not run.
    share = summary["simple"]["measured_share"]
    assert summary["simple"]["error"] == pytest.approx((1 - share) / 3, rel=0.02)


def test_all_comparisons_of_an_application_sample_the_same_jobs(tmp_path, monkeypatch):
    asked = []
    real = holdout.run_adaptively

    def watch(estimates, run_jobs, *args, **kwargs):
        def seen(keys):
            asked[-1].extend(keys)
            return run_jobs(keys)

        asked.append([])
        return real(estimates, seen, *args, **kwargs)

    monkeypatch.setattr(holdout, "run_adaptively", watch)
    first = jobs_from(tmp_path / "a", OP, factor=1.5)
    second = jobs_from(tmp_path / "b", WORKFLOW, noise=1.0)
    holdout.play((first, 0, 3))
    one, asked[:] = list(asked), []
    holdout.play((second, 0, 3))
    for a, b in zip(one, asked):
        shortest = min(len(a), len(b))
        assert a[:shortest] == b[:shortest]
    assert one[0] != one[1]  # Each repetition has its own order.


def test_an_unexpected_stop_is_an_error(tmp_path, monkeypatch):
    jobs = jobs_from(tmp_path, OP)
    monkeypatch.setattr(holdout, "ALLOWED_STOPS", ("job limit",))
    with pytest.raises(RuntimeError, match="unexpected reason"):
        holdout.play((jobs, 0, 1))


def test_a_job_count_that_differs_stops_before_grading(tmp_path, capsys, monkeypatch):
    records(tmp_path, [OP])
    monkeypatch.setattr(holdout, "play", None)  # Nothing may be graded.
    assert run(tmp_path, "--grade", listed=[OP], jobs=JOBS + 1) == 1
    text = capsys.readouterr().out
    assert f"{JOBS} jobs are shared, not {JOBS + 1}" in text
    assert "$" not in text and "%" not in text and "error" not in text
    assert "Records:" in text and "ended early: none" in text
    assert not (tmp_path / "results").exists()


def test_records_and_code_are_saved_and_printed(tmp_path, capsys):
    records(tmp_path, [OP])
    path = tmp_path / "external" / "tau2" / OP.changed
    data = json.loads(path.read_text())
    data["simulations"][0]["termination_reason"] = "max_steps"
    path.write_text(json.dumps(data))
    assert run(tmp_path, "--grade", listed=[OP]) == 0
    text = capsys.readouterr().out
    assert "changed: ended early: max_steps 1; failed requests: not recorded" in text
    assert "unmatched: 0 only in the original, 0 only in the changed version" in text
    assert "Failed requests are counted as free." in text
    assert "always runs exactly 75 jobs" in text and "median width" in text
    [saved] = (tmp_path / "results").glob("holdout-*.json")
    complete = json.loads(saved.read_text())
    assert complete["records"][OP.name]["changed"]["ended_early"] == {"max_steps": 1}
    assert set(complete["code_sha256"]) == {"predictor_v2.py", "holdout.py", "evaluate.py"}
    assert all(len(digest) == 64 for digest in complete["code_sha256"].values())


def test_exactly_10_percent_is_close_and_a_little_more_is_not():
    names = ("jobs", "share", "unseen_error", "success", "inside", "above", "below", "width")
    values = {name: np.zeros(2) for name in names}
    values["error"] = np.array([abs(110 - 100) / 100, 0.1001])
    values["success"] = np.ones(2)
    figures = holdout.summarise({"v2": values})["v2"]
    assert (figures["close"], figures["right"], figures["successes"]) == (1, 1, 2)


def test_a_missing_range_counts_as_outside(tmp_path, monkeypatch):
    jobs = jobs_from(tmp_path, OP, factor=1.5)

    def no_range(estimates, measured):
        found = predictor_v2.estimate(estimates, measured)
        return predictor_v2.Estimate(found.remaining, None, None)

    monkeypatch.setattr(holdout, "estimate", no_range)
    figures = holdout.summarise(holdout.play((jobs, 0, 3)))["fixed 75"]
    assert (figures["inside"], figures["successes"], figures["width"]) == (0, 0, None)


def uneven():
    """100 jobs whose changed costs differ a lot, so version 2 does not succeed."""
    generator = np.random.default_rng(3)
    estimates = [
        JobEstimate("telecom", f"j{n:03}", 1000 + n, 1000 + 50 * n, False) for n in range(100)
    ]
    costs = {
        job.key: int(job.simple_estimate * np.exp(generator.normal(0, 1))) for job in estimates
    }
    return estimates, costs


def test_the_other_methods_on_the_same_sample(monkeypatch):
    estimates, costs = uneven()
    asked = []
    real = holdout.run_adaptively

    def watch(jobs, run_jobs, *args, **kwargs):
        def seen(keys):
            asked.extend(keys)
            return run_jobs(keys)

        return real(jobs, seen, *args, **kwargs)

    monkeypatch.setattr(holdout, "run_adaptively", watch)
    found = holdout._one_repetition("telecom", estimates, costs, 0, 0)

    # The first 75 jobs of the shared order are version 2's sample.
    order = predictor_v2.sampling_order(estimates, evaluate.stream(0, "telecom", holdout.ORDER, 0))
    assert set(asked) == set(predictor_v2.sample_at(order, 75)) and len(asked) == 75
    assert found["fixed 75"] == found["v2"] | {"success": found["fixed 75"]["success"]}

    total = sum(costs.values())
    run_total = sum(costs[k] for k in asked)
    unseen = [job for job in estimates if job.key not in asked]
    top = bottom = 0.0
    for group in size_groups(estimates).values():
        sampled = [job for job in group if job.key in asked]
        weight = (len(group) - len(sampled)) / len(sampled)
        top += weight * sum(costs[job.key] for job in sampled)
        bottom += weight * sum(job.simple_estimate for job in sampled)
    expected = {
        "average": run_total / 75 * 25,
        "v1": top / bottom * sum(job.simple_estimate for job in unseen),
        "simple": sum(job.simple_estimate for job in unseen),
    }
    for method, remaining in expected.items():
        assert found[method]["error"] == pytest.approx(abs(run_total + remaining - total) / total)
        assert found[method]["unseen_error"] == pytest.approx(
            abs(remaining - (total - run_total)) / (total - run_total)
        )


# The criteria, at their boundaries.


def summary(*, successes=600, right=510, inside=850, error=0.04, simple=0.20, close=700):
    ranged = {
        "repetitions": 1000, "successes": successes, "right": right, "inside": inside,
        "close": close, "error": error,
    }  # fmt: skip
    plain = {"repetitions": 1000, "error": 0.08, "close": 500}
    found = {method: dict(ranged if method in holdout.RANGED else plain)
             for method in holdout.METHODS}  # fmt: skip
    found["simple"]["error"] = simple
    return found


def met(summaries):
    return holdout.judge(summaries)["met"]


def test_exactly_at_the_thresholds_passes():
    useful = [summary(successes=501, right=501)] * 4
    verdict = holdout.judge(useful + [summary(successes=0, right=0)] * 4)
    assert verdict["met"] == {"1": True, "2": True, "3": True, "4": True}
    assert verdict["passed"] is True
    assert met([summary()] * 8)["1"]  # 510 of 600 is exactly 85%.


@pytest.mark.parametrize(
    ("summaries", "failed"),
    [
        ([summary(right=509)] * 8, "1"),
        ([summary(successes=0, right=0)] * 8, "13"),
        ([summary()] * 6 + [summary(inside=849)] * 2, "2"),
        ([summary()] * 3 + [summary(successes=500, right=500)] * 5, "3"),
        ([summary(error=0.04, simple=0.04)] * 8, "4"),
    ],
)
def test_each_criterion_can_fail_alone(summaries, failed):
    verdict = holdout.judge(summaries)
    assert [key for key, value in verdict["met"].items() if not value] == list(failed)
    assert verdict["passed"] is False


def test_seven_honest_ranges_are_enough():
    assert met([summary()] * 7 + [summary(inside=0)])["2"]


def test_other_figures_of_the_judgement():
    verdict = holdout.judge([summary(successes=600, right=540, close=700, error=0.076)] * 8)
    assert verdict["close_with_success"] == pytest.approx(0.9)
    assert verdict["close_without_success"] == pytest.approx(160 / 400)
    assert verdict["close_always_75"] == pytest.approx(0.7)
    # The plain average and version 1 are at 8.0%: 0.4 points away.
    assert all(list(verdict["no_clear_difference"].values())[:2])
    assert not any(holdout.judge([summary(error=0.075)] * 8)["no_clear_difference"].values())


@pytest.mark.parametrize(
    ("figures", "pooled", "within", "supported"),
    [
        # With success 90% close, without 80%: both differences are 10 points.
        ([(500, 450, 850)] * 2, 0.10, 0.10, True),
        # Exactly 5 points counts.
        ([(500, 450, 875)] * 2, 0.05, 0.05, True),
        ([(500, 450, 880)] * 2, 0.04, 0.04, False),
        # An easy and a hard comparison: better over all, but not within either.
        ([(900, 891, 990), (100, 50, 500)], 0.941 - 0.549, 0.0, False),
        # No comparison has both outcomes.
        ([(1000, 1000, 1000), (0, 0, 100)], 0.9, None, False),
        ([(0, 0, 500)] * 2, None, None, False),
    ],
)
def test_the_stopping_rule_claim(figures, pooled, within, supported):
    summaries = [summary(successes=s, right=r, close=c) for s, r, c in figures]
    rule = holdout.judge(summaries)["stopping_rule"]
    assert rule["supported"] is supported
    for key, value in (("pooled", pooled), ("within", within)):
        assert rule[key] == (None if value is None else pytest.approx(value, abs=5e-4))
    pairs = list(zip(holdout.HOLDOUT, summaries))
    text = "\n".join(holdout._rule_lines(rule, pairs))
    assert ("could not be tested" in text) is (within is None)
    assert ("NOT SUPPORTED" in text) is not supported


def test_claims_name_the_unreliable_and_the_useless():
    pairs = list(zip(holdout.HOLDOUT, [summary(successes=100, right=84)] * 8))
    text = "\n".join(holdout._claims(holdout.judge([s for _, s in pairs]), pairs))
    assert "only 84 of 100 success reports were right" in text and OP.name in text
    assert "must not be claimed" in text
    assert holdout._near(0.80, 85) and holdout._near(0.55, 50) and not holdout._near(0.56, 50)


# The open records, if they are here.

OPEN = Path(__file__).resolve().parents[1] / "data" / "external" / "tau2"
AIRLINE = [item for item in COMPARISONS if item.app == "airline"][:1]


@pytest.mark.skipif(
    not all((OPEN / n).is_file() for i in AIRLINE for n in (i.original, i.changed)),
    reason="The open records are not here.",
)
def test_the_open_data_path(tmp_path, capsys):
    (tmp_path / "external" / "tau2").mkdir(parents=True)
    for name in (AIRLINE[0].original, AIRLINE[0].changed):
        (tmp_path / "external" / "tau2" / name).symlink_to(OPEN / name)
    assert run(tmp_path, "--open", listed=AIRLINE, repetitions=3) == 0
    assert "OPEN DATA, NOT A HOLDOUT" in capsys.readouterr().out
    assert list((tmp_path / "results").glob("open-holdout-code-*.json"))
    assert not list((tmp_path / "results").glob("holdout-*"))
