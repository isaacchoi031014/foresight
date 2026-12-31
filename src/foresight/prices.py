"""Model prices and cost calculation.

Money is stored as whole "nanodollars" (one billionth of a dollar). Whole
numbers avoid the small rounding errors that decimals cause in Python.
"""

from decimal import Decimal

NANODOLLARS_PER_DOLLAR = 1_000_000_000

# Confirm these before any paid run:
# https://platform.claude.com/docs/en/about-claude/pricing
PRICES_CHECKED_ON = "2026-12-25"

# Nanodollars per token: (input, output). $2 per million tokens = 2,000 each.
PRICES = {
    "claude-sonnet-5-5": (2_000, 10_000),
    "claude-sonnet-5-6": (2_000, 10_000),
    "claude-opus-5-5": (4_000, 20_000),
    "claude-opus-5-6": (4_000, 20_000),
}


# Cached input, as a fraction of the input price: (numerator, denominator).
CACHE_READ = (1, 20)  # 0.05 times.
CACHE_WRITE_5M = (5, 4)  # 1.25 times.
CACHE_WRITE_1H = (2, 1)


NO_PRICE = "No price is listed for model"  # recording.py looks for it.


def cost_of(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read: int = 0,
    cache_write_5m: int = 0,
    cache_write_1h: int = 0,
) -> int:
    """Return the cost of one request, in nanodollars.

    input_tokens are those neither read from nor written to the prompt cache.
    """
    if model not in PRICES:
        raise ValueError(f"{NO_PRICE} {model!r}.")
    if min(input_tokens, output_tokens, cache_read, cache_write_5m, cache_write_1h) < 0:
        raise ValueError("Token counts cannot be negative.")
    input_price, output_price = PRICES[model]
    cached = cached_input_cost(input_price, cache_read, cache_write_5m, cache_write_1h)
    return input_tokens * input_price + output_tokens * output_price + cached


def cached_input_cost(input_price: int, read: int, write_5m: int, write_1h: int) -> int:
    """Return what the cached tokens of a request cost, in nanodollars."""
    return sum(
        tokens * input_price * part // whole
        for tokens, (part, whole) in (
            (read, CACHE_READ),
            (write_5m, CACHE_WRITE_5M),
            (write_1h, CACHE_WRITE_1H),
        )
    )


def from_dollars(dollars: str | int | float | Decimal) -> int:
    """Convert dollars to nanodollars, rounding down."""
    return int(Decimal(str(dollars)) * NANODOLLARS_PER_DOLLAR)


def format_dollars(nanodollars: int) -> str:
    """Show nanodollars as readable dollars, for example $0.0123."""
    return f"${Decimal(nanodollars) / NANODOLLARS_PER_DOLLAR:.4f}"
