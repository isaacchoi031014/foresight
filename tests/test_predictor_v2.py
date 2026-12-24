"""Tests of predictor v2 on artificial jobs with known answers."""

import math
from statistics import NormalDist, mean, variance

import numpy as np
import pytest

from foresight import predictor_v2
from foresight.ledger import BudgetExceeded
from foresight.predictor import JobEstimate, size_groups
from foresight.predictor_v2 import (
    STEPS,
    Result,
    StepRun,
    estimate,
    hidden_risk_text,
    run_adaptively,
    sample_at,
    sampling_order,
)


def job(number, simple=100, original=None, app_type="agent", unchanged=False):
    original = number + 1 if original is None else original
    return JobEstimate(app_type, f"j{number:05}", original, simple, unchanged)


def jobs_of(count, **settings):
    return [job(number, **settings) for number in range(count)]


def key(number):
    return ("agent", f"j{number:05}")


def rng(seed=0):
    return np.random.default_rng(seed)


class Runner:
    """Simulated runs. Records what was asked for, and can stop partway."""

    def __init__(self, costs, stop_at_call=None, finished=0):
        self.costs, self.stop_at_call, self.finished = costs, stop_at_call, finished
        self.calls = []

    def __call__(self, keys):
        self.calls.append(list(keys))
        if len(self.calls) == self.stop_at_call:
            keys = keys[: self.finished]
        return StepRun({k: self.costs[k] for k in keys})


def steady(count, cost=120):
    """Jobs that all cost the same, so the range has no width."""
    jobs = jobs_of(count)
    return jobs, {item.key: cost for item in jobs}


def noisy(count, seed=0, noise=1.0):
    """Jobs whose changed costs differ a lot, so the target is not reached."""
    generator = rng(seed)
    jobs, costs = [], {}
    for n in range(count):
        simple = int(1_000_000 * math.exp(generator.normal(0, 1)))
        jobs.append(job(n, simple=simple, original=simple))
        costs[key(n)] = int(simple * math.exp(generator.normal(-noise**2 / 2, noise)))
    return jobs, costs


# The formulas, written a second time without NumPy.


