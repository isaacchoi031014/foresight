"""Tests of the predictor on artificial jobs with known answers."""

import numpy as np
import pytest

from foresight.predictor import (
    JobEstimate,
    _places,
    _possible_totals,
    choose_sample,
    predict,
    size_groups,
)


def job(number, simple=100, original=None, app_type="agent", unchanged=False):
    original = number + 1 if original is None else original
    return JobEstimate(app_type, f"j{number:02}", original, simple, unchanged)


def jobs_of(count, **settings):
    return [job(number, **settings) for number in range(count)]


def rng(seed=0):
    return np.random.default_rng(seed)


def ids(group):
    return [item.job_id for item in group]


@pytest.mark.parametrize(
    ("count", "sizes"),
    [(1, [1]), (2, [1, 1]), (3, [1, 1, 1]), (4, [2, 1, 1]), (5, [3, 1, 1]), (25, [15, 6, 4])],
)
def test_size_groups(count, sizes):
    assert [len(group) for group in size_groups(jobs_of(count)).values()] == sizes


def test_size_groups_sort_by_cost_then_id():
    jobs = [job(0, original=9), job(2, original=5), job(1, original=5)]
    groups = size_groups(jobs)
    assert [ids(groups[name]) for name in ("small", "medium", "large")] == [["j01"], ["j02"], ["j00"]]
    with pytest.raises(ValueError, match="one application type"):
        size_groups([job(0), job(1, app_type="chatbot")])


def test_places_never_exceed_a_group_or_leave_one_empty():
    for count in range(1, 80):
        sizes = [len(group) for group in size_groups(jobs_of(count)).values()]
        for total in range(len(sizes), count + 1):
            places = _places(sizes, total)
            assert sum(places) == total
            assert all(1 <= given <= size for given, size in zip(places, sizes))


@pytest.mark.parametrize(
    ("per_type", "places"), [(3, [1, 1, 1]), (5, [3, 1, 1]), (10, [6, 2, 2]), (15, [9, 4, 2])]
)
def test_sample_is_shared_across_groups(per_type, places):
    jobs = jobs_of(25)
    sample = choose_sample(jobs, per_type, rng())
    groups = size_groups(jobs).values()
    assert [sum(item.key in sample for item in group) for group in groups] == places


def test_every_job_can_be_chosen():
    jobs = jobs_of(25)
    generator = rng()
    seen = set()
    for _ in range(300):
        seen |= choose_sample(jobs, 3, generator)
    assert seen == {item.key for item in jobs}


def test_sample_ignores_input_order_and_unchanged_types():
    changed = jobs_of(8, app_type="chatbot")
    other = jobs_of(8)
    both = choose_sample(changed + other, 3, rng(5))
    assert choose_sample((other + changed)[::-1], 3, rng(5)) == both
    # A type that needs no sample does not change what the next type gets.
    unchanged = jobs_of(8, unchanged=True)
    assert choose_sample(changed + unchanged, 3, rng(5)) == {k for k in both if k[0] == "chatbot"}


def test_sample_size_limits():
    assert len(choose_sample(jobs_of(5), 10, rng())) == 5
    with pytest.raises(ValueError, match="cannot cover"):
        choose_sample(jobs_of(5), 2, rng())
    assert choose_sample(jobs_of(5, unchanged=True), 0, rng()) == set()


def test_correction_weights_each_group_by_its_unseen_jobs():
    # 15 small, 6 medium and 4 large jobs.
    jobs = [job(n, simple=100 if n < 15 else 200 if n < 21 else 1000) for n in range(25)]
    # Two small jobs (weight 13/2), one medium (weight 5) and every large job (weight 0).
    measured = {("agent", "j00"): 110, ("agent", "j01"): 130, ("agent", "j15"): 300}
    measured |= {("agent", f"j{n}"): 5000 for n in range(21, 25)}
    prediction = predict(jobs, measured, rng())
    correction = (6.5 * 110 + 6.5 * 130 + 5 * 300) / (6.5 * 200 + 5 * 200)
    assert prediction.corrections["agent"] == pytest.approx(correction)
    assert prediction.remaining == pytest.approx(correction * (13 * 100 + 5 * 200))


def test_range_by_hand():
    jobs = jobs_of(4)  # Two small jobs, one medium, one large. Each is estimated at 100.
    measured = {("agent", "j00"): 110, ("agent", "j02"): 100, ("agent", "j03"): 150}
    prediction = predict(jobs, measured, rng(), draws=20_000)
    # Only the small job has weight, so the correction is 1.1. The differences from
    # it are 0, -0.1 and +0.4; centred they are -0.1, -0.2 and +0.3, then widened by
    # sqrt(3/2). One is added to the correction and one to the unseen job. Using the
    # lowest (or highest) twice happens in 1 draw of 9, so these are the ends.
    widen = np.sqrt(1.5)
    assert prediction.remaining == pytest.approx(110)
    assert prediction.low == pytest.approx(100 * (1.1 - 0.4 * widen))
    assert prediction.high == pytest.approx(100 * (1.1 + 0.6 * widen))


def test_spread_of_possible_totals_with_unequal_sizes():
    s = np.array([100.0, 100, 200, 1000])
    y = np.array([110.0, 130, 180, 1300])
    weights = np.array([6.5, 6.5, 5, 3])
    unseen = np.array([100.0] * 13 + [200] * 5 + [1000] * 3)
    correction = (weights * y).sum() / (weights * s).sum()
    totals = _possible_totals(s, y, weights, correction, unseen, rng(), 50_000)

    # The expected spread, worked out from the formula rather than by drawing.
    r = y / s - correction
    errors = (r - r.mean()) * np.sqrt(4 / 3)
    shares = weights * s / (weights * s).sum()
    total = unseen.sum()
    spread = np.sqrt(np.mean(errors**2) * (total**2 * (shares**2).sum() + (unseen**2).sum()))
    assert totals.mean() == pytest.approx(correction * total, rel=0.01)
    assert totals.std() == pytest.approx(spread, rel=0.02)


