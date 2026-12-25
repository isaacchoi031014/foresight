# Experiment 2, Exgentic and tau2-bench: protocol

A test on public records that other people made for another purpose.

| | |
|---|---|
| **Question** | Can the unchanged predictor, with a sample of 30 jobs, predict the cost of agents that it was not designed for? |
| **Predictor** | [Version 1](../../predictor/v1/method.md), unchanged, Git tag `predictor-v1` |
| **Criteria** | Approved on 2026-12-24, before any prediction was graded |
| **Outcome** | Not passed. See the [results](results.md) |

## Data

Records that other people made for another purpose:

| | [Exgentic Agent LLM Traces v2](https://huggingface.co/datasets/Exgentic/agent-llm-traces-v2) | [tau2-bench](https://github.com/sierra-research/tau2-bench) |
|---|---|---|
| **Version** | Revision `a6662312` | Commit `9daa383b` |
| **License** | CDLA-Permissive-2.0 | MIT |
| **Applications used** | AppWorld (assistant), BrowseCompPlus (research) | Airline and retail customer service |
| **Runs of each job** | One | Four |

SWE-bench and telecom were locked and kept for [experiment 3](../03-holdout/results.md).

**Comparisons.** Each application has one original. Every recorded version that differs from it in one way, has measured token usage and shares at least 80 jobs with it (all 50 for airline) is compared.

| Application | Jobs | Original | Changed model | Changed agent |
|---|---|---|---|---|
| **AppWorld** | 100 | `tool_calling`, Claude Opus 4.5 | DeepSeek V3.2, Kimi K2.5, Gemini 3 Pro | `openai_solo` |
| **BrowseCompPlus** | 100 | `tool_calling`, DeepSeek V3.2 | Kimi K2.5 | `openai_solo`, `smolagents_code`, `claude_code` |
| **Airline** | 50 | GPT-4.1 | Claude 3.7 Sonnet, GPT-4.1 mini, o4-mini | |
| **Retail** | 114 | GPT-4.1 | Claude 3.7 Sonnet, GPT-4.1 mini, o4-mini | |

**Correction before grading.** The first list for BrowseCompPlus used Claude Opus 4.5 as the original. A check of the token fields, made without calculating costs, showed that those records contain estimated tokens. They were replaced by versions with measured usage. The criteria did not change.

## Method

- **Cost:** recorded tokens at list prices, without caching discounts. The cost of customers played by AI is left out.
- **Simple estimate:** the original's tokens at the new model's prices.
- **Repetitions:** 1,000, with seed 0. For tau2-bench, one of the four runs of each version is drawn for every job.
- **Incomplete records:** runs that ended early keep their recorded cost. Failed requests have no token count and are counted as free.

<details>
<summary>List prices, in US dollars per million tokens (checked on 2026-12-24)</summary>

| Model | Input | Output | Source |
|---|---|---|---|
| GPT-4.1 | $2.00 | $8.00 | [OpenAI](https://developers.openai.com/api/docs/models/gpt-4.1) |
| GPT-4.1 mini | $0.40 | $1.60 | [OpenAI](https://developers.openai.com/api/docs/models/gpt-4.1-mini) |
| o4-mini | $1.10 | $4.40 | [OpenAI](https://developers.openai.com/api/docs/models/o4-mini) |
| Claude 3.7 Sonnet | $3.00 | $15.00 | [Anthropic](https://www.anthropic.com/news/claude-3-7-sonnet) |
| Claude Opus 4.5 | $5.00 | $25.00 | [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing) |
| Gemini 3 Pro (preview), up to 200,000 input tokens | $2.00 | $12.00 | [Google, saved 2026-01-15](https://web.archive.org/web/20260115221434/https://ai.google.dev/gemini-api/docs/pricing) |
| Gemini 3 Pro (preview), larger requests | $4.00 | $18.00 | Same page |
| DeepSeek V3.2 | $0.28 | $0.42 | [DeepSeek, saved 2026-01-14](https://web.archive.org/web/20260114133550/https://api-docs.deepseek.com/quick_start/pricing) |
| Kimi K2.5 | $0.60 | $3.00 | [Moonshot, saved 2026-05-15](https://web.archive.org/web/20260515072717/https://platform.kimi.ai/docs/pricing/chat-k25.md) |

</details>

## Pass criteria

Approved on 2026-12-24, before any prediction was graded. Decided with 30 sampled jobs and seed 0. Both had to be met.

1. **Accuracy and honest range:** at least 12 of the 14 comparisons each meet both conditions:
   - the prediction for the jobs not run is within 10% of their actual cost in at least 80% of repetitions;
   - the 90% range contains the actual cost in at least 85% of repetitions.
2. **Improvement:** averaged over the 14 comparisons with equal weight, Foresight's average error is smaller than that of the simple estimate and that of plain random sampling.

If any comparison could not be graded, there was no overall result, and no cost or error was shown.

## Reporting rules

Fixed together with the criteria. They limit what the report may say, but do not change the result.

- **Agent changes:** no claim that Foresight works for them unless all 4 meet the first criterion.
- **Clear difference:** if the average errors of Foresight and plain random sampling differ by less than 0.5 percentage points, there is "no clear difference".
- **Inconclusive:** a share within about 5 points of its threshold.
- **Explaining a failure:** for tau2-bench, an error that even perfect knowledge of each job's average cost would not avoid is described as not achievable. It still counts as not met.
- **Also reported:** samples of 3, 5, 10 and 20 jobs, seeds 1 and 2, a check that leaves out one job at a time, and stress tests with artificially changed costs.

## Limits

- All applications are agents performing benchmark tasks. No public data was found for retrieval systems, document pipelines or small prompt changes.
- The comparisons share jobs and originals, so the 14 results are not independent.
- Some versions often ended early. The highest figure was 38 of 100 sessions, for `openai_solo` in BrowseCompPlus. These comparisons partly measure how often an agent breaks.
- GPT-4.1 mini was recorded with another version of the test program, and o4-mini used high reasoning effort.