def plain_estimate(jobs, measured):
    seen = [item for item in jobs if item.key in measured]
    unseen = [item.simple_estimate for item in jobs if item.key not in measured]
    groups, s, y, w = [], [], [], []
    for group in size_groups(jobs).values():
        ran = [item for item in group if item.key in measured]
        m, n = len(group) - len(ran), len(ran)
        groups.append((range(len(s), len(s) + n), m, n))
        for item in ran:
            s.append(item.simple_estimate)
            y.append(measured[item.key])
            w.append(m / n)
    assert len(s) == len(seen)
    N, S, W = len(unseen), sum(unseen), sum(w)
    sbar = sum(a * b for a, b in zip(w, s)) / W
    ybar = sum(a * b for a, b in zip(w, y)) / W
    sxx = sum(wi * (si - sbar) ** 2 for wi, si in zip(w, s))
    if len({si for si, wi in zip(s, w) if wi}) == 1:
        sxx = 0
    b = sum(wi * (si - sbar) * (yi - ybar) for wi, si, yi in zip(w, s, y)) / sxx if sxx else 0
    c = sum(a * b_ for a, b_ in zip(w, y)) / sum(a * b_ for a, b_ in zip(w, s))
    line = N * ybar + b * (S - N * sbar)
    use_line = 0.5 * min(c * S, N * ybar) <= line <= 2 * max(c * S, N * ybar)
    total = line if use_line else c * S
    residuals = []
    for si, yi, wi in zip(s, y, w):
        h = wi / W + (wi * (si - sbar) ** 2 / sxx if sxx else 0)
        difference = yi - ybar - b * (si - sbar) if use_line else yi - c * si
        residuals.append(difference / (1 - min(h, 0.9)))
    if total <= 0 or any(m and n < 2 for _, m, n in groups):
        return total, None, None
    parts = [
        ((m * m / n + m) * variance([residuals[i] for i in places]), n - 1)
        for places, m, n in groups
        if m
    ]
    V = sum(u for u, _ in parts)
    if V == 0:
        return total, total, total
    df = max(V**2 / sum(u**2 / own for u, own in parts), 2.5)
    z = NormalDist().inv_cdf(0.95)
    terms = [
        z,
        (z**3 + z) / 4,
        (5 * z**5 + 16 * z**3 + 3 * z) / 96,
        (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / 384,
    ]
    t = sum(term / df**power for power, term in enumerate(terms))
    r = math.sqrt(V) / total
    factor = math.exp(t * math.sqrt(math.log(1 + r * r)))
    return total, total / factor, total * factor


def assert_same(result, expected):
    for got, want in zip((result.remaining, result.low, result.high), expected):
        assert got == (None if want is None else pytest.approx(want, rel=1e-8))


def test_formula_matches_a_plain_python_version_on_random_inputs():
    generator = rng(1)
    for _ in range(300):
        count = int(generator.integers(4, 80))
        jobs = [
            job(
                n,
                simple=int(generator.lognormal(10, 1.5)) + 1,
                original=int(generator.integers(1e6)),
            )
            for n in range(count)
        ]
        order = sampling_order(jobs, generator)
        sample = sample_at(order, int(generator.integers(3, count)))
        noise = generator.choice([0.05, 0.5, 2.0])
        simple = {item.key: item.simple_estimate for item in jobs}
        measured = {k: int(simple[k] * generator.lognormal(0, noise)) for k in sample}
        assert_same(estimate(jobs, measured), plain_estimate(jobs, measured))


# The formula, by hand.


def test_estimate_by_hand():
    # Groups of 6, 3 (2.5 rounded up for the cut) and 1 job; all estimated at 100.
    jobs = jobs_of(10)
    assert [len(g) for g in size_groups(jobs).values()] == [6, 3, 1]
    measured = {key(0): 100, key(1): 120, key(6): 200, key(7): 240, key(9): 999}
    result = estimate(jobs, measured)
    # Weights: 2, 2, 0.5, 0.5 and 0. Equal estimates, so there is no slope.
    ybar = (2 * 220 + 0.5 * 440) / 5
    assert result.remaining == pytest.approx(5 * ybar)  # 660
    # Influences are 0.4, 0.4, 0.1 and 0.1.
    small = variance([(100 - ybar) / 0.6, (120 - ybar) / 0.6])
    medium = variance([(200 - ybar) / 0.9, (240 - ybar) / 0.9])
    u1, u2 = (16 / 2 + 4) * small, (1 / 2 + 1) * medium
    V = u1 + u2
    df = max(V**2 / (u1**2 + u2**2), 2.5)
    assert df == 2.5
    z = 1.6448536269514722
    t = (
        z
        + (z**3 + z) / (4 * df)
        + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * df**2)
        + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * df**3)
    )
    factor = math.exp(t * math.sqrt(math.log(1 + V / 660**2)))
    assert result.low == pytest.approx(660 / factor)
    assert result.high == pytest.approx(660 * factor)


def test_a_straight_line_is_predicted_exactly_with_no_width():
    jobs = [job(n, simple=100 * (n + 1)) for n in range(40)]
    sample = sample_at(sampling_order(jobs, rng()), 30)
    costs = {item.key: 500 + 2 * item.simple_estimate for item in jobs}
    result = estimate(jobs, {k: costs[k] for k in sample})
    actual = sum(cost for k, cost in costs.items() if k not in sample)
    assert (result.remaining, result.low, result.high) == pytest.approx((actual,) * 3)


def test_an_extreme_line_gives_way_to_the_single_ratio(monkeypatch):
    def one_group(jobs):
        return {"small": list(jobs)}

    monkeypatch.setattr(predictor_v2, "size_groups", one_group)
    monkeypatch.setitem(globals(), "size_groups", one_group)  # For plain_estimate.
    jobs = [job(0, simple=100), job(1, simple=101), job(2, simple=10_000)]
    result = estimate(jobs, {key(0): 100, key(1): 200})
    assert result.remaining == pytest.approx(10_000 * 300 / 201)
    assert result.low < result.remaining < result.high
    assert_same(result, plain_estimate(jobs, {key(0): 100, key(1): 200}))


