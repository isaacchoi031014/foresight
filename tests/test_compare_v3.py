"""Tests of the comparison of versions 2 and 3, on artificial jobs only."""

import numpy as np
import pytest

from foresight import predictor_v2
from foresight.predictor import JobEstimate
from validation import compare_v3, holdout
from validation.compare_v3 import Case, compare, figures, judge, play, ppi


def case(name="a", app="pr-agent", source="open", factor=1.0, count=60, noise=0.2, limit=30):
    rng = np.random.default_rng(5)
    simple = rng.integers(1000, 9000, count)
    changed = (simple * factor * (1 + rng.normal(0, noise, count))).astype(np.int64)
    jobs = tuple((JobEstimate(app, f"{i:03}", int(s), int(s), False),) for i, s in enumerate(simple))
    return Case(name, source, app, jobs, changed[:, None], (20, 30), limit)


def test_version_2_gives_the_figures_of_the_earlier_grader():
    one = case(factor=1.4)
    found = play((one, 50))["largest"]
    jobs = compare_v3.evaluate.Jobs(
        one.app, tuple(j[0].job_id for j in one.estimates), one.estimates,
        one.changed, one.changed, one.changed, one.changed,
    )
    old = holdout.play((jobs, 0, 50), max_jobs=30, fixed=(30,))["v2"]
    assert found["v2: error"] == pytest.approx(old["error"].mean())
    assert found["v2: unseen error"] == pytest.approx(old["unseen_error"].mean())
    assert found["v2: inside"] == pytest.approx(old["inside"].mean())


def test_several_runs_and_steps_as_in_the_holdout_test():
    rng = np.random.default_rng(9)
    simple = rng.integers(1000, 9000, (110, 4))
    changed = (simple * rng.lognormal(0.3, 0.5, (110, 4))).astype(np.int64)
    rows = tuple(
        tuple(JobEstimate("telecom", f"{i:03}", int(v), int(v), False) for v in row)
        for i, row in enumerate(simple)
    )
    one = Case("t", "holdout", "telecom", rows, changed, (30,), 75)
    found = play((one, 40))
    jobs = compare_v3.evaluate.Jobs(
        one.app, tuple(r[0].job_id for r in rows), rows, simple, simple, changed, changed
    )
    old = holdout.play((jobs, 0, 40), max_jobs=75, fixed=(30,))
    assert found["largest"]["jobs"] > 50
    for size, method in (("largest", "v2"), ("30", "fixed 30")):
        for name in ("error", "unseen_error", "inside"):
            mine = found[size][f"v2: {name.replace('_', ' ')}"]
            assert mine == pytest.approx(old[method][name].mean())
    assert found["largest"]["v2: reached"] == pytest.approx(old["v2"]["success"].mean())


def test_a_difference_from_the_published_errors_stops_the_comparison():
    cases = [case("a")]
    results = [play((cases[0], 5))]
    error = results[0]["largest"]["v2: error"]
    compare_v3.check_earlier(cases, results, {"a": error})
    for wrong in ({"a": error + 1e-4}, {"b": error}, {}):
        with pytest.raises(compare_v3.evaluate.Ungradable):
            compare_v3.check_earlier(cases, results, wrong)


def test_version_3_gains_if_the_simple_estimate_is_right_and_follows_a_clear_change():
    right, wrong = play((case(), 200))["30"], play((case(factor=2.0), 200))["30"]
    assert right["simple: error"] < right["v3: error"] < right["v2: error"]
    assert wrong["v3: error"] < 0.1 * wrong["simple: error"]
    assert wrong["v3: error"] == pytest.approx(wrong["v2: error"], rel=0.1)


def test_ppi_by_hand():
    jobs = [JobEstimate("a", str(i), 1, s, False) for i, s in enumerate((1, 2, 3, 4, 8))]
    # Every job costs twice its estimate, so the others (4 and 8) cost 24.
    sample = {("a", "0"): 2, ("a", "1"): 4, ("a", "2"): 6}
    assert ppi(jobs, sample) == pytest.approx(24)


