"""Version 6: affected jobs are predicted alone if the check jobs show no change."""

import math

import numpy as np
import pytest

from foresight import predictor_v2
from foresight.predictor import JobEstimate
from foresight.predictor_v2 import Estimate
from foresight.predictor_v6 import NOT_SEPARATED, NOT_TRUSTED, SEPARATED, add, checks_for, run, separable

CHECKS = checks_for(30)


def make(count, start=0, simple=None):
    costs = [1000 + 37 * ((i * 7) % count) for i in range(count)]
    return [JobEstimate("app", f"j{start + i:03}", c, simple or c, False) for i, c in enumerate(costs)]


JOBS = make(90)
AFFECTED = {job.key for job in JOBS[:30]}


def costs(effect=2.0, others=1.0, noise=0.1, seed=0):
    rng = np.random.default_rng(seed)
    return {
        job.key: round(job.original_cost * (effect if job.key in AFFECTED else others)
                       * math.exp(rng.normal(0, noise)))
        for job in JOBS
    }  # fmt: skip


def play(new, affected=AFFECTED, places=30, seed=2, jobs=JOBS):
    asked = []

    def measure(keys):
        asked.append(keys)
        return {key: new[key] for key in keys}

    return run(jobs, affected, places, measure, np.random.default_rng(seed)), asked


def test_the_checks_are_run_first_and_the_affected_jobs_get_the_other_places():
    new = costs()
    result, asked = play(new)
    assert result.way == SEPARATED
    assert [len(keys) for keys in asked] == [CHECKS, 30 - CHECKS]
    assert not set(asked[0]) & AFFECTED and set(asked[1]) <= AFFECTED
    assert set(result.measured) == {*asked[0], *asked[1]}
    unseen = sum(new.values()) - sum(result.measured.values())
    assert result.estimate.remaining == pytest.approx(unseen, rel=0.05)
    assert result.estimate.low < unseen < result.estimate.high


def test_the_parts_are_version_2_and_the_recorded_costs():
    new = costs()
    result, (checks, sample) = play(new)
    first = predictor_v2.estimate(JOBS[:30], {key: new[key] for key in sample})
    old = {job.key: job.original_cost for job in JOBS}
    left = [old[job.key] for job in JOBS[30:] if job.key not in checks]
    assert result.estimate.remaining == pytest.approx(first.remaining + sum(left))
    e = [2 * (new[k] - old[k]) / (new[k] + old[k]) for k in checks]
    relative = math.sqrt(np.mean(np.square(e)) * sum(c**2 for c in left)) / sum(left)
    t = predictor_v2._t_95(CHECKS)
    factor = math.exp(t * math.sqrt(math.log1p(relative**2)))
    high = math.hypot(first.high - first.remaining, sum(left) * factor - sum(left))
    low = math.hypot(first.remaining - first.low, sum(left) - sum(left) / factor)
    assert result.estimate.high == pytest.approx(result.estimate.remaining + high)
    assert result.estimate.low == pytest.approx(result.estimate.remaining - low)


def test_the_simple_estimate_of_an_unaffected_job_is_not_used():
    new = costs()
    other = [
        job if job.key in AFFECTED else JobEstimate("app", job.job_id, job.original_cost, 5, False)
        for job in JOBS
    ]
    assert play(new, jobs=other)[0].estimate == play(new)[0].estimate


def test_changed_checks_lead_to_version_2_for_all_other_jobs():
    new = costs(others=2.0, noise=0.05)
    result, (checks, sample) = play(new)
    assert result.way == NOT_TRUSTED and result.difference > result.margin
    assert len(sample) == 30 - CHECKS and not set(sample) & set(checks)
    assert not set(sample) <= AFFECTED
    rest = [job for job in JOBS if job.key not in checks]
    assert result.estimate == predictor_v2.estimate(rest, {key: new[key] for key in sample})
    assert set(result.measured) == {*checks, *sample}


def test_equal_costs_give_an_exact_result():
    new = costs(effect=1.0, noise=0.0)
    result, _ = play(new)
    unseen = sum(new.values()) - sum(result.measured.values())
    assert result.way == SEPARATED and result.difference == 0 == result.margin
    assert result.estimate.remaining == pytest.approx(unseen)


def test_nothing_affected_needs_only_the_checks():
    result, asked = play(costs(effect=1.0), affected=set())
    assert [len(keys) for keys in asked] == [CHECKS] and result.way == SEPARATED
    assert result.estimate.low < result.estimate.remaining < result.estimate.high


def test_free_places_are_not_used():
    few = {job.key for job in JOBS[:12]}
    result, asked = play(costs(), affected=few)
    assert len(result.measured) == CHECKS + 12 and set(asked[1]) == few


def test_without_a_useful_division_it_is_version_2():
    new = costs()
    everyone = {job.key for job in JOBS}
    result, (sample,) = play(new, affected=everyone)
    assert result.way == NOT_SEPARATED and result.difference is None
    order = predictor_v2.sampling_order(JOBS, np.random.default_rng(2))
    assert set(sample) == set(predictor_v2.sample_at(order, 30))
    assert result.estimate == predictor_v2.estimate(JOBS, {key: new[key] for key in sample})


@pytest.mark.parametrize(
    ("jobs", "affected", "places", "expected"),
    [(90, 30, 30, True), (90, 78, 30, True), (90, 79, 30, False), (200, 181, 30, False),
     (200, 180, 30, True), (90, 30, 18, True), (90, 30, 17, False), (90, 11, 17, True),
     (90, 0, 9, True), (90, 0, 8, False)],
)  # fmt: skip
def test_when_jobs_are_separated(jobs, affected, places, expected):
    listed = make(jobs)
    assert separable(listed, {job.key for job in listed[:affected]}, places) is expected


def test_ranges_are_combined():
    assert add(Estimate(10, 7, 14), Estimate(20, 16, 23)) == Estimate(30, 25, 35)
    assert add(Estimate(10, None, None), Estimate(20, 16, 23)) == Estimate(30, None, None)


def test_wrong_use_is_refused():
    with pytest.raises(ValueError, match="not in the list"):
        play(costs(), affected={("app", "other")})
    with pytest.raises(ValueError, match="Not every job"):
        run(JOBS, AFFECTED, 30, lambda keys: {}, np.random.default_rng(0))
    with pytest.raises(ValueError, match="more than zero"):
        run(JOBS, AFFECTED, 30, lambda keys: dict.fromkeys(keys, 0), np.random.default_rng(0))


def test_the_range_is_right_about_nine_times_in_ten():
    right = 0
    for seed in range(400):
        new = costs(noise=0.3, seed=seed)
        # The recorded costs vary as well.
        rng = np.random.default_rng([seed, 1])
        jobs = [
            JobEstimate("app", j.job_id, c := round(j.original_cost * math.exp(rng.normal(0, 0.3))), c, False)
            for j in JOBS
        ]  # fmt: skip
        result, _ = play(new, seed=seed, jobs=jobs)
        unseen = sum(new.values()) - sum(result.measured.values())
        right += result.estimate.low <= unseen <= result.estimate.high
    assert 0.86 <= right / 400 <= 0.95


def test_the_number_of_checks():
    assert [checks_for(n) for n in (9, 18, 21, 24, 30, 45)] == [6, 6, 7, 8, 10, 10]