def test_no_range_with_one_measured_job_in_a_group_with_unseen_jobs():
    result = estimate(jobs_of(10), {key(0): 100, key(6): 200, key(7): 210, key(9): 90})
    assert result.remaining > 0 and result.low is None and result.high is None


def test_all_measured_costs_zero():
    result = estimate(jobs_of(10), {key(n): 0 for n in (0, 1, 6, 7, 9)})
    assert (result.remaining, result.low, result.high) == (0, None, None)


def test_estimate_when_nothing_is_unseen_or_nothing_changed():
    jobs, costs = steady(5)
    assert estimate(jobs, costs) == predictor_v2.Estimate(0, 0, 0)
    assert estimate(jobs_of(5, unchanged=True), {}) == predictor_v2.Estimate(500, 500, 500)


def test_scaling_all_costs_scales_the_result():
    jobs, costs = noisy(60)
    sample = sample_at(sampling_order(jobs, rng()), 30)
    measured = {k: costs[k] for k in sample}
    one = estimate(jobs, measured)
    scaled = [
        JobEstimate(j.app_type, j.job_id, j.original_cost * 7, j.simple_estimate * 7, False)
        for j in jobs
    ]
    seven = estimate(scaled, {k: v * 7 for k, v in measured.items()})
    assert (seven.remaining, seven.low, seven.high) == pytest.approx(
        (7 * one.remaining, 7 * one.low, 7 * one.high)
    )


@pytest.mark.parametrize(
    ("jobs", "measured", "message"),
    [
        ([], {}, "empty"),
        (jobs_of(3), {("agent", "zz"): 1}, "not in the job list"),
        (jobs_of(3), {}, "No measured job"),
        (jobs_of(3, simple=0), {}, "more than zero"),
        (jobs_of(3, simple=-5), {}, "more than zero"),
        (jobs_of(3), {key(0): -1}, "negative"),
        (jobs_of(2) + jobs_of(1), {}, "listed twice"),
        (jobs_of(2) + [job(9, app_type="chatbot")], {}, "one application type"),
    ],
)
def test_bad_input_is_refused(jobs, measured, message):
    with pytest.raises(ValueError, match=message):
        estimate(jobs, measured)


# Sampling.


@pytest.mark.parametrize("count", [31, 101, 1000, 1017])
def test_samples_are_nested_across_all_steps(count):
    order = sampling_order(jobs_of(count), rng())
    previous = set()
    for step in STEPS:
        sample = sample_at(order, step)
        assert len(sample) == len(set(sample)) == min(step, count)
        assert previous <= set(sample)
        previous = set(sample)


def test_a_step_that_would_drop_jobs_is_refused(monkeypatch):
    monkeypatch.setattr(
        predictor_v2, "_places", lambda sizes, total: [20, 10] if total == 30 else [19, 31]
    )
    order = [[key(n) for n in range(40)], [key(n) for n in range(40, 80)]]
    with pytest.raises(ValueError, match="drop jobs"):
        sample_at(order, 50)


def test_sampling_ignores_input_order_and_follows_the_seed():
    jobs = jobs_of(50)
    assert sampling_order(jobs, rng(4)) == sampling_order(jobs[::-1], rng(4))
    assert sampling_order(jobs, rng(4)) != sampling_order(jobs, rng(5))


# Running step by step.


def test_the_target_needs_100_jobs():
    jobs, costs = steady(1000)
    runner = Runner(costs)
    result = run_adaptively(jobs, runner, rng())
    assert [len(c) for c in runner.calls] == [30, 20, 25, 25]
    asked = [k for call in runner.calls for k in call]
    assert len(set(asked)) == 100
    assert (result.stop_reason, result.reached, result.jobs_run) == ("target reached", True, 100)
    assert result.remaining == result.low == result.high == pytest.approx(900 * 120)
    assert result.measured_total == result.spent == 100 * 120
    assert result.hidden_share == pytest.approx(3 * 1000 / (100 * 900))
    assert (result.list_size, result.unfinished_jobs) == (1000, 0)


