# Experiment 4, SWE-bench Verified: protocol

A test on long lists of about 500 jobs, of which only one fifth is run.

| | |
|---|---|
| **Question** | Is version 2 accurate when only 100 of 500 jobs (20%) are run? |
| **Predictor** | [Version 2](../../predictor/v2/method.md), unchanged. Test code: Git tag `long-list-test` |
| **Criteria** | Approved on 2026-12-24, before any costs of the versions were compared |
| **Outcome** | Passed narrowly. See the [results](results.md) |

## Data

Public records of mini-SWE-agent, a coding agent, on the 500 tasks of SWE-bench Verified, from the [SWE-bench experiments repository](https://github.com/SWE-bench/experiments). Each task was run once with each model.

- **Original:** Claude Opus 4.5, chosen without looking at costs.
- **Changes:** 11 other models. Every version recorded with mini-SWE-agent 2 that covers all 500 tasks and has token counts was included.
- **Seen before the criteria were fixed:** settings, job identifiers and the presence of token counts. Average token counts for SWE-bench with other agents, and the published average cost of GPT-5 mini, had also been seen. They were not used to choose the criteria.

**Checks before grading,** made from counts only:

| Version | Shared jobs | Rejected answers left out | Jobs stopped by a limit |
|---|---|---|---|
| Claude Opus 4.5 (original) | | 2 (0.01%) | 7 |
| Claude Haiku 4.5 | 500 | 18 (0.05%) | 0 |
| Claude Sonnet 4.5 | 500 | 7 (0.03%) | 1 |
| Claude Opus 4.6 | 500 | 0 | 8 |
| DeepSeek V3.2 | 500 | 570 (1.29%) | 1 |
| Gemini 3 Flash | 498 | 5 (0.02%) | 0 |
| Gemini 3 Pro | 491 | 2 (0.01%) | 11 |
| GLM-5 | 500 | 75 (0.20%) | 10 |
| GPT-5.2 | 500 | 3 (0.02%) | 0 |
| GPT-5 mini | 500 | 117 (1.15%) | 0 |
| Kimi K2.5 | 500 | 902 (3.52%) | 1 |
| MiniMax M2.5 | 500 | 6 (0.02%) | 3 |

- *Rejected answers* contained no valid command. Their token counts were not stored, so recorded costs are slightly too low.
- In 1,236 requests of four models, more reasoning than output tokens were recorded. The providers had charged for the output tokens, so these are used.
- In 15 jobs of the two Gemini models, one request ended with an error and has no tokens. The program lists these accepted differences as `ACCEPTED`.

## Method

- The definitions of [experiment 3](../03-holdout/protocol.md#method) apply, with a limit of 100 jobs. Success needs at least 100 jobs, so version 2 always runs exactly 100.
- A job without any recorded request in either version is left out of that comparison. A comparison needs at least 475 shared jobs.
- The simple estimate is the original's tokens at the new model's price.
- Prices are list prices without caching discounts.

<details>
<summary>List prices, in US dollars per million tokens (checked on 2026-12-24)</summary>

Prices of Claude Opus 4.5, DeepSeek V3.2, Gemini 3 Pro and Kimi K2.5 are listed in [experiment 2](../02-exgentic-tau2/protocol.md#method).

| Model | Input | Output | Source |
|---|---|---|---|
| Claude Opus 4.6 | $5.00 | $25.00 | [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing) |
| Claude Sonnet 4.5 | $3.00 | $15.00 | Same page |
| Claude Sonnet 4.5, above 200,000 input tokens | $6.00 | $22.50 | [Anthropic](https://docs.claude.com/en/docs/about-claude/pricing), read as a search result |
| Claude Haiku 4.5 | $1.00 | $5.00 | [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing) |
| GPT-5.2 | $1.75 | $14.00 | OpenAI |
| GPT-5 mini | $0.25 | $2.00 | [OpenAI](https://developers.openai.com/api/docs/models/gpt-5-mini) |
| Gemini 3 Flash | $0.50 | $3.00 | [Google](https://blog.google/products/gemini/gemini-3-flash/) |
| GLM-5 | $1.00 | $3.20 | [Z.ai](https://docs.z.ai/guides/overview/pricing) |
| MiniMax M2.5 | $0.30 | $1.20 | [Price Per Token](https://pricepertoken.com/pricing-page/model/minimax-minimax-m2.5), not an official source |

</details>

## Pass criteria

Approved on 2026-12-24, before any costs of the versions were compared. All three had to be met.

| | Criterion |
|---|---|
| **1. Accuracy** | In at least 8 of 11 comparisons, the whole-list error is at most 10% in at least 80% of repetitions |
| **2. Honest range** | In at least 9 of 11 comparisons, the 90% range contains the actual cost in at least 85% of repetitions |
| **3. Improvement** | Averaged over the 11 comparisons with equal weight, the whole-list error of version 2 is smaller than that of the simple estimate, which uses the same measured costs for the jobs run |

If any comparison could not be graded, there was no overall result, and no cost or error was shown.

## Limits on claims

Fixed together with the criteria. They limit what the report may say, but do not change the result.

- **The formula:** a pass does not show that it is better than a plain average. Average errors that differ by less than 0.5 percentage points show "no clear difference".
- **The stopping rule** is supported only under the rule of [experiment 3](../03-holdout/protocol.md#limits-on-claims), applied to the results with the normal job limit.
- **Narrow pass:** a share within 5 points of its threshold is inconclusive. A pass that depends on such comparisons is called narrow.
- **Also reported:** the error for the jobs not run, the same figures with 50, 75 and 150 jobs, and seeds 1 and 2.
