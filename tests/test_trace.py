import pytest

from foresight.trace import Call, Trace, check_unique, cost_of_trace

PRICES = {"a": (2, 10), "b": (1, 3)}


def make_trace(*calls, job_id="j1", run=0):
    return Trace("app", "v1", job_id, run, calls)


def test_cost_adds_every_call_at_its_own_price():
    trace = make_trace(Call("a", 100, 10, 1), Call("b", 5, 2, 2))
    assert cost_of_trace(trace, PRICES) == 100 * 2 + 10 * 10 + 5 + 2 * 3


def test_a_trace_without_calls_costs_nothing():
    assert cost_of_trace(make_trace(), PRICES) == 0


def test_calls_are_kept_as_a_tuple():
    assert Trace("app", "v1", "j", 0, [Call("a", 1, 1, 1)]).calls == (Call("a", 1, 1, 1),)


@pytest.mark.parametrize("tokens", [(-1, 0), (0, -1), (1.5, 0), (None, 0)])
def test_bad_token_counts_are_refused(tokens):
    with pytest.raises(ValueError, match="whole number"):
        Call("a", *tokens, order=1)


def test_an_unknown_model_is_an_error():
    with pytest.raises(ValueError, match="No price is listed for model 'z'"):
        cost_of_trace(make_trace(Call("z", 1, 1, 1)), PRICES)


def test_the_same_run_twice_is_an_error():
    check_unique([make_trace(run=0), make_trace(run=1), make_trace(job_id="j2")])
    with pytest.raises(ValueError, match="listed twice"):
        check_unique([make_trace(), make_trace()])