@pytest.mark.parametrize(
    ("count", "max_jobs", "run", "reason"),
    [
        (1000, 500, 500, "job limit"),
        (5000, 10_000, 500, "job limit"),
        (1000, 499, 400, "job limit"),
        (1000, 30, 30, "job limit"),
        (200, 500, 150, "end of the list"),
        (201, 500, 200, "end of the list"),
        (500, 500, 400, "end of the list"),
        (501, 500, 500, "job limit"),
        (59, 500, 50, "end of the list"),
        (31, 500, 30, "end of the list"),
        (114, 75, 75, "job limit"),
        (98, 75, 75, "end of the list"),
        (200, 80, 75, "job limit"),
    ],
)
def test_limits_on_the_number_of_jobs(monkeypatch, count, max_jobs, run, reason):
    monkeypatch.setattr(predictor_v2, "TARGET", 0.0)
    jobs, costs = noisy(count)
    result = run_adaptively(jobs, Runner(costs), rng(), max_jobs=max_jobs)
    assert (result.jobs_run, result.stop_reason, result.reached) == (run, reason, False)
    assert result.low < result.remaining < result.high


@pytest.mark.parametrize(
    ("low", "high", "measured", "reached"),
    [
        (90, 110, 0, True),
        (89.9, 110, 0, False),
        (90, 110.1, 0, False),
        # 10% of the whole list (100 measured + 100 predicted) is 20.
        (80, 120, 100, True),
        (79.9, 120, 100, False),
        (80, 120.1, 100, False),
        (None, None, 100, False),
    ],
)
def test_both_ends_must_be_within_the_target(low, high, measured, reached):
    result = predictor_v2.Estimate(100, low, high)
    assert predictor_v2._close_enough(result, measured) == reached


def test_the_target_is_about_the_whole_list():
    jobs, costs = noisy(200, noise=0.4)
    result = run_adaptively(jobs, Runner(costs), rng())
    assert (result.stop_reason, result.reached) == ("target reached", True)
    reach = max(result.high - result.remaining, result.remaining - result.low)
    assert reach > 0.10 * result.remaining  # Too wide for the jobs left alone.
    assert reach <= 0.10 * (result.measured_total + result.remaining)


@pytest.mark.parametrize(
    ("count", "run"),
    [(31, 30), (60, 30), (61, 50), (99, 50), (101, 75), (150, 75), (151, 100), (199, 100)],
)
def test_a_short_list_needs_half_of_its_jobs(count, run):
    jobs, costs = steady(count)
    result = run_adaptively(jobs, Runner(costs), rng())
    assert (result.jobs_run, result.stop_reason) == (run, "target reached")


def test_max_jobs_below_the_first_step():
    jobs, costs = steady(10)
    with pytest.raises(ValueError, match="at least 30"):
        run_adaptively(jobs, Runner(costs), rng(), max_jobs=29)


@pytest.mark.parametrize("count", [2, 30])
def test_short_lists_run_every_job(count):
    jobs, costs = noisy(count)
    runner = Runner(costs)
    result = run_adaptively(jobs, runner, rng())
    assert [len(c) for c in runner.calls] == [count]
    assert (result.remaining, result.low, result.high) == (0, 0, 0)
    assert (result.stop_reason, result.reached, result.hidden_share) == ("all jobs run", True, 0)
    assert hidden_risk_text(result) == ""


def test_an_unchanged_version_runs_nothing():
    runner = Runner({})
    result = run_adaptively(jobs_of(200, unchanged=True), runner, rng())
    assert runner.calls == []
    assert result == Result(20000, 20000, 20000, 0, 0, 0, 0, True, "unchanged", 0, 200, 0)
    assert hidden_risk_text(result) == ""