def test_the_figures_by_hand():
    one = case()
    jobs = [row[0] for row in one.estimates]
    costs = {job.key: job.simple_estimate for job in jobs}
    order = predictor_v2.sampling_order(jobs, np.random.default_rng(0))
    sample = {k: costs[k] for k in predictor_v2.sample_at(order, 30)}
    found = figures(jobs, costs, sample)
    assert found["simple: error"] == 0 and found["v3: error"] < 1e-9
    doubled = {k: 2 * v for k, v in costs.items()}
    found = figures(jobs, doubled, {k: doubled[k] for k in sample})
    unseen = sum(v for k, v in costs.items() if k not in sample)
    assert found["simple: signed"] == pytest.approx(-unseen / sum(doubled.values()))
    assert found["simple: unseen error"] == pytest.approx(0.5)


def result(v2, v3, unseen2=0.1, unseen3=0.1):
    row = {f"{m}: error": 0.05 for m in compare_v3.METHODS}
    row |= {"v2: error": v2, "v3: error": v3, "v2: unseen error": unseen2, "v3: unseen error": unseen3}
    return {"30": dict(row), "largest": dict(row)}


def test_the_decision_rule():
    cases = [case("a"), case("b", app="other")]
    good = judge(cases, [result(0.05, 0.04), result(0.05, 0.059)])
    assert good["forward"] and not any(good["clear"].values())
    average = judge(cases, [result(0.05, 0.049), result(0.05, 0.0595)])
    assert not average["conditions"]["not worse on average"] and not average["forward"]
    points = judge(cases, [result(0.05, 0.02), result(0.05, 0.061)])
    assert points["conditions"]["not worse on average"] and not points["forward"]
    relative = judge(cases, [result(0.05, 0.02), result(0.05, 0.05, 0.10, 0.116)])
    assert len(relative["too_much_worse"]) == 2 and not relative["forward"]
    motive = judge(cases, [result(0.05, 0.05), result(0.05, 0.04)])
    assert not motive["conditions"]["better for PR-Agent"]
    one_size = [result(0.05, 0.04), result(0.05, 0.04)]
    one_size[0]["30"]["v3: error"] = one_size[1]["30"]["v3: error"] = 0.055
    assert not judge(cases, one_size)["conditions"]["not worse on average"]


def test_the_whole_comparison_on_artificial_cases():
    cases = [case("a"), case("b", app="other", source="three applications", factor=1.5)]
    results, verdict, stressed, text = compare(cases, 30, 5, 1)
    assert len(results) == 2 and len(stressed) == 6
    assert "GOES FORWARD" in text and "20 jobs, whole list" in text
    # Expensive jobs are not foreseen by the simple estimate. Version 3 keeps part of its error.
    alone = stressed["30 times, nothing else changed"]
    assert alone["simple"] < alone["v3"] < alone["v2"]
    assert stressed["1 times, nothing else changed"]["v3"] == pytest.approx(0)
    many = compare_v3.stress((cases[0], 30, True, 200))
    assert abs(many["v2"]) < 0.04 and many["v3"] < many["v2"] - 0.03
    assert verdict["applications"] == 2


def test_the_theory():
    # At 0 the two errors can be written down: (1 + k) * D against 2 * D for half of a list.
    rng = np.random.default_rng(1)
    z2 = 0.5 * rng.normal(size=400_000) ** 2
    k = z2 / (1 + z2)
    expected = np.sqrt(np.mean((1 + k) ** 2 * z2) / np.mean(4 * z2))
    assert compare_v3.theory(60, 30, 0, 8000)["v3"] == pytest.approx(expected, abs=0.02)
    assert compare_v3.theory(60, 30, 20, 500)["v3"] == pytest.approx(1, abs=0.01)
