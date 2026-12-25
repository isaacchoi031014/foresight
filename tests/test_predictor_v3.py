"""Tests of predictor v3 on artificial jobs with known answers."""

import math

import numpy as np
import pytest

from foresight import predictor_v2, predictor_v3
from foresight.predictor import JobEstimate, size_groups
from foresight.predictor_v2 import StepRun, sample_at, sampling_order
from foresight.predictor_v3 import estimate, fit, run_adaptively, shrink


def jobs_of(count, simple=100, unchanged=False):
    simple = [simple] * count if isinstance(simple, int) else simple
    return [JobEstimate("agent", f"j{i:05}", i + 1, int(simple[i]), unchanged) for i in range(count)]


def sample(jobs, costs, count, seed=0):
    order = sampling_order(jobs, np.random.default_rng(seed))
    return {key: costs[key] for key in sample_at(order, count)}


def random_case(rng):
    """A list with uneven jobs. Some lists make version 2 use its single ratio."""
    count = int(rng.integers(40, 300))
    simple = np.maximum(1, rng.lognormal(8, rng.choice([0.2, 1, 2.5]), count))
    jobs = jobs_of(count, simple)
    factor = rng.lognormal(rng.normal(0, 0.5), rng.choice([0.05, 0.5, 1.5]), count)
    if rng.random() < 0.3:  # Costs that fall as the estimate rises.
        costs = np.maximum(0, simple.max() * factor - simple)
    else:
        costs = simple * factor
    return jobs, {job.key: int(cost) for job, cost in zip(jobs, costs)}


def falling_case(rng):
    """Costs fall steeply as estimates rise, and a few jobs are huge: the line is often extreme."""
    simple = np.maximum(1, rng.lognormal(8, 2.0, 60))
    jobs = jobs_of(60, simple)
    costs = 1e6 / simple**0.5 * rng.lognormal(0, 0.3, 60)
    return jobs, {job.key: int(cost) for job, cost in zip(jobs, costs)}


def test_the_repeated_calculation_is_that_of_version_2():
    rng = np.random.default_rng(1)
    lines = set()
    for _ in range(400):
        jobs, costs = random_case(rng)
        measured = sample(jobs, costs, 30, int(rng.integers(1000)))
        second, again = predictor_v2.estimate(jobs, measured), fit(jobs, measured)
        lines.add(again["line"])
        assert again["prediction"] == pytest.approx(second.remaining, rel=1e-9)
        if second.low is None:
            continue
        # The whole range is rebuilt, so every part of the variance must be right.
        variance = sum(part for part, _ in again["parts"])
        freedom = variance**2 / sum(part**2 / own for part, own in again["parts"])
        spread = math.sqrt(math.log1p(variance / again["prediction"] ** 2))
        factor = math.exp(predictor_v2._t_95(max(freedom, 2.5)) * spread)
        assert second.high == pytest.approx(second.remaining * factor, rel=1e-9)
        assert second.low == pytest.approx(second.remaining / factor, rel=1e-9)
    assert lines == {True, False}  # Both ways of version 2 were tried.


def test_the_variance_of_one_simple_case_by_hand():
    # 60 equal estimates: groups of 36, 15 and 9, of which 18, 8 and 4 are measured.
    jobs = jobs_of(60)
    order = sampling_order(jobs, np.random.default_rng(0))
    measured = {}
    for group, ran in zip(order, (18, 8, 4)):
        measured |= {key: 90 if i % 2 else 130 for i, key in enumerate(group[:ran])}
    assert set(measured) == set(sample_at(order, 30))
    weights = [36 / 18 - 1] * 18 + [15 / 8 - 1] * 8 + [9 / 4 - 1] * 4
    costs = list(measured.values())
    mean = np.average(costs, weights=weights)
    errors = (np.array(costs) - mean) / (1 - np.array(weights) / sum(weights))
    expected = sum(
        left**2 / ran * np.var(errors[a : a + ran], ddof=1)
        for a, ran, left in ((0, 18, 18), (18, 8, 7), (26, 4, 5))
    )
    assert fit(jobs, measured)["correction"] == pytest.approx(expected)
    one = estimate(jobs, measured)
    difference = 30 * mean - 3000
    assert one.weight == pytest.approx(difference**2 / (difference**2 + expected))
    assert one.remaining == pytest.approx(3000 + one.weight * difference)
    assert one.by_sample == pytest.approx(30 * mean)