def test_money_limit_on_the_first_step_uses_simple_estimates():
    jobs, costs = steady(1000)
    runner = Runner(costs)
    result = run_adaptively(jobs, runner, rng(), max_cost=30 * 100 - 1)
    assert runner.calls == []
    assert (result.remaining, result.low, result.high) == (None, None, None)
    assert (result.stop_reason, result.jobs_run, result.spent) == ("money limit", 0, 0)
    assert result.hidden_share == 1 and hidden_risk_text(result) == ""
    assert run_adaptively(jobs, Runner(costs), rng(), max_cost=30 * 100).jobs_run == 30


@pytest.mark.parametrize(("limit", "run"), [(50 * 120, 50), (50 * 120 - 1, 30)])
def test_later_steps_expect_the_measured_ratio(limit, run):
    jobs, costs = steady(1000)
    result = run_adaptively(jobs, Runner(costs), rng(), max_cost=limit)
    assert (result.jobs_run, result.stop_reason) == (run, "money limit")
    assert result.spent == run * 120


def test_zero_costs_keep_the_previous_ratio_for_the_money_limit():
    jobs, costs = steady(1000, cost=0)
    # At the starting ratio of 1, steps of up to 3,000 are expected to fit and 5,000 not.
    result = run_adaptively(jobs, Runner(costs), rng(), max_cost=4999)
    assert (result.jobs_run, result.stop_reason) == (100, "money limit")
    assert run_adaptively(jobs, Runner(costs), rng(), max_cost=5000).jobs_run > 100


def test_the_expected_cost_of_a_step_uses_the_weighted_ratio():
    jobs = [job(n, simple=1_000_000 + 1000 * n) for n in range(1000)]
    groups = list(size_groups(jobs).values())
    factors = {item.key: factor for factor, group in zip((1, 2, 5), groups) for item in group}
    simple = {item.key: item.simple_estimate for item in jobs}
    costs = {k: s * factors[k] for k, s in simple.items()}
    free = Runner(costs)
    run_adaptively(jobs, free, rng())
    first, second, third = free.calls[:3]
    ran = set(first + second)
    top = bottom = 0.0
    for group in groups:
        sampled = [item.key for item in group if item.key in ran]
        weight = (len(group) - len(sampled)) / len(sampled)
        top += weight * sum(costs[k] for k in sampled)
        bottom += weight * sum(simple[k] for k in sampled)
    expected = sum(costs[k] for k in ran) + top / bottom * sum(simple[k] for k in third)

    above = run_adaptively(jobs, Runner(costs), rng(), max_cost=math.ceil(expected) + 1)
    below = run_adaptively(jobs, Runner(costs), rng(), max_cost=math.floor(expected) - 1)
    assert (above.jobs_run, above.stop_reason) == (75, "money limit")
    assert (below.jobs_run, below.stop_reason) == (50, "money limit")


def test_a_callback_that_hits_the_budget_reports_all_money_spent():
    jobs, costs = noisy(1000)
    calls = []

    def run(keys):
        calls.append(keys)
        finished = {}
        try:
            for number, k in enumerate(keys):
                if len(calls) == 3 and number == 7:
                    raise BudgetExceeded("simulated")
                finished[k] = costs[k]
        except BudgetExceeded:
            return StepRun(finished, unfinished_cost=555)
        return StepRun(finished)

    result = run_adaptively(jobs, run, rng())
    assert (result.stop_reason, result.jobs_run) == ("incomplete step", 50)
    assert result.extra_jobs_run == 7
    assert result.unfinished_jobs == 25 - 7
    done = sum(costs[k] for c in calls[:2] for k in c)
    assert result.measured_total == done
    assert result.spent == done + sum(costs[k] for k in calls[2][:7]) + 555


