"""Tests of the grader on artificial results with known answers."""

from dataclasses import replace

import numpy as np
import pytest

from foresight import grader
from foresight.grader import (
    CHANGED_VERSIONS,
    Checks,
    JobResult,
    NoChange,
    Scores,
    check_no_change,
    format_overall,
    format_report,
    format_sensitivity,
    grade,
    grade_versions,
    judge_overall,
    leave_one_out,
    version_checks,
)
from foresight.predictor import JobEstimate, Prediction
from test_app.versions import VERSIONS


def results(bias=1.2, noise=0.1, count=25, types=("agent", "chatbot"), seed=1):
    """Jobs of many sizes. Each real cost is the estimate times bias, give or take noise."""
    generator = np.random.default_rng(seed)
    made = []
    for app_type in types:
        for n in range(count):
            simple = int(10_000_000 * 25 ** (n / max(count - 1, 1)))
            actual = int(simple * bias * np.exp(generator.normal(0, noise)))
            job = JobEstimate(app_type, f"j{n:02}", simple, simple, False)
            made.append(JobResult(job, actual))
    return made


def quick(made, **settings):
    return grade(made, picks=200, draws=100, **settings)


def test_steady_bias_with_modest_noise_passes():
    result = quick(results(bias=1.2, noise=0.08))
    assert result.passed is True
    assert result.main_scores.simple_bias < -0.1


def test_perfect_estimate_with_much_noise_fails_the_second_check():
    result = quick(results(bias=1.0, noise=0.3, seed=4))
    assert result.passed is False
    assert not version_checks(result.main_scores).never_much_worse


def test_very_noisy_costs_fail_the_accuracy_criterion():
    result = quick(results(bias=1.2, noise=0.9, seed=2))
    assert result.passed is False
    assert not version_checks(result.main_scores).accurate


def scores(share=0.9, foresight=0.04, simple=0.08):
    return Scores(share, foresight, simple, 0.5, 0.0)


@pytest.mark.parametrize(
    ("share", "foresight", "simple", "checks"),
    [
        (0.80, 0.05, 0.06, Checks(True, True, True)),
        (0.799, 0.05, 0.06, Checks(False, True, False)),
        (1.0, 0.05, 0.05, Checks(True, True, False)),  # A tie is not an improvement.
        (1.0, 0.07, 0.05, Checks(True, True, False)),  # Exactly 2 points worse passes.
        (1.0, 0.0701, 0.05, Checks(True, False, False)),
    ],
)
def test_checks_of_one_version(share, foresight, simple, checks):
    assert version_checks(scores(share, foresight, simple)) == checks


def six(**changes):
    """Six good versions, except those given."""
    made = {name: scores() for name in CHANGED_VERSIONS}
    return made | {name.replace("_", "-"): value for name, value in changes.items()}


def test_overall_covers_every_changed_version():
    assert set(CHANGED_VERSIONS) == set(VERSIONS) - {"original"}


@pytest.mark.parametrize(
    ("versions", "passed"),
    [
        (six(), True),
        ({name: scores(foresight=0.06, simple=0.05) for name in CHANGED_VERSIONS}, False),
        ({name: scores(foresight=0.05, simple=0.05) for name in CHANGED_VERSIONS}, False),
        # Only check 2 fails in one version; the average is still better.
        (six(opus_5_6=scores(foresight=0.08, simple=0.05)), False),
        (six(opus_5_6=scores(share=0.79)), False),
        (six(opus_5_6=scores(foresight=0.07, simple=0.05)), True),
        # Slightly worse in five versions, carried by one very poor simple estimate.
        (
            {name: scores(foresight=0.05, simple=0.04) for name in CHANGED_VERSIONS}
            | {"opus-5-6": scores(foresight=0.05, simple=0.50)},
            True,
        ),
    ],
)
def test_overall_rule(versions, passed):
    assert judge_overall(versions).passed is passed


@pytest.mark.parametrize("absent", [{}, {"opus-5-6": None}])
def test_no_overall_result_without_every_version(absent):
    versions = six() | absent
    if not absent:
        del versions["opus-5-6"]
    overall = judge_overall(versions)
    assert overall.passed is None and overall.missing == ["opus-5-6"]


