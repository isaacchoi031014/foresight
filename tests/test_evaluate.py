"""Tests of the validation grader on artificial traces with known answers. They cost nothing."""

from dataclasses import replace

import numpy as np
import pytest

from foresight import evaluate
from foresight.evaluate import (
    CANNOT_SEPARATE,
    NOT_ACHIEVABLE,
    Comparison,
    ComparisonResult,
    Scores,
    SizeResult,
    Ungradable,
    double_output,
    grade_size,
    judge,
    leave_one_out,
    prepare,
    prepare_all,
    simulate,
)
from foresight.locked import LockedApplication
from foresight.trace import Call, Trace, cost_of_trace

PRICES = {"old": (2, 10), "new": (4, 20), "other": (2, 10)}
QUICK = {"repetitions": 40, "draws": 100}


def trace(job, tokens, *, version="original", run=0, model="old", app="shop", ended=None):
    call = Call(model, tokens[0], tokens[1], order=1)
    return Trace(app, version, f"j{job:03}", run, (call,), ended)


def versions(count=40, runs=1, factor=1.5, noise=0.0, model="old", app="shop", seed=7):
    """Original and changed traces. Each changed run costs factor times as much, give or take."""
    generator = np.random.default_rng(seed)
    original, changed = [], []
    for job in range(count):
        size = 1000 + 200 * job
        for run in range(runs):
            first = int(size * np.exp(generator.normal(0, noise)))
            second = int(size * factor * np.exp(generator.normal(0, noise)))
            original.append(trace(job, (first, first // 10 * 2), run=run, app=app))
            changed.append(
                trace(
                    job,
                    (second, second // 10 * 2),
                    version="changed",
                    run=run,
                    model=model,
                    app=app,
                )
            )
    return tuple(original), tuple(changed)


def comparison(name="c", kind="model", changes=None, runs=1, min_jobs=1, app="shop", **settings):
    original, changed = versions(runs=runs, app=app, **settings)
    return Comparison(
        name, app, kind, original, changed, changes or {}, runs_per_job=runs, min_jobs=min_jobs
    )


def test_a_proportional_change_is_predicted_without_error():
    result = grade_size(prepare(comparison(factor=1.5), PRICES), 10, **QUICK)
    assert result.methods["foresight"].error == pytest.approx(0, abs=1e-12)
    assert result.methods["ungrouped"].error == pytest.approx(0, abs=1e-12)
    assert result.methods["foresight"].share_close == 1
    assert result.coverage == 1
    assert result.methods["simple"].error == pytest.approx(1 / 3)  # It misses the 50% rise.
    assert result.methods["random"].error > 0  # It ignores how big the jobs are.


def test_identical_versions():
    original, _ = versions()
    same = Comparison("c", "shop", "model", original, original)
    result = grade_size(prepare(same, PRICES), 10, **QUICK)
    for method in ("foresight", "simple", "ungrouped"):
        assert result.methods[method].error == pytest.approx(0, abs=1e-12)
    assert result.coverage == 1 and result.above == 0 and result.below == 0
    assert result.width_median == pytest.approx(0, abs=1e-12)
    assert result.methods["simple"].sample_cost == 0


def test_the_simple_estimate_uses_the_new_models_price():
    jobs = prepare(comparison(changes={"old": "new"}, model="new", factor=1.0), PRICES)
    assert (jobs.simple == 2 * jobs.original).all()


def test_methods_b_and_c_agree_with_a_calculation_in_plain_python():
    size, seed = 3, 5
    tokens = [(100, 10), (200, 40), (300, 20), (900, 90), (1000, 10), (50, 5)]
    after = [(130, 10), (500, 40), (310, 25), (700, 90), (2000, 30), (60, 5)]
    original = tuple(trace(i, t) for i, t in enumerate(tokens))
    changed = tuple(trace(i, t, version="changed", model="new") for i, t in enumerate(after))
    jobs = prepare(Comparison("c", "shop", "model", original, changed, {"old": "new"}), PRICES)
    out = simulate(jobs, size, seed=seed, repetitions=20, draws=50)

    old_cost = [i * 2 + o * 10 for i, o in tokens]
    simple = [i * 4 + o * 20 for i, o in tokens]
    new_cost = [i * 4 + o * 20 for i, o in after]
    generator = evaluate.stream(seed, "shop", evaluate.RANDOM_SAMPLES, size)
    for r in range(20):
        picked = {int(i) for i in generator.choice(6, size=size, replace=False)}
        rest = [i for i in range(6) if i not in picked]
        paid = sum(new_cost[i] for i in picked)
        assert out["random"][r] == pytest.approx(paid / size * len(rest))
        ratio = paid / sum(simple[i] for i in picked)
        assert out["ungrouped"][r] == pytest.approx(ratio * sum(simple[i] for i in rest))
        assert out["random_actual"][r] == sum(new_cost[i] for i in rest)
        assert out["random_cost"][r] == paid

    largest, middle = evaluate.job_ratios(jobs, largest=2)
    by_hand = sorted((n / o for n, o in zip(new_cost, old_cost)), reverse=True)
    assert [ratio for _, ratio in largest] == pytest.approx(by_hand[:2])
    assert largest[0][0] == "j004"
    assert middle == pytest.approx((by_hand[2] + by_hand[3]) / 2)


def test_each_method_is_graded_on_its_own_unseen_jobs():
    jobs = prepare(comparison(noise=0.3), PRICES)
    out = simulate(jobs, 10, **QUICK)
    total = jobs.changed[:, 0].sum()
    assert (out["actual"] + out["sample_cost"] == total).all()
    assert (out["random_actual"] + out["random_cost"] == total).all()
    assert (out["actual"] != out["random_actual"]).any()


def spy_on_predict(monkeypatch):
    calls = []
    real = evaluate.predict

    def recording(jobs, measured, rng, draws):
        calls.append((list(jobs), dict(measured), draws))
        return real(jobs, measured, rng, draws)

    monkeypatch.setattr(evaluate, "predict", recording)
    return calls


def test_the_predictor_sees_only_the_drawn_runs_and_the_sampled_changed_costs(monkeypatch):
    jobs = prepare(comparison(count=12, runs=4, noise=0.5), PRICES)
    calls = spy_on_predict(monkeypatch)
    simulate(jobs, 5, seed=3, repetitions=30, draws=50)
    original = evaluate.run_picks(3, jobs, evaluate.ORIGINAL_RUNS, 30)
    changed = evaluate.run_picks(3, jobs, evaluate.CHANGED_RUNS, 30)
    assert len(calls) == 30
    for r, (estimates, measured, draws) in enumerate(calls):
        assert [e.original_cost for e in estimates] == [
            jobs.original[i, run] for i, run in enumerate(original[r])
        ]
        assert not any(e.unchanged for e in estimates) and draws == 50
        assert len(measured) == 5
        for i, job_id in enumerate(jobs.job_ids):
            if ("shop", job_id) in measured:
                assert measured["shop", job_id] == jobs.changed[i, changed[r, i]]
    assert len({tuple(row) for row in original}) > 1
    assert (original != changed).any()  # Drawn independently.


def test_comparisons_of_one_application_share_original_runs_and_samples(monkeypatch):
    first = comparison("a", count=15, runs=4, noise=0.4)
    second = replace(
        first,
        name="b",
        changed=tuple(replace(t, calls=double_output(t).calls) for t in first.changed),
    )
    seen = []
    for one in (first, second):
        calls = spy_on_predict(monkeypatch)
        simulate(prepare(one, PRICES), 5, **QUICK)
        seen.append([([e.original_cost for e in c[0]], sorted(c[1])) for c in calls])
        monkeypatch.undo()
    assert seen[0] == seen[1]


def test_results_do_not_depend_on_workers_or_on_the_other_comparisons():
    listed = [comparison(n, count=35, runs=4, noise=0.4) for n in ("a", "b")]
    settings = {"sizes": (5, 30), "repetitions": 15, "draws": 50}
    ready, problems = prepare_all(listed, PRICES)
    alone = evaluate.evaluate(listed[1:], ready, problems, **settings)
    one = evaluate.evaluate(listed, ready, problems, workers=1, **settings)
    two = evaluate.evaluate(listed, ready, problems, workers=2, **settings)
    assert one == two
    assert one[1] == alone[0]
    assert len(one[0].pairings) == 16


def test_perfect_knowledge_on_a_case_worked_by_hand():
    # Four jobs. Each costs 100 or 300 on the changed version, at random.
    original = tuple(trace(j, (10, 8), run=r) for j in range(4) for r in range(2))
    changed = tuple(
        trace(j, ((100, 300)[r] // 2, 0), version="changed", run=r)
        for j in range(4)
        for r in range(2)
    )
    jobs = prepare(Comparison("c", "shop", "model", original, changed, runs_per_job=2), PRICES)
    out = simulate(jobs, 3, repetitions=400, draws=50)
    # One job is unseen. Its average cost is 200, and it really costs 100 or 300.
    assert set(out["mean_actual"]) == {200}
    assert set(out["actual"]) == {100, 300}
    result = evaluate.summarise(3, out, repeated=True)
    cheap = (out["actual"] == 100).mean()
    assert result.perfect.error == pytest.approx(cheap * 1.0 + (1 - cheap) / 3)
    assert result.perfect.share_close == 0
    assert result.mean_methods["simple"].error == pytest.approx(abs(100 - 200) / 200)


def test_perfect_knowledge_needs_repeated_runs():
    result = grade_size(prepare(comparison(), PRICES), 10, **QUICK)
    assert result.perfect is None and result.mean_methods is None


def test_coverage_is_near_90_percent_with_moderate_noise():
    jobs = prepare(comparison(count=100, noise=0.25, seed=1), PRICES)
    results = {
        seed: grade_size(jobs, 30, seed=seed, repetitions=200, draws=500) for seed in (0, 1)
    }
    for result in results.values():
        assert 0.80 <= result.coverage <= 0.98


def test_too_large_a_sample_is_not_available():
    result = grade_size(prepare(comparison(count=30), PRICES), 30, **QUICK)
    assert "no unseen job" in result.problem


@pytest.mark.parametrize(
    ("broken", "reason"),
    [
        (lambda c: replace(c, changed=c.changed[:-1]), "do not have 4"),  # Three runs of one job.
        (lambda c: replace(c, changed=c.changed[:-4]), "do not have 4"),  # A job is missing.
        (lambda c: replace(c, min_jobs=11), "Only 10 jobs"),
        (lambda c: replace(c, problem="no token count"), "no token count"),
        (
            lambda c: replace(c, changed=(replace(c.changed[0], calls=()), *c.changed[1:])),
            "cost of zero",
        ),
    ],
)
def test_incomplete_records_cannot_be_graded(broken, reason):
    with pytest.raises(Ungradable, match=reason):
        prepare(broken(comparison(count=10, runs=4)), PRICES)


def test_unmatched_jobs_are_left_out_and_counted():
    one = comparison(count=10)
    jobs = prepare(replace(one, changed=one.changed[1:]), PRICES)
    assert (jobs.count, jobs.unmatched_original, jobs.unmatched_changed) == (9, 1, 0)


def with_second_model(one, model):
    extra = replace(one.original[0], calls=(*one.original[0].calls, Call(model, 1, 1, 2)))
    return replace(one, original=(extra, *one.original[1:]))


@pytest.mark.parametrize(
    ("broken", "reason"),
    [
        (lambda c: with_second_model(c, "other"), "No new model is given for: other"),
        (lambda c: with_second_model(c, "unlisted"), "No price is listed for: unlisted"),
        (lambda c: replace(c, model_changes={"old": "new", "gone": "new"}), "request uses: gone"),
        (lambda c: replace(c, model_changes={"old": "unlisted"}), "No price is listed"),
    ],
)
def test_model_names_that_do_not_fit_make_a_comparison_ungradable(broken, reason):
    one = broken(comparison(changes={"old": "new"}))
    ready, problems = prepare_all([one], PRICES)
    assert not ready and reason in problems["c"]


def test_programming_errors_are_not_hidden():
    one = comparison()
    with pytest.raises(ValueError, match="same version"):
        prepare_all([replace(one, original=(*one.original, *one.changed))], PRICES)


def test_without_an_overall_result_the_figures_cover_the_graded_comparisons():
    overall = judge(fourteen(c3={"problem": "bad"}, c12={"share": 0.5}))
    assert overall.passed is None and overall.improved is None
    assert (overall.graded, overall.met) == (13, 12)
    assert overall.errors["foresight"] == pytest.approx(0.03)
    assert overall.by_kind["model"]["count"] == 9 and overall.by_kind["agent"]["met"] == 3
    assert len(overall.claims) == 1 and "agent changes" in overall.claims[0]


@pytest.mark.parametrize("app", ["telecom", "swebench"])
def test_locked_applications_are_refused(app):
    with pytest.raises(LockedApplication):
        prepare(comparison(app=app), PRICES)


def test_output_tokens_are_doubled_and_priced_by_call():
    one = trace(0, (100, 20))
    assert cost_of_trace(double_output(one), PRICES) == 100 * 2 + 40 * 10


# --- The pass criteria ---


def made(
    name, kind="model", *, share=0.9, coverage=0.9, error=0.03, simple=0.08, random=0.06,
    perfect=None, problem=None,
):  # fmt: skip
    methods = {
        "foresight": Scores(error, error, share),
        "simple": Scores(simple, simple, 0.5),
        "random": Scores(random, random, 0.5),
        "ungrouped": Scores(random, random, 0.5),
    }
    size = SizeResult(
        30, methods=methods, coverage=coverage, above=0.05, below=0.05,
        perfect=None if perfect is None else Scores(0.1, 0.1, perfect),
    )  # fmt: skip
    return ComparisonResult(
        name, "shop", kind, problem, sizes={30: size}, largest_ratios=[("j", 2.0)],
        median_ratio=1.0,
    )  # fmt: skip


def fourteen(**changes):
    """10 model changes and 4 agent changes, all good unless changes say otherwise."""
    results = [made(f"c{i}", "model" if i < 10 else "agent") for i in range(14)]
    for index, values in changes.items():
        i = int(index[1:])
        results[i] = made(f"c{i}", "model" if i < 10 else "agent", **values)
    return results


def test_all_good_passes():
    overall = judge(fourteen())
    assert overall.passed is True and overall.met == 14 and overall.claims == []
    assert overall.smaller_than_simple == 14


@pytest.mark.parametrize(
    ("values", "met"),
    [
        ({"share": 0.80, "coverage": 0.85}, True),  # Exactly on both limits.
        ({"share": 0.799}, False),
        ({"coverage": 0.849}, False),
    ],
)
def test_the_limits_of_one_comparison(values, met):
    assert judge(fourteen(c0=values)).met == (14 if met else 13)


def test_twelve_of_fourteen_is_enough_and_eleven_is_not():
    bad = {"share": 0.5}
    assert judge(fourteen(c0=bad, c1=bad)).passed is True
    overall = judge(fourteen(c0=bad, c1=bad, c2=bad))
    assert overall.met == 11 and overall.passed is False and overall.improved


@pytest.mark.parametrize("method", ["simple", "random"])
def test_a_tie_in_average_error_is_not_an_improvement(method):
    results = [made(f"c{i}", **{method: 0.03}) for i in range(14)]
    overall = judge(results)
    assert overall.enough_met and overall.improved is False and overall.passed is False


def test_the_average_weights_comparisons_equally_and_must_beat_both():
    # One comparison is very bad for Foresight and pulls its average above random sampling.
    overall = judge(fourteen(c0={"error": 0.60, "simple": 0.9}))
    assert overall.errors["foresight"] == pytest.approx((13 * 0.03 + 0.60) / 14)
    assert overall.passed is False


@pytest.mark.parametrize("bad", [{"problem": "cost of zero"}])
def test_one_ungradable_comparison_means_no_overall_result(bad):
    overall = judge(fourteen(c3=bad))
    assert overall.passed is None and "cost of zero" in overall.reasons[0]


def test_a_missing_comparison_means_no_overall_result():
    assert judge(fourteen()[:13]).passed is None
    results = fourteen()
    results[0] = replace(results[0], sizes={})
    assert judge(results).passed is None


def test_agent_changes_may_not_be_claimed_unless_all_four_pass():
    overall = judge(fourteen(c13={"share": 0.5}))
    assert overall.passed is True
    assert overall.by_kind["agent"]["met"] == 3 and overall.by_kind["model"]["met"] == 10
    assert any("agent changes" in claim for claim in overall.claims)


@pytest.mark.parametrize(("random", "unclear"), [(0.0349, True), (0.035, False), (0.026, True)])
def test_a_small_difference_to_random_sampling_is_not_clear(random, unclear):
    overall = judge([made(f"c{i}", "agent" if i > 9 else "model", random=random) for i in range(14)])
    assert any("no clear difference" in claim for claim in overall.claims) is unclear


def test_how_a_failure_is_explained():
    cases = evaluate.failure_cases(
        [
            made("hopeless", share=0.5, perfect=0.79),
            made("possible", share=0.5, perfect=0.80),
            made("one-run", share=0.5),
            made("range", coverage=0.5, perfect=0.1),
            made("fine", perfect=0.1),
        ]
    )
    assert NOT_ACHIEVABLE in cases["hopeless"]
    assert NOT_ACHIEVABLE not in cases["possible"]
    assert CANNOT_SEPARATE in cases["one-run"]
    assert NOT_ACHIEVABLE not in cases["range"] and "fine" not in cases


def test_a_prediction_exactly_10_percent_off_is_close():
    scores = evaluate.score(np.array([110.0, 90.0, 110.01]), np.array([100.0] * 3))
    assert scores.share_close == pytest.approx(2 / 3)


def test_leave_one_out_finds_the_job_that_decides(monkeypatch):
    monkeypatch.setattr(evaluate, "COMPARISONS", 1)
    monkeypatch.setattr(evaluate, "COMPARISONS_NEEDED", 1)
    one = comparison(count=36, kind="model")
    # One job becomes far dearer. When it is not sampled, the prediction is far off.
    wild = one.changed[5]
    calls = (replace(wild.calls[0], input_tokens=2_000_000),)
    changed = (*one.changed[:5], replace(wild, calls=calls), *one.changed[6:])
    ready, problems = prepare_all([replace(one, changed=changed)], PRICES)
    settings = {"repetitions": 100, "draws": 50}
    results = evaluate.evaluate([one], ready, problems, sizes=(30,), **settings)
    assert judge(results).passed is False
    check = leave_one_out(results, ready, **settings)
    assert check.removals == 36
    assert check.changed_by == ["shop/j005"] and check.fragile
    assert (check.met_lowest, check.met_highest) == (0, 1)