@pytest.mark.parametrize(("call", "run"), [(1, 0), (3, 50)])
def test_an_incomplete_step_is_not_used(call, run):
    jobs, costs = noisy(1000)
    runner = Runner(costs, stop_at_call=call, finished=7)
    result = run_adaptively(jobs, runner, rng())
    assert (result.stop_reason, result.reached) == ("incomplete step", False)
    assert (result.jobs_run, result.extra_jobs_run) == (run, 7)
    assert result.unfinished_jobs == len(runner.calls[-1]) - 7
    used = [k for c in runner.calls[: call - 1] for k in c]
    assert result.measured_total == sum(costs[k] for k in used)
    assert result.spent == result.measured_total + sum(costs[k] for k in runner.calls[-1][:7])
    if run:
        assert_same(result, plain_estimate(jobs, {k: costs[k] for k in used}))
    else:
        assert result.remaining is None


@pytest.mark.parametrize(
    ("returned", "message"),
    [
        (StepRun({("agent", "zz"): 1}), "not asked for"),
        (StepRun({key(0): -1, key(1): 1}), "negative"),
        (StepRun({}, unfinished_cost=-1), "negative"),
    ],
)
def test_bad_runs_are_refused(returned, message):
    with pytest.raises(ValueError, match=message):
        run_adaptively(jobs_of(2), lambda keys: returned, rng())


def test_the_same_seed_gives_the_same_result():
    jobs, costs = noisy(300)
    first = run_adaptively(jobs, Runner(costs), rng(8))
    assert run_adaptively(jobs[::-1], Runner(costs), rng(8)) == first


@pytest.mark.parametrize(
    ("size", "run", "share", "q", "higher"),
    [(200, 100, 0.06, "6", "54"), (1000, 100, 1 / 30, "3.3", "30"), (31, 30, 1, "100", "900")],
)
def test_hidden_risk(monkeypatch, size, run, share, q, higher):
    monkeypatch.setattr(predictor_v2, "TARGET", 0.0)
    jobs, costs = noisy(size)
    result = run_adaptively(jobs, Runner(costs), rng(), max_jobs=run)
    assert (result.jobs_run, result.list_size) == (run, size)
    assert result.hidden_share == pytest.approx(share)
    assert hidden_risk_text(result) == (
        f"We ran {run} of {size} jobs. A kind of job that we never saw could still make up to "
        f"about {q}% of the jobs left to predict. If that many jobs of average size cost 10 "
        f"times as much as predicted, the remaining cost would be about {higher}% higher."
    )


@pytest.mark.parametrize("size", [31, 200, 1000, 10_000])
@pytest.mark.parametrize("run", [30, 100, 500])
def test_the_hidden_share_rule_holds_for_a_finite_list(size, run):
    if run >= size:
        return
    # A kind with this many jobs is missed by the whole sample at most 5% of the time.
    unrun = size - run
    chance = math.prod((unrun - i) / (size - i) for i in range(math.ceil(3 * size / run)))
    assert chance <= 0.05


@pytest.mark.parametrize(("sample_size", "least"), [(30, 0.82), (100, 0.85)])
def test_little_bias_and_a_reasonable_range_over_many_lists(sample_size, least):
    errors, inside = [], []
    for seed in range(300):
        jobs, costs = noisy(400, seed=seed, noise=0.4)
        sample = sample_at(sampling_order(jobs, rng(seed + 1000)), sample_size)
        result = estimate(jobs, {k: costs[k] for k in sample})
        actual = sum(costs.values()) - sum(costs[k] for k in sample)
        errors.append(result.remaining / actual - 1)
        inside.append(result.low <= actual <= result.high)
    assert abs(mean(errors)) < 0.02
    assert least < mean(inside) < 0.95


def test_the_range_still_covers_after_stopping_at_the_target():
    inside = []
    for seed in range(100):
        jobs, costs = noisy(1000, seed=seed, noise=0.5)
        runner = Runner(costs)
        result = run_adaptively(jobs, runner, rng(seed + 1000))
        if result.stop_reason == "target reached":
            actual = sum(costs.values()) - result.measured_total
            inside.append(result.low <= actual <= result.high)
    assert len(inside) >= 50
    assert mean(inside) > 0.75