def test_arithmetic_of_one_sample(monkeypatch):
    sampled = {("agent", f"j{n}") for n in range(3)}
    made = [
        JobResult(
            JobEstimate("agent", f"j{n}", 100, 1000 if n < 3 else 100, False),
            9999 if n < 3 else 125,
        )
        for n in range(8)
    ]
    monkeypatch.setattr(grader, "choose_sample", lambda *args: sampled)
    for high, covered in ((650, 1.0), (620, 0.0)):
        monkeypatch.setattr(
            grader, "predict", lambda *args: Prediction(600, 550, high, {"agent": 600}, {})
        )
        [size] = grade(made, picks=1, sample_sizes=(3,)).sizes
        assert size.scores.foresight_error == pytest.approx(0.04)
        assert size.scores.simple_bias == pytest.approx(-0.20)
        assert size.scores.simple_error == pytest.approx(0.20)
        assert size.change_error == pytest.approx(0.05)
        assert size.share_in_range == covered


def test_exactly_ten_percent_is_close_and_errors_keep_their_sign():
    scores = grader._scores([((110 - 100) / 100, -0.2), ((90 - 100) / 100, 0.1), (0.1001, -0.2)])
    assert scores.share_close == pytest.approx(2 / 3)
    assert scores.simple_share_close == pytest.approx(1 / 3)
    assert scores.foresight_error == pytest.approx((0.1 + 0.1 + 0.1001) / 3)
    assert scores.simple_error == pytest.approx(0.5 / 3)
    assert scores.simple_bias == pytest.approx(-0.1)


def test_exact_estimate_error_for_a_steady_bias():
    result = quick(results(bias=1.25, noise=0))
    for size in result.sizes:
        assert size.scores.foresight_error == pytest.approx(0, abs=1e-6)
        assert size.scores.simple_bias == pytest.approx(-0.2, abs=1e-6)
        assert size.share_in_range > 0.0
        # Change: predicted and actual differ by nothing.
        assert size.change_error == pytest.approx(0, abs=1e-6)
    assert set(result.sizes[0].by_type) == {"agent", "chatbot"}


def test_predictor_sees_only_sampled_costs(monkeypatch):
    seen = []
    real = grader.predict

    def spy(jobs, measured, rng, draws):
        assert all(type(job) is JobEstimate for job in jobs)
        prediction = real(jobs, measured, rng, draws)
        seen.append((dict(measured), prediction))
        return prediction

    monkeypatch.setattr(grader, "predict", spy)
    made = results()
    grade(made, picks=1, sample_sizes=(10,), draws=50)
    [(measured, first)] = seen
    assert len(measured) == 20
    changed = [
        r if r.estimate.key in measured else replace(r, actual_cost=r.actual_cost * 7)
        for r in made
    ]
    grade(changed, picks=1, sample_sizes=(10,), draws=50)
    assert seen[1] == (measured, first)


def test_same_seed_same_grade_in_any_order_and_same_samples_for_every_version(monkeypatch):
    made = results()
    assert quick(made, seed=3) == quick(made[::-1], seed=3)
    assert quick(made, seed=3).sizes != quick(made, seed=4).sizes

    samples = []
    real = grader.choose_sample

    def spy(*args):
        samples.append(real(*args))
        return samples[-1]

    monkeypatch.setattr(grader, "choose_sample", spy)
    grade(made, picks=5, sample_sizes=(10,), draws=50)
    # The estimates change unevenly, but the size groups use the original cost.
    other_version = [
        JobResult(
            replace(r.estimate, simple_estimate=r.estimate.simple_estimate * (1 + n * 7 % 5)),
            r.actual_cost * 2,
        )
        for n, r in enumerate(made)
    ]
    grade(other_version, picks=5, sample_sizes=(10,), draws=10)
    assert samples[:5] == samples[5:]


@pytest.mark.parametrize(("count", "available"), [(15, True), (14, False)])
def test_a_size_needs_five_unseen_jobs_of_every_type(count, available):
    made = results(count=25, types=("agent",)) + results(count=count, types=("chatbot",))
    result = quick(made)
    sizes = {size.sample_size: size for size in result.sizes}
    assert (sizes[10].problem is None) is available
    assert "chatbot" in sizes[15].problem
    assert (result.passed is None) is not available
    report = format_report(result, "test")
    assert ("CANNOT BE JUDGED" in report) is not available
    assert "Not available" in report


def test_main_size_not_tried_cannot_be_judged():
    result = quick(results(), sample_sizes=(3,))
    assert result.passed is None
    assert "was not tried" in format_report(result, "test")


def test_version_without_changes():
    made = [
        JobResult(replace(r.estimate, unchanged=True), r.estimate.original_cost)
        for r in results()
    ]
    result = grade(made)
    assert result.passed is None and result.sizes == []
    assert result.no_change == NoChange(predicted_change=0, actual_change=0)
    assert "Predicted change in cost: $0.0000" in format_report(result, "original")
    assert leave_one_out({"original": made}).passed is None
    with pytest.raises(ValueError, match="not a no-change"):
        check_no_change(results())


