"""Tests of the feature check, with artificial jobs only."""

import numpy as np
import pytest

from foresight.predictor import JobEstimate
from foresight.trace import Call, Trace
from validation import compare_v3, feature_check

PRICES = {"old": (1, 2), "new": (3, 5)}


def test_the_features_come_from_the_original_at_the_new_price():
    calls = (
        Call("old", 700, 9, order=2),
        Call("old", 100, 50, order=1, cache_read_tokens=20),
    )
    found = feature_check.features(Trace("a", "v", "j", 0, calls), {"old": "new"}, PRICES)
    # Reading costs 3 per token. The first request is the one with the lowest order.
    assert found[0] >= 3 * 800 and found[0] < 3 * 821
    assert found[1:] == (2.0, 120.0)


def test_leave_one_out_is_the_same_as_fitting_without_each_job():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(25, 2))
    y = 3 + x @ [2.0, -1.0] + rng.normal(size=25)
    full = np.column_stack([np.ones(25), x])
    hat = full @ np.linalg.inv(full.T @ full) @ full.T
    known = (y - hat @ y) / (1 - np.diag(hat))  # The textbook shortcut.
    assert feature_check.leave_one_out(x, y) == pytest.approx(known)
    assert feature_check.ridge_leave_one_out(x, y, 1e-12) == pytest.approx(known)


def test_a_feature_that_only_one_job_has_or_a_duplicate_is_harmless():
    rng = np.random.default_rng(4)
    x, y = rng.normal(size=20), rng.normal(size=20)
    plain = feature_check.leave_one_out(x, y)
    assert feature_check.leave_one_out(np.column_stack([x, 3 * x]), y) == pytest.approx(plain)
    single = feature_check.leave_one_out(np.column_stack([x, np.arange(20) == 7]), y)
    assert np.isfinite(single).all() and single[7] == pytest.approx(plain[7])


def test_the_expected_error_agrees_with_drawing_samples():
    rng = np.random.default_rng(5)
    y = 100 + rng.normal(size=100) * 10
    groups = [np.arange(60), np.arange(60, 85), np.arange(85, 100)]
    found = feature_check.expected_error(y - y.mean(), groups, y.sum())
    gaps = []
    for _ in range(4000):
        gap = 0.0
        for group, ran in zip(groups, (18, 8, 4)):
            mixed = rng.permutation(y[group])
            gap += (len(group) - ran) * mixed[:ran].mean() - mixed[ran:].sum()
        gaps.append(gap / y.sum())
    assert found == pytest.approx(np.std(gaps), rel=0.06)
    assert feature_check.learning(10**9, 3) == pytest.approx(1.12**0.5)


def test_a_column_that_does_not_vary_changes_nothing():
    rng = np.random.default_rng(2)
    x, y = rng.normal(size=(20, 1)), rng.normal(size=20)
    wide = np.column_stack([x, np.ones(20)])
    assert feature_check.leave_one_out(wide, y) == pytest.approx(feature_check.leave_one_out(x, y))


def case_with(changed, simple):
    jobs = tuple((JobEstimate("a", f"{i:03}", int(s), int(s), False),) for i, s in enumerate(simple))
    return compare_v3.Case("c", "s", "a", jobs, np.array(changed).reshape(-1, 1), (30,), 30)


def test_useful_features_lower_the_error_and_useless_ones_do_not():
    rng = np.random.default_rng(3)
    simple = rng.integers(10_000, 90_000, size=300)
    extra = rng.integers(1, 100, size=(300, 3)).astype(float)
    noise = rng.normal(0, 1000, size=300)
    known = [[tuple(row)] for row in extra]

    def ratio(changed):
        found = feature_check.check(case_with(changed.astype(int), simple), known)
        return {name: value / found["v2"] for name, value in found.items()}

    useful, useless = ratio(simple + 500 * extra[:, 1] + noise), ratio(simple + noise)
    assert useful["all"] < 0.15 and useful["requests"] < 0.15
    assert useful["input part"] == pytest.approx(1, abs=0.05)
    assert 1.02 < useless["all"] < 1.1  # Only the cost of learning.


def test_each_application_counts_once_and_the_rule_is_applied():
    cases = [compare_v3.Case(n, "s", app, (), np.zeros((0, 1)), (30,), 30)
             for n, app in (("1", "a"), ("2", "a"), ("3", "b"))]  # fmt: skip
    results = [{"v2": 0.3, "all": 0.2}, {"v2": 0.1, "all": 0.1}, {"v2": 0.1, "all": 0.12}]
    verdict = feature_check.judge(cases, results)
    assert verdict["ratio"]["all"] == pytest.approx((0.15 + 0.12) / (0.2 + 0.1))
    assert verdict["without"] == pytest.approx({"a": 1.2, "b": 0.75})
    assert verdict["continue"]
    results[2]["all"] = 0.14
    assert not feature_check.judge(cases, results)["continue"]


def test_an_effect_is_found_in_uneven_costs_with_several_runs():
    rng = np.random.default_rng(6)
    size = np.exp(rng.normal(10, 1, size=(200, 1)))  # A few jobs are far larger than the others.
    same = np.repeat(size, 4, axis=1)
    steps = rng.integers(1, 40, size=(200, 4)).astype(float)
    noise = rng.normal(size=(200, 4)) * 9000
    jobs = tuple(tuple(JobEstimate("a", f"{i:03}", int(s), int(s), False) for s in row)
                 for i, row in enumerate(same))  # fmt: skip
    level = np.repeat(rng.integers(1, 40, size=(200, 1)), 4, axis=1).astype(float)
    changed = (2 * same + 500 * level + 90_000 + noise).astype(int)
    known = [[(float(s) / 2, float(n), float(m)) for s, n, m in zip(*rows)]
             for rows in zip(same, level, steps)]  # fmt: skip
    case = compare_v3.Case("c", "s", "a", jobs, changed, (30,), 30)
    found = feature_check.check(case, known)
    # Noise of 9000 and a feature worth 500 * 11.3 = 5600: sqrt(1 / (1 + 0.39)) = 0.85.
    assert found["requests"] / found["v2"] == pytest.approx(0.86, abs=0.05)
    assert found["all"] / found["v2"] < 0.95


def test_features_are_joined_to_the_right_job_and_run():
    jobs = tuple(tuple(JobEstimate("a", name, 1, 10 * i + r + 1, False) for r in range(2))
                 for i, name in enumerate("xyz"))  # fmt: skip
    case = compare_v3.Case("c", "s", "a", jobs, np.ones((3, 2)), (30,), 30)
    runs = {name: [((10 * i + r,), 10 * i + r + 1) for r in range(2)] for i, name in enumerate("xyz")}
    shuffled = {name: runs[name] for name in "zxy"}
    assert feature_check.in_order(case, shuffled) == [[(0,), (1,)], [(10,), (11,)], [(20,), (21,)]]
    with pytest.raises(ValueError, match="other runs"):
        feature_check.in_order(case, runs | {"y": runs["y"][::-1]})
    with pytest.raises(ValueError, match="differ"):
        feature_check.in_order(case, runs | {"y": runs["y"][:1]})
