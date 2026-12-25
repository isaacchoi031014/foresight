"""Version 5 of the predictor: cells, the added term and the range."""

import itertools

import numpy as np
import pytest

from foresight import predictor_v2
from foresight.predictor import JobEstimate, size_groups
from foresight.predictor_v5 import CANDIDATES, Candidate, cells, choose, estimate


def make_jobs(count, seed=0):
    costs = np.random.default_rng(seed).lognormal(15, 0.8, count)
    return [JobEstimate("app", f"{i:03}", int(c), int(c * 1.1), False) for i, c in enumerate(costs)]


def play(jobs, costs, likely, count, candidate, seed=0):
    order = predictor_v2.sampling_order(jobs, np.random.default_rng(seed))
    parts = cells(jobs, likely, count, candidate)
    sample = {key: costs[key] for key in choose(parts, order)}
    return parts, sample, estimate(parts, sample, likely, term=candidate.term)


@pytest.mark.parametrize("name", CANDIDATES)
@pytest.mark.parametrize(("size", "count"), [(40, 20), (60, 30), (114, 30), (500, 100), (12, 12)])
def test_without_guidance_it_is_version_2(name, size, count):
    for seed in range(5):
        rng = np.random.default_rng(seed)
        jobs = make_jobs(size, seed)
        costs = {j.key: int(j.simple_estimate * rng.lognormal(0.2, 0.4)) for j in jobs}
        _, sample, found = play(jobs, costs, None, count, CANDIDATES[name], seed)
        order = predictor_v2.sampling_order(jobs, np.random.default_rng(seed))
        assert list(sample) == predictor_v2.sample_at(order, count)
        expected = predictor_v2.estimate(jobs, sample)
        assert found.remaining == pytest.approx(expected.remaining, rel=1e-9)
        assert found.low == pytest.approx(expected.low, rel=1e-9)
        assert found.high == pytest.approx(expected.high, rel=1e-9)


@pytest.mark.parametrize("tilt", [1, 2])
@pytest.mark.parametrize("size", [40, 60, 114, 500])
def test_the_places_keep_the_rules(tilt, size):
    jobs = make_jobs(size)
    count = {40: 20, 500: 100}.get(size, 30)
    before = [p.places for p in cells(jobs, None, count, Candidate(True))]
    for seed, share in itertools.product(range(20), (0.1, 0.3, 0.5, 0.9)):
        rng = np.random.default_rng(seed)
        likely = {j.key for j in jobs if rng.random() < share}
        parts = cells(jobs, likely, count, Candidate(True, tilt=tilt))
        assert sorted(j.key for p in parts for j in p.jobs) == sorted(j.key for j in jobs)
        for number, places in enumerate(before):  # As many places per size group as version 2.
            own = [p for p in parts if p.group == number]
            assert sum(p.places for p in own) == places
            if len(own) == 2:
                assert all(2 <= p.places <= len(p.jobs) and len(p.jobs) >= 4 for p in own)


def test_the_tilt_measures_more_of_the_likely_jobs():
    jobs = make_jobs(100)
    small = size_groups(jobs)["small"]  # 60 jobs, 30 places of 50.
    likely = {j.key for j in small[:20]}
    places = lambda tilt: [p.places for p in cells(jobs, likely, 50, Candidate(True, tilt=tilt))[:2]]
    assert places(1) == [10, 20]
    assert places(2) == [15, 15]


def test_no_more_places_than_jobs():
    jobs = make_jobs(100)
    small = size_groups(jobs)["small"]
    likely = {j.key for j in small[:5]}
    parts = cells(jobs, likely, 90, Candidate(True, tilt=2))
    assert [p.places for p in parts[:2]] == [5, 49]


@pytest.mark.parametrize("name", CANDIDATES)
def test_the_prediction_is_not_biased_by_wrong_labels(name):
    jobs = make_jobs(60)
    rng = np.random.default_rng(1)
    costs = {j.key: int(j.simple_estimate * rng.lognormal(0.1, 0.2)) for j in jobs}
    affected = {j.key for j in jobs if rng.random() < 0.3}
    costs = {k: c * (2 if k in affected else 1) for k, c in costs.items()}
    likely = {j.key for j in jobs} - affected  # Exactly the wrong ones.
    total, errors = sum(costs.values()), []
    for seed in range(1500):
        _, sample, found = play(jobs, costs, likely, 30, CANDIDATES[name], seed)
        errors.append((found.remaining + sum(sample.values())) / total - 1)
    assert abs(np.mean(errors)) < 0.01


@pytest.mark.parametrize("name", ["term", "balanced with term"])
def test_the_term_finds_an_exact_effect(name):
    jobs = make_jobs(60)
    likely = {j.key for j in jobs[::3]}
    costs = {j.key: j.simple_estimate * (3 if j.key in likely else 1) for j in jobs}
    _, sample, found = play(jobs, costs, likely, 30, CANDIDATES[name])
    assert found.remaining + sum(sample.values()) == pytest.approx(sum(costs.values()))


def test_the_term_is_left_out_with_one_measured_job_of_a_class():
    jobs = make_jobs(60)
    rng = np.random.default_rng(3)
    costs = {j.key: int(j.simple_estimate * rng.lognormal(0, 0.3)) for j in jobs}
    parts = cells(jobs, None, 30, CANDIDATES["term"])
    order = predictor_v2.sampling_order(jobs, np.random.default_rng(0))
    sample = {k: costs[k] for k in choose(parts, order)}
    likely = {next(iter(sample))} | {j.key for j in jobs if j.key not in sample}
    assert estimate(parts, sample, likely, term=True) == estimate(parts, sample, None)


def test_small_cells_share_their_variance():
    """A cell of 2 jobs that agree by chance must not make the range narrow."""
    from foresight.predictor_v5 import Cell, _variances

    jobs = tuple(make_jobs(16))
    parts = [Cell(jobs[:4], 2, 0), Cell(jobs[4:8], 4, 0), Cell(jobs[8:], 4, 1)]
    found = _variances(parts, np.array([1.0, 1.0, -3, -1, 1, 3, 0, 0, 2, 2]))
    assert found[0] == found[1] == (pytest.approx(20 / 4), 4, ("group", 0))
    assert found[2] == (pytest.approx(4 / 3), 3, ("cell", 2))


def test_wrong_input_is_refused():
    jobs = make_jobs(60)
    parts = cells(jobs, None, 30, CANDIDATES["balanced"])
    order = predictor_v2.sampling_order(jobs, np.random.default_rng(0))
    sample = {key: 5 for key in choose(parts, order)}
    with pytest.raises(ValueError, match="places"):
        estimate(parts, dict(list(sample.items())[1:]), None)
    with pytest.raises(ValueError, match="not in the list"):
        estimate(parts, sample | {("app", "other"): 1}, None)
    with pytest.raises(ValueError, match="negative"):
        estimate(parts, sample | {next(iter(sample)): -1}, None)
