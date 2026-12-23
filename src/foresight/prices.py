"""Model prices and cost calculation.

Money is stored as whole "nanodollars" (one billionth of a dollar). Whole
numbers avoid the small rounding errors that decimals cause in Python.
"""

from decimal import Decimal

NANODOLLARS_PER_DOLLAR = 1_000_000_000

# Confirm these before any paid run:
# https://platform.claude.com/docs/en/about-claude/pricing
PRICES_CHECKED_ON = "2026-12-23"

# Nanodollars per token: (input, output). $2 per million tokens = 2,000 each.
PRICES = {
    "claude-sonnet-5-5": (2_000, 10_000),
    "claude-sonnet-5-6": (2_000, 10_000),
    "claude-opus-5-5": (4_000, 20_000),
    "claude-opus-5-6": (4_000, 20_000),
}


def cost_of(model: str, input_tokens: int, output_tokens: int) -> int:
    """Return the cost of one request, in nanodollars."""
    if model not in PRICES:
        raise ValueError(f"No price is listed for model {model!r}.")
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("Token counts cannot be negative.")
    input_price, output_price = PRICES[model]
    return input_tokens * input_price + output_tokens * output_price


def from_dollars(dollars: str | int | float | Decimal) -> int:
    """Convert dollars to nanodollars, rounding down."""
    return int(Decimal(str(dollars)) * NANODOLLARS_PER_DOLLAR)


def format_dollars(nanodollars: int) -> str:
    """Show nanodollars as readable dollars, for example $0.0123."""
    return f"${Decimal(nanodollars) / NANODOLLARS_PER_DOLLAR:.4f}"
