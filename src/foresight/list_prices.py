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
}
