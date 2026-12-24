from foresight.list_prices import LIST_PRICES
from foresight.prices import PRICES
from foresight.trace import Call, Trace, cost_of_trace


def test_the_first_experiment_prices_are_unchanged():
    assert PRICES.items() <= LIST_PRICES.items()


def test_prices_of_the_other_models():
    assert LIST_PRICES["gpt-4.1-2025-04-14"] == (2_000, 8_000)
    assert LIST_PRICES["gpt-4.1-mini-2025-04-14"] == (400, 1_600)
    assert LIST_PRICES["o4-mini-2025-04-16"] == (1_100, 4_400)
    assert LIST_PRICES["claude-3-7-sonnet-20250219"] == (3_000, 15_000)
    assert LIST_PRICES["claude-opus-4-5"] == (5_000, 25_000)
    assert LIST_PRICES["gpt-5.2-2025-12-11"] == (1_750, 14_000)
    assert LIST_PRICES["DeepSeek-V3.2"] == (280, 420)
    assert LIST_PRICES["Kimi-K2.5"] == (600, 3_000)


def test_the_long_price_is_applied_call_by_call():
    calls = [
        Call("gemini-3-pro-preview", 200_000, 10, 1),  # At the limit: short price.
        Call("gemini-3-pro-preview", 200_001, 10, 2),
    ]
    trace = Trace("a", "v", "j", 0, calls)
    short = 200_000 * 2_000 + 10 * 12_000
    long = 200_001 * 4_000 + 10 * 18_000
    assert cost_of_trace(trace, LIST_PRICES) == short + long
