"""Standard list prices of the models in records made by other people.

The prices of the first experiment stay in prices.py. This file adds older
models of other records, without changing prices.py. Discounts for repeated
text (caching) and batches are not included.

All prices are nanodollars per token: (input, output). $2 per million tokens is
2,000 per token.
"""

from foresight.prices import PRICES
from foresight.trace import TieredPrice

LIST_PRICES_CHECKED_ON = "2026-12-24"

# All prices come from the model makers' own pages. Most models are old: some
# pages mark them "deprecated" or "shut down", so the prices are historical.
LIST_PRICES = PRICES | {
    # $2.00 / $8.00 per million. Page lists this snapshot as deprecated.
    # https://developers.openai.com/api/docs/models/gpt-4.1
    "gpt-4.1-2025-04-14": (2_000, 8_000),
    # $0.40 / $1.60 per million. Page marks the snapshot deprecated.
    # https://developers.openai.com/api/docs/models/gpt-4.1-mini
    "gpt-4.1-mini-2025-04-14": (400, 1_600),
    # $1.10 / $4.40 per million. Page marks the model shut down. It is no longer
    # in the table at https://developers.openai.com/api/docs/pricing
    # https://developers.openai.com/api/docs/models/o4-mini
    "o4-mini-2025-04-16": (1_100, 4_400),
    # $3 / $15 per million. No longer in Anthropic's pricing table
    # (https://platform.claude.com/docs/en/about-claude/pricing), so this is the
    # price in the launch announcement of 2025-02-24:
    # https://www.anthropic.com/news/claude-3-7-sonnet
    "claude-3-7-sonnet-20250219": (3_000, 15_000),
    # The models of the Exgentic records. Model makers' own list prices, even
    # where the records used another cloud provider.
    # $5 / $25 per million.
    # https://platform.claude.com/docs/en/about-claude/pricing
    "claude-opus-4-5": (5_000, 25_000),
    # $1.75 / $14 per million, no long-input price listed.
    # https://developers.openai.com/api/docs/models/gpt-5.2
    "gpt-5.2-2025-12-11": (1_750, 14_000),
    # $2 / $12 per million, and $4 / $18 for prompts over 200,000 tokens. The
    # model has since been shut down, so this is Google's page as saved on
    # 2026-01-15:
    # https://web.archive.org/web/20260115221434/https://ai.google.dev/gemini-api/docs/pricing
    "gemini-3-pro-preview": TieredPrice(200_000, (2_000, 12_000), (4_000, 18_000)),
    # $0.28 (not cached) / $0.42 per million. No longer listed, so this is
    # DeepSeek's page as saved on 2026-01-14:
    # https://web.archive.org/web/20260114133550/https://api-docs.deepseek.com/quick_start/pricing
    "DeepSeek-V3.2": (280, 420),
    # $0.60 (not cached) / $3.00 per million. Moonshot's page as saved on
    # 2026-05-15, nearly four months after the model's release:
    # https://web.archive.org/web/20260515072717/https://platform.kimi.ai/docs/pricing/chat-k25.md
    "Kimi-K2.5": (600, 3_000),
    # The models of the mini-SWE-agent records (docs/experiments/04-swe-bench/protocol.md), under the
    # names in those records. Current or last listed prices.
    # $5 / $25 per million.
    # https://platform.claude.com/docs/en/about-claude/pricing
    "claude-opus-4-5-20251101": (5_000, 25_000),
    "claude-opus-4-6": (5_000, 25_000),
    # $3 / $15 per million (same page), and $6 / $22.50 for requests above
    # 200,000 input tokens (read as a search result of
    # https://docs.claude.com/en/docs/about-claude/pricing).
    "claude-sonnet-4-5-20250929": TieredPrice(200_000, (3_000, 15_000), (6_000, 22_500)),
    # $1 / $5 per million.
    # https://platform.claude.com/docs/en/about-claude/pricing
    "claude-haiku-4-5-20251001": (1_000, 5_000),
    # $0.25 / $2 per million.
    # https://developers.openai.com/api/docs/models/gpt-5-mini
    "gpt-5-mini-2025-08-07": (250, 2_000),
    # $0.50 / $3 per million, from the launch announcement:
    # https://blog.google/products/gemini/gemini-3-flash/
    "gemini-3-flash-preview": (500, 3_000),
    # $1 / $3.20 per million.
    # https://docs.z.ai/guides/overview/pricing
    "z-ai/glm-5": (1_000, 3_200),
    # $0.30 / $1.20 per million. NOT an official source:
    # https://pricepertoken.com/pricing-page/model/minimax-minimax-m2.5
    # The announcement (https://www.minimax.io/news/minimax-m25) gives $0.30 and
    # $2.40 for the faster version and says that this one costs half.
    "minimax/minimax-m2.5": (300, 1_200),
    # The same prices as "DeepSeek-V3.2" and "Kimi-K2.5" above.
    "deepseek/deepseek-v3.2": (280, 420),
    "moonshotai/kimi-k2.5": (600, 3_000),
}