def correction_by_hand(jobs, measured):
    """The formulas of docs/predictor/v2/method.md, written again job by job."""
    rows = []  # (group, estimate, cost, weight)
    sizes = {}
    for name, group in size_groups(jobs).items():
        ran = [job for job in group if job.key in measured]
        sizes[name] = (len(ran), len(group) - len(ran))
        for job in ran:
            weight = (len(group) - len(ran)) / len(ran)
            rows.append((name, job.simple_estimate, measured[job.key], weight))
    left = [job.simple_estimate for job in jobs if job.key not in measured]
    all_w = sum(w for *_, w in rows)
    s_mean = sum(w * s for _, s, _, w in rows) / all_w
    y_mean = sum(w * y for _, _, y, w in rows) / all_w
    sxx = sum(w * (s - s_mean) ** 2 for _, s, _, w in rows)
    slope = sum(w * (s - s_mean) * (y - y_mean) for _, s, y, w in rows) / sxx
    sample_total = sum(w * s for _, s, _, w in rows)
    ratio = sum(w * y for _, _, y, w in rows) / sample_total
    line = len(left) * y_mean + slope * (sum(left) - len(left) * s_mean)
    two = (ratio * sum(left), len(left) * y_mean)
    use_line = 0.5 * min(two) <= line <= 2 * max(two)
    errors = {name: [] for name in sizes}
    for name, s, y, w in rows:
        error = y - y_mean - slope * (s - s_mean) if use_line else y - ratio * s
        influence = min(0.9, w / all_w + w * (s - s_mean) ** 2 / sxx)
        errors[name].append(error / (1 - influence))
    total = sum(m * m / n * np.var(errors[name], ddof=1) for name, (n, m) in sizes.items())
    return use_line, total if use_line else total * (sum(left) / sample_total) ** 2


def test_the_uncertainty_with_unequal_estimates_and_with_the_single_ratio():
    rng = np.random.default_rng(8)
    seen = {True: 0, False: 0}
    for i in range(300):
        jobs, costs = random_case(rng) if i % 2 else falling_case(rng)
        measured = sample(jobs, costs, 30, int(rng.integers(1000)))
        line, expected = correction_by_hand(jobs, measured)
        found = fit(jobs, measured)
        assert found["line"] == line
        assert found["correction"] == pytest.approx(expected, rel=1e-6)
        seen[line] += 1
    assert min(seen.values()) >= 10


def test_the_weight():
    assert shrink(0, 0) == 0 and shrink(0, 5) == 0
    assert shrink(3, 0) == 1 and shrink(-3, 0) == 1
    assert shrink(2, 4) == 0.5 and shrink(-4, 4) == 0.8


def test_a_correct_simple_estimate_is_kept_and_a_clear_change_is_followed():
    rng = np.random.default_rng(3)
    jobs = jobs_of(100, 10_000)
    noise = rng.normal(0, 1000, 100)
    for true_factor, lowest, highest in ((1.0, 0.0, 0.8), (2.0, 0.99, 1.0)):
        costs = {j.key: int(10_000 * true_factor + e) for j, e in zip(jobs, noise)}
        one = estimate(jobs, sample(jobs, costs, 30))
        assert lowest <= one.weight <= highest
        assert min(one.by_sample, 700_000) <= one.remaining <= max(one.by_sample, 700_000)


def test_the_prediction_is_between_the_two_and_inside_the_range():
    rng = np.random.default_rng(4)
    for _ in range(400):
        jobs, costs = random_case(rng)
        measured = sample(jobs, costs, 30, int(rng.integers(1000)))
        one, second = estimate(jobs, measured), predictor_v2.estimate(jobs, measured)
        simple = sum(j.simple_estimate for j in jobs if j.key not in measured)
        assert 0 <= one.weight <= 1
        ends = sorted((simple, second.remaining))
        assert ends[0] * (1 - 1e-9) <= one.remaining <= ends[1] * (1 + 1e-9) or simple == 0
        if second.low is not None:
            assert one.low <= one.remaining <= one.high
            assert one.low <= second.low and one.high >= second.high


def one_expensive_job(cost, count=1000, ran=30):
    """All jobs cost what was estimated, except one measured small job."""
    jobs = jobs_of(count)
    order = sampling_order(jobs, np.random.default_rng(0))
    measured = {key: 100 for key in sample_at(order, ran)}
    measured[order[0][0]] = cost
    return jobs, measured


def test_one_expensive_job_is_not_ignored():
    for cost in (1_000, 10_000, 1_000_000):
        one = estimate(*one_expensive_job(cost))
        assert 0.4 < one.weight < 0.5


