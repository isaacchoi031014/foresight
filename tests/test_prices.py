import pytest

from foresight.prices import cost_of, format_dollars, from_dollars


def test_cost_matches_published_prices():
    million = 1_000_000
    assert cost_of("claude-sonnet-5-5", million, million) == from_dollars(12)
    assert cost_of("claude-sonnet-5-6", million, million) == from_dollars(12)
    assert cost_of("claude-opus-5-5", million, million) == from_dollars(24)
    assert cost_of("claude-opus-5-6", million, million) == from_dollars(24)


def test_unknown_model_is_an_error():
    with pytest.raises(ValueError, match="No price"):
        cost_of("claude-unknown", 1, 1)


def test_negative_tokens_are_an_error():
    with pytest.raises(ValueError, match="negative"):
        cost_of("claude-sonnet-5-5", -1, 1)


def test_dollar_conversion_is_exact():
    assert from_dollars(0.1) + from_dollars(0.2) == from_dollars(0.3)
    assert format_dollars(from_dollars("1.5")) == "$1.5000"
