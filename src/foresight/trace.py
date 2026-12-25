"""One common way to write down what an AI application did.

A "trace" is the record of one run of one job: the list of requests it sent to
AI models, with the number of tokens of each. Every importer turns its own kind
of record into traces, so the rest of Foresight does not need to know where the
records came from or what kind of application made them.

All costs are in nanodollars.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from foresight.prices import cached_input_cost


@dataclass(frozen=True)
class TieredPrice:
    """A price that rises for long inputs. Each call is priced on its own."""

    threshold: int  # A call with more input tokens than this pays the long price.
    short: tuple[int, int]
    long: tuple[int, int]  # For the whole call, not only the tokens above.


# A price table: model name -> (input price, output price), per token, in
# nanodollars, or a TieredPrice.
Prices = Mapping[str, tuple[int, int] | TieredPrice]


@dataclass(frozen=True)
class Call:
    """One request to an AI model."""

    model: str
    input_tokens: int
    output_tokens: int
    order: int  # The position of the call within its trace. Smaller comes first.
    call_id: str | None = None
    parent_id: str | None = None  # What started this call, if the record says.
    # Input read from or written to the prompt cache; input_tokens leaves it out.
    cache_read_tokens: int = 0
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0

    def __post_init__(self):
        for name in ("input_tokens", "output_tokens", "cache_read_tokens",
                     "cache_write_5m_tokens", "cache_write_1h_tokens"):
            tokens = getattr(self, name)
            if type(tokens) is not int or tokens < 0:
                raise ValueError(f"{name} must be a whole number of 0 or more, not {tokens!r}.")


@dataclass(frozen=True)
class Trace:
    """One run of one job."""

    app: str  # Only a name used to group jobs. Nothing depends on what it says.
    version: str
    job_id: str
    run: int
    calls: tuple[Call, ...]
    ended_early: str | None = None  # Why the run stopped before finishing, if it did.

    def __post_init__(self):
        # A tuple cannot be changed later, unlike a list.
        object.__setattr__(self, "calls", tuple(self.calls))

    @property
    def key(self) -> tuple[str, str, str, int]:
        return (self.app, self.version, self.job_id, self.run)


def cost_of_trace(trace: Trace, prices: Prices) -> int:
    """Return what all the calls of a trace cost at these prices, in nanodollars."""
    total = 0
    for call in trace.calls:
        input_price, output_price = price_of(call.model, prices, all_input(call))
        total += call.input_tokens * input_price + call.output_tokens * output_price
        total += cached_input_cost(
            input_price,
            call.cache_read_tokens,
            call.cache_write_5m_tokens,
            call.cache_write_1h_tokens,
        )
    return total


def all_input(call: Call) -> int:
    """Return all the input tokens of a call, cached or not."""
    return (
        call.input_tokens + call.cache_read_tokens
        + call.cache_write_5m_tokens + call.cache_write_1h_tokens
    )


def price_of(model: str, prices: Prices, input_tokens: int) -> tuple[int, int]:
    """Return the (input, output) price of one token in a call with this much input."""
    if model not in prices:
        raise ValueError(f"No price is listed for model {model!r}.")
    price = prices[model]
    if isinstance(price, TieredPrice):
        return price.long if input_tokens > price.threshold else price.short
    return price


def check_unique(traces: Iterable[Trace]) -> None:
    """Raise an error if the same run of a job appears twice."""
    seen = set()
    for trace in traces:
        if trace.key in seen:
            raise ValueError(f"Trace listed twice (app, version, job_id, run): {trace.key}")
        seen.add(trace.key)
