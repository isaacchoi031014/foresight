"""Tests of the stress situations on artificial traces."""

from functools import partial

import numpy as np
import pytest

from foresight import stress
from foresight.stress import (
    SITUATIONS,
    Situation,
    affected_count,
    jobs_needed,
    large_list_share,
    one_kind_of_user,
    random_jobs,
    unchanged_application,
)
from test_evaluate import PRICES, comparison


@pytest.mark.parametrize(
    ("jobs", "percent", "count"),
    [(50, 1, 1), (50, 5, 3), (100, 5, 5), (114, 5, 6), (114, 1, 1), (10, 1, 1), (30, 5, 2),
     (50, 20, 10), (114, 20, 23)],
)  # fmt: skip
def test_numbers_of_jobs_are_rounded_halves_up_and_at_least_one(jobs, percent, count):
    assert affected_count(jobs, percent) == count


def test_random_jobs_are_made_dearer():
    changed = np.arange(1, 51) * 100
    result = random_jobs(changed, changed, np.random.default_rng(0), percent=5, factor=10)
    assert sorted(set((result / changed).tolist())) == [1, 10]
    assert (result != changed).sum() == 3
    assert changed[0] == 100  # The input is not altered.


def test_one_kind_of_user_is_chosen_by_original_cost():
    changed = np.full(10, 100)
    original = np.array([5, 1, 9, 2, 8, 3, 7, 4, 6, 0])
    top = one_kind_of_user(changed, original, None, percent=20, factor=3, top=True)
    bottom = one_kind_of_user(changed, original, None, percent=20, factor=3, top=False)
    assert np.flatnonzero(top == 300).tolist() == [2, 4]
    assert np.flatnonzero(bottom == 300).tolist() == [1, 9]


def test_an_unchanged_application_is_exact_and_stress_changes_only_the_changed_cost():
    jobs = unchanged_application(comparison(count=40, runs=4, noise=0.4), PRICES)
    found = stress.stress_test(
        {"unchanged shop": jobs}, repetitions=30, draws=50, list_repetitions=3
    )
    by_name = {f.situation: f for f in found}
    assert len(found) == len(SITUATIONS) - 1
    assert by_name["20% of jobs cost 10x"].result.perfect is None  # Would not fit.
    # Every job's output doubles: the correction handles it well, the simple estimate cannot.
    longer = by_name["output tokens doubled"].result
    assert longer.methods["simple"].error > 0.3
    assert longer.methods["foresight"].error < 0.05
    assert by_name["20% of jobs cost 10x"].result.methods["foresight"].error > 0.05


def test_jobs_needed():
    jobs = unchanged_application(comparison(count=40), PRICES)
    same = Situation("same")
    assert large_list_share(jobs, same, 10, repetitions=5) == 1
    assert jobs_needed(jobs, same, repetitions=5) == 10
    hard = Situation("hard", partial(random_jobs, percent=1, factor=1000))
    assert jobs_needed(jobs, hard, sizes=(10, 20), repetitions=10) is None


def test_the_simulated_lists_have_1000_jobs(monkeypatch):
    lengths = []
    real = stress.predict

    def recording(jobs, measured, rng, draws):
        lengths.append((len(jobs), len({j.job_id for j in jobs}), len(measured)))
        return real(jobs, measured, rng, draws)

    monkeypatch.setattr(stress, "predict", recording)
    jobs = unchanged_application(comparison(count=12), PRICES)
    large_list_share(jobs, Situation("same"), 50, repetitions=2)
    assert lengths == [(1000, 1000, 50)] * 2