def test_the_extension_itself(monkeypatch):
    jobs, measured = one_expensive_job(500)
    second = predictor_v2.estimate(jobs, measured)
    narrow = predictor_v2.Estimate(second.remaining, second.remaining * 0.999, second.remaining * 1.001)
    monkeypatch.setattr(predictor_v3.predictor_v2, "estimate", lambda *_: narrow)
    one = estimate(jobs, measured)
    assert one.extended and one.low == one.remaining and one.high == narrow.high


def test_an_unknown_range_means_version_2():
    jobs = jobs_of(60)
    costs = {job.key: 150 + i % 7 for i, job in enumerate(jobs)}
    measured = sample(jobs, costs, 10)  # Only one of the large jobs.
    one = estimate(jobs, measured)
    assert one.low is None and one.weight == 1
    assert one.remaining == predictor_v2.estimate(jobs, measured).remaining


def test_exact_evidence_is_followed_fully():
    jobs = jobs_of(60)
    one = estimate(jobs, sample(jobs, {job.key: 150 for job in jobs}, 30))
    assert one.weight == 1 and one.remaining == pytest.approx(30 * 150)
    same = estimate(jobs, sample(jobs, {job.key: 100 for job in jobs}, 30))
    assert same.remaining == pytest.approx(30 * 100)


def test_nothing_left_to_predict_and_nothing_changed():
    jobs = jobs_of(40)
    costs = {job.key: 120 for job in jobs}
    assert estimate(jobs, costs).remaining == 0
    still = jobs_of(40, unchanged=True)
    assert estimate(still, {}).remaining == 4000


@pytest.mark.parametrize("limit", ["none", "jobs", "money", "little money"])
def test_the_same_jobs_are_run_as_in_version_2(limit):
    rng = np.random.default_rng(6)
    reasons = set()
    for seed in range(20):
        jobs, costs = random_case(rng)
        total = sum(job.simple_estimate for job in jobs)
        settings = {
            "none": {}, "jobs": {"max_jobs": 50}, "money": {"max_cost": int(total * 0.5)},
            "little money": {"max_cost": 1},
        }[limit]  # fmt: skip
        asked = {2: [], 3: []}

        def runner(version):
            def run(keys):
                asked[version].append(list(keys))
                return StepRun({k: costs[k] for k in keys})

            return run

        second = predictor_v2.run_adaptively(
            jobs, runner(2), np.random.default_rng(seed), **settings
        )
        third = run_adaptively(jobs, runner(3), np.random.default_rng(seed), **settings)
        assert asked[2] == asked[3]
        assert third.run == second
        if second.remaining is None:
            assert third.estimate is None
        else:
            assert third.estimate.by_sample == second.remaining
            assert not third.reached or second.reached
        reasons.add(second.stop_reason)
    if "money" in limit:
        assert "money limit" in reasons


def test_an_incomplete_step_is_not_used():
    jobs = jobs_of(200)
    rng = np.random.default_rng(7)
    costs = {job.key: int(rng.integers(50, 400)) for job in jobs}
    calls = []

    def run(keys):
        calls.append(keys)
        done = keys if len(calls) == 1 else keys[:5]
        return StepRun({k: costs[k] for k in done}, 0)

    result = run_adaptively(jobs, run, np.random.default_rng(0))
    assert result.run.stop_reason == "incomplete step" and result.run.jobs_run == 30
    assert result.estimate == estimate(jobs, {k: costs[k] for k in calls[0]})
    nothing = run_adaptively(jobs, lambda keys: StepRun({}), np.random.default_rng(0))
    assert nothing.estimate is None and nothing.furthest is None and not nothing.reached


def test_the_target_concerns_the_reported_prediction():
    run = predictor_v2.Result(900, 810, 990, 100, 100, 100, 0, True, "target reached", 0.1, 200, 0)
    near = predictor_v3.Estimate(900, 810, 990, 900, 1.0)
    far = predictor_v3.Estimate(850, 810, 990, 900, 0.5)
    assert predictor_v3.Result(run, near).reached
    assert predictor_v3.Result(run, far).furthest == pytest.approx(140 / 950)
    assert not predictor_v3.Result(run, far).reached


def test_unchanged_jobs_are_not_run():
    result = run_adaptively(jobs_of(50, unchanged=True), None, np.random.default_rng(0))
    assert result.estimate.remaining == 5000 and result.reached
    assert result.run.jobs_run == 0
