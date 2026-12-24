import numpy as np
import pytest

from foresight.baseline import job_estimates, simple_estimate
from foresight.predictor import choose_sample, predict
from foresight.trace import Call, Trace

PRICES = {"old": (2, 10), "new": (4, 20), "other": (1, 1)}


def trace(job_id="j1", version="original", run=0, calls=None):
    if calls is None:
        calls = (Call("old", 100, 10, 1), Call("other", 50, 5, 2))
    return Trace("app", version, job_id, run, calls)


def test_the_same_tokens_at_the_new_prices():
    assert simple_estimate(trace(), {"old": "new"}, PRICES) == 100 * 4 + 10 * 20 + 55


def test_job_estimates_for_the_predictor():
    [job] = job_estimates([trace()], {"old": "new"}, PRICES)
    assert (job.app_type, job.job_id, job.original_cost, job.simple_estimate, job.unchanged) == (
        "app",
        "j1",
        355,
        655,
        False,
    )


def test_unchanged_only_when_the_caller_says_so():
    assert not job_estimates([trace()], {}, PRICES)[0].unchanged
    assert job_estimates([trace()], {}, PRICES, versions_identical=True)[0].unchanged
    with pytest.raises(ValueError, match="cannot be identical"):
        job_estimates([trace()], {"old": "new"}, PRICES, versions_identical=True)


def test_the_predictor_accepts_the_estimates():
    jobs = job_estimates([trace(f"j{n}") for n in range(6)], {"old": "new"}, PRICES)
    rng = np.random.default_rng(0)
    chosen = choose_sample(jobs, 4, rng)
    measured = {job.key: job.simple_estimate for job in jobs if job.key in chosen}
    prediction = predict(jobs, measured, rng, draws=0)
    assert prediction.remaining == pytest.approx(655 * 2)  # The two jobs not measured.


@pytest.mark.parametrize(
    "originals, changes, message",
    [
        ([trace(), trace(run=1)], {}, "one run for each job"),
        ([trace(), trace("j2", version="x")], {}, "same version"),
        ([trace()], {"odl": "new"}, "no original trace uses"),
        ([trace()], {"old": "missing"}, "No price is listed"),
        ([trace(calls=())], {}, "is zero"),
    ],
)
def test_clear_errors(originals, changes, message):
    with pytest.raises(ValueError, match=message):
        job_estimates(originals, changes, PRICES)