def test_one_unchanged_type_needs_no_sample():
    unchanged = [
        JobResult(replace(r.estimate, unchanged=True), r.estimate.original_cost)
        for r in results(count=4, types=("pipeline",))
    ]
    result = quick(results() + unchanged)
    assert result.passed is not None
    assert result.sizes[2].by_type["pipeline"].foresight_error == 0


def test_flagged_and_drifted_jobs_are_listed():
    made = results()
    made[0] = replace(made[0], original_flags=("CUT OFF",))
    made[1] = replace(made[1], flags=("REFUSED", "job incomplete"), drifted=True)
    result = quick(made)
    assert result.original_flagged == ["agent/j00: CUT OFF"]
    assert result.flagged == ["agent/j01: REFUSED, job incomplete"]
    assert result.drifted == ["agent/j01"]
    report = format_report(result, "test")
    assert "Jobs flagged on the original: 1" in report
    assert "  agent/j00: CUT OFF" in report
    assert "failed" not in report


def test_report_of_one_version_gives_no_overall_result():
    report = format_report(quick(results(noise=0.05)), "test")
    assert "THIS VERSION'S OWN CHECKS: MET" in report
    assert "would have passed" in report
    assert "PASS" not in report and "FAIL" not in report


def test_no_bias_wording():
    report = format_report(quick(results(bias=1.0, noise=0)), "test")
    assert "with no bias" in report and "too low" not in report


def versions(**settings):
    return {name: results(**settings) for name in CHANGED_VERSIONS}


def test_grading_all_versions():
    grades = grade_versions(versions(noise=0.05), picks=50, draws=10)
    report = format_overall(grades)
    assert report.startswith("OVERALL RESULT: PASS")
    assert "Of the 6 graded, 6 would have passed" in report
    assert grades["opus-5-6"] == grades["combined-change"]
    del grades["opus-5-6"]
    assert format_overall(grades).startswith("OVERALL RESULT: NONE")


def test_versions_must_cover_the_same_jobs():
    made = versions()
    made["opus-5-6"] = made["opus-5-6"][1:]
    with pytest.raises(ValueError, match="same jobs"):
        grade_versions(made, picks=5)
    with pytest.raises(ValueError, match="same jobs"):
        leave_one_out(made, picks=5)


def decided_by_one_job():
    made = results(bias=1.2, noise=0.05, types=("agent",))
    # One very large job that costs far more than estimated.
    made[-1] = replace(made[-1], actual_cost=made[-1].actual_cost * 5)
    return made


def test_leave_one_out_finds_the_job_that_decides():
    check = leave_one_out({"test": decided_by_one_job()}, picks=100)
    assert check.passed is False and check.overall is False
    assert check.removals == 25
    assert check.changed_by == ["agent/j24"]
    full, low, high = check.shares["test"]
    assert low <= full < high
    report = format_sensitivity(check)
    assert "agent/j24" in report and "can be chance" in report
    assert f"{full:.1%} with all jobs; {low:.1%} to {high:.1%}" in report


def test_leave_one_out_of_the_overall_result():
    made = {name: results(noise=0.05, types=("agent",)) for name in CHANGED_VERSIONS}
    made["opus-5-6"] = decided_by_one_job()
    check = leave_one_out(made, picks=50)
    assert check.overall and check.passed is False
    assert check.changed_by == ["agent/j24"]
    assert set(check.shares) == set(CHANGED_VERSIONS)


def test_workers_do_not_change_results():
    made = versions(noise=0.2, count=17, types=("agent",))
    assert grade_versions(made, picks=20, draws=10, workers=2) == grade_versions(
        made, picks=20, draws=10
    )
    assert leave_one_out(made, picks=20, workers=2) == leave_one_out(made, picks=20)


def test_leave_one_out_with_too_few_jobs():
    check = leave_one_out({"test": results(count=15, types=("agent",))}, picks=20)
    assert len(check.not_judged_without) == 15 and check.changed_by == []
    assert "cannot be judged: 15" in format_sensitivity(check)
    assert leave_one_out({"test": results(count=8)}, picks=20).removals == 0


@pytest.mark.parametrize(
    ("made", "picks", "message"),
    [([], 10, "no results"), (results(), 0, "one random sample"), (results(bias=0), 10, "above zero")],
)
def test_bad_results_are_refused(made, picks, message):
    with pytest.raises(ValueError, match=message):
        grade(made, picks=picks)
