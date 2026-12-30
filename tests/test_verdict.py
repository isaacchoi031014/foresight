"""Tests of the rule that turns a prediction into a result."""

import math

import pytest

from foresight import verdict
from foresight.predictor_v2 import _t_95

SAME_DIFFERENCE = [(100, 120)] * 5  # Every job is 20 dearer: the jobs show it surely.


def judge(predicted, low, high, pairs=SAME_DIFFERENCE, original=1000):
    found = verdict.judge(original, predicted, low, high, pairs)
    return found.result, found.failed


@pytest.mark.parametrize(("predicted", "low", "high", "expected"), [
    (1100, 1010, 1200, (verdict.CLEAR_INCREASE, None)),  # Exactly 10% is large.
    (1099.9, 1010, 1200, (verdict.NO_CLEAR_CHANGE, None)),
    (1140, 1000, 1340, (verdict.POSSIBLE_INCREASE, verdict.RANGE)),  # Touching 0 is not clear.
    (1140, 970, 1340, (verdict.POSSIBLE_INCREASE, verdict.RANGE)),
    (1140, 1001, 1340, (verdict.CLEAR_INCREASE, None)),
])  # fmt: skip
def test_increases_at_their_boundaries(predicted, low, high, expected):
    assert judge(predicted, low, high) == expected


@pytest.mark.parametrize(("predicted", "low", "high", "expected"), [
    (900, 800, 990, (verdict.CLEAR_DECREASE, None)),
    (900.1, 800, 990, (verdict.NO_CLEAR_CHANGE, None)),
    (850, 700, 1000, (verdict.POSSIBLE_DECREASE, verdict.RANGE)),
])  # fmt: skip
def test_decreases_at_their_boundaries(predicted, low, high, expected):
    pairs = [(100, 80)] * 5
    assert judge(predicted, low, high, pairs) == expected


@pytest.mark.parametrize(("predicted", "low", "high"), [(None, None, None), (1500, None, None)])
def test_no_prediction_or_no_range_is_no_result(predicted, low, high):
    assert judge(predicted, low, high) == (verdict.NO_RESULT, None)


def test_the_paired_condition_matches_a_calculation_by_hand():
    # d = 10, 20, 30: sum 60, sd 10, n 3, so the limit is t(2) * sqrt(3) * 10 = 49.96.
    assert _t_95(2) * math.sqrt(3) * 10 == pytest.approx(49.96, abs=0.05)
    assert judge(1200, 1100, 1300, [(100, 110), (100, 120), (100, 130)])[0] == verdict.CLEAR_INCREASE
    # d = 0, 20, 40: sum 60, sd 20, so the limit is twice as high.
    assert judge(1200, 1100, 1300, [(100, 100), (100, 120), (100, 140)]) == (
        verdict.POSSIBLE_INCREASE, verdict.JOBS)


def test_one_dominant_job_is_not_clear():
    pairs = [(100, 100)] * 29 + [(100, 1100)]
    assert judge(1300, 1100, 1500, pairs) == (verdict.POSSIBLE_INCREASE, verdict.JOBS)


@pytest.mark.parametrize("pairs", [
    [], [(100, 200)], [(100, 100)] * 5, [(100, 80)] * 5,  # None, one, no change, the wrong way.
])  # fmt: skip
def test_jobs_that_cannot_show_the_direction(pairs):
    assert judge(1200, 1100, 1300, pairs) == (verdict.POSSIBLE_INCREASE, verdict.JOBS)