def test_steady_bias_is_predicted_exactly():
    jobs = [job(n, simple=100 * (n + 1)) for n in range(25)]
    sample = choose_sample(jobs, 5, rng())
    measured = {item.key: 1.16 * item.simple_estimate for item in jobs if item.key in sample}
    prediction = predict(jobs, measured, rng())
    actual = sum(1.16 * item.simple_estimate for item in jobs if item.key not in sample)
    assert prediction.remaining == pytest.approx(actual, rel=1e-9)
    assert prediction.low == pytest.approx(actual, rel=1e-9)
    assert prediction.high == pytest.approx(actual, rel=1e-9)


def test_types_are_added_and_their_doubts_partly_cancel():
    def one_type(app_type):
        jobs = jobs_of(25, app_type=app_type)
        sample = choose_sample(jobs, 10, rng(1))
        costs = {
            item.key: 90 + 7 * int(item.job_id[1:]) % 31 for item in jobs if item.key in sample
        }
        return jobs, costs

    first, first_costs = one_type("agent")
    second, second_costs = one_type("chatbot")
    a = predict(first, first_costs, rng())
    b = predict(second, second_costs, rng())
    both = predict(first + second, first_costs | second_costs, rng())
    assert both.remaining == pytest.approx(a.remaining + b.remaining)
    assert both.by_type == pytest.approx({"agent": a.remaining, "chatbot": b.remaining})
    assert both.high - both.low < (a.high - a.low) + (b.high - b.low)


def test_same_seed_and_any_input_order_give_the_same_prediction():
    jobs = [job(n, simple=100 + n) for n in range(10)]
    measured = {("agent", "j00"): 90, ("agent", "j06"): 130, ("agent", "j09"): 115}
    first = predict(jobs, measured, rng(3))
    again = predict(jobs[::-1], dict(reversed(measured.items())), rng(3))
    assert first == again


def test_unchanged_type_needs_no_sample():
    prediction = predict(jobs_of(5, unchanged=True), {}, rng())
    assert prediction.corrections == {"agent": 1.0}
    assert (prediction.remaining, prediction.low, prediction.high) == (500, 500, 500)


def test_nothing_left_to_predict():
    jobs = jobs_of(3)
    prediction = predict(jobs, {item.key: 120 for item in jobs}, rng())
    assert (prediction.remaining, prediction.low, prediction.high) == (0, 0, 0)


def test_every_group_needs_a_measured_job():
    jobs = jobs_of(4)  # Groups: j00 and j01, then j02, then j03.
    with pytest.raises(ValueError, match="no measured job among the large"):
        predict(jobs, {("agent", "j00"): 100, ("agent", "j02"): 100}, rng())


def test_range_is_unknown_with_a_single_measurement(monkeypatch):
    # With real size groups a single measurement cannot cover them all, so use one group.
    monkeypatch.setattr("foresight.predictor.size_groups", lambda jobs: {"small": list(jobs)})
    prediction = predict(jobs_of(3), {("agent", "j00"): 120}, rng())
    assert prediction.remaining == pytest.approx(240)
    assert prediction.low is None and prediction.high is None


def test_no_range_is_calculated_without_draws():
    jobs = jobs_of(4)
    measured = {item.key: 120 for item in jobs[1:]}
    prediction = predict(jobs, measured, rng(), draws=0)
    assert prediction.low is None and prediction.remaining == pytest.approx(120)


@pytest.mark.parametrize(
    ("jobs", "measured", "message"),
    [
        (jobs_of(3), {("agent", "zz"): 1}, "not in the job list"),
        (jobs_of(3), {}, "no measured job"),
        (jobs_of(3, simple=0), {}, "more than zero"),
        (jobs_of(3, simple=-5), {}, "more than zero"),
        (jobs_of(3), {("agent", "j00"): -1}, "negative"),
        (jobs_of(2) + jobs_of(1), {}, "listed twice"),
    ],
)
def test_bad_input_is_refused(jobs, measured, message):
    with pytest.raises(ValueError, match=message):
        predict(jobs, measured, rng())


def simulate(generator, noise=0.15, bias=1.2):
    """25 jobs whose sizes span 25 times, and their real changed costs."""
    jobs, costs = [], {}
    for n in range(25):
        simple = int(1_000_000 * 25 ** (n / 24))
        item = job(n, simple=simple, original=simple)
        jobs.append(item)
        costs[item.key] = simple * bias * (1 + generator.normal(0, noise))
    return jobs, costs


def test_no_bias_and_a_reasonable_range_over_many_datasets():
    generator = rng(10)
    errors, inside = [], []
    for _ in range(400):
        jobs, costs = simulate(generator)
        sample = choose_sample(jobs, 10, generator)
        prediction = predict(jobs, {key: costs[key] for key in sample}, generator, draws=300)
        actual = sum(cost for key, cost in costs.items() if key not in sample)
        errors.append(prediction.remaining / actual - 1)
        inside.append(prediction.low <= actual <= prediction.high)
    assert abs(np.mean(errors)) < 0.01
    # The range aims at 90% and is known to fall a little short.
    assert 0.80 < np.mean(inside) < 0.95
