# Long-list test: protocol

This document defines the fourth test of Foresight, on lists of about 500 jobs.

| | |
|---|---|
| **Status** | Graded once, 2026-12-25 |
| **Outcome** | Passed narrowly. See the [results](long-list-results.md) |
| **Predictor** | Version 2, Git tag `predictor-v2` |
| **Criteria** | Approved on 2026-12-24, before any costs of the versions were compared. They must not be changed |

## Purpose

The [holdout test](holdout-results.md) used lists of about 100 jobs, of which up to three quarters were run. This test asks whether version 2 is accurate when only **100 of 500 jobs (20%)** are run. Version 2 is unchanged (Git tag `predictor-v2`).

## Data

Public records of mini-SWE-agent on SWE-bench Verified, from the [SWE-bench experiments repository](https://github.com/SWE-bench/experiments). A coding agent solves the same 500 software tasks with different models. Each task was run once with each model.

- The original is **Claude Opus 4.5**. The first experiment and AppWorld also used a Claude model as the original.
- The 11 changed versions use Claude Haiku 4.5, Claude Sonnet 4.5, Claude Opus 4.6, DeepSeek V3.2, Gemini 3 Flash, Gemini 3 Pro, GLM-5, GPT-5.2, GPT-5 mini, Kimi K2.5 and MiniMax M2.5.
- **Selection rule:** every version in the repository recorded with mini-SWE-agent 2 (folder name `mini-v2.0.0`, recorded version 2.1.0) that covers all 500 tasks and has a record of each request with token counts. The version with Gemini 3.5 Flash is left out because it used another agent version (2.4.2). Claude Opus 4.5 was chosen as the original without looking at costs.
- In a sample of 12 jobs for each model, the agent version, instructions and limits were identical. The reasoning setting is "high" for most models, "medium" for GPT-5 mini and not set for Claude Opus 4.6.
- "GPT-5.2 Codex" is left out, because its records name GPT-5.2 as the model.

**What was seen before the criteria were fixed:** settings, job identifiers and the presence of token counts. Average token counts for SWE-bench with other agents had been seen earlier. The published description of GPT-5 mini, including its average cost for each job, was also displayed by mistake. It was not used to choose the criteria.

The repository states no license. The records are used only for this analysis, are not published, and are deleted afterward. Only a small table of token counts is kept locally.

## Method

1. A job's cost is the sum over its requests of input and output tokens at the list prices below. Input means all input tokens, including text read from or written to a cache, without a discount. Output means all billed output tokens, including reasoning. The meaning of each provider's token fields is checked before grading, without comparing costs. Cost figures stored in the records are not used. The simple estimate is the original's tokens at the new model's price.
2. Version 2 runs with a limit of 100 jobs. It therefore always runs exactly 100, because success needs at least 100.
3. There are 1,000 repetitions with different random samples. Seed 0 decides. Seeds 1 and 2 are reported. The seed is combined with the application name `swebench-verified`, which must not be changed.
4. The definitions and fixed details of [holdout.md](holdout.md#method) apply, except for the job limit. Exactly 10%, 80% and 85% count as met. "Smaller" means strictly smaller. Errors are absolute values, averaged over all repetitions. The range is the one for the jobs not run, and a missing range counts as not containing their actual cost.
5. **Missing jobs.** A job without any recorded request in either version is left out of that comparison and reported. A comparison needs at least 475 shared jobs.
6. **Incomplete records** are checked before any cost is calculated. Jobs that ended early are kept at their recorded cost.
7. **Answers in the wrong format.** When a model's answer contained no valid command, the agent asked again, and the token counts of the rejected answer were not stored. These requests were paid for, so recorded costs are slightly too low. It was decided on 2026-12-24, before any cost was seen, to leave these requests out and use only the recorded ones, for the jobs run and the actual cost alike. All 11 comparisons are kept. The number of rejected answers and their share of all requests are reported for each version.
8. **Settings** are checked for all jobs before grading. Differences are reported and do not remove a comparison.
9. **One grading.** The import program and the grader are tested on artificial or open data, reviewed, committed and tagged. The result is saved before it is shown. If a program error is found afterward, only that error is corrected and both results are published. If a comparison cannot be graded, a new list must be approved while costs are still unseen.

### List prices

US dollars per million tokens, checked on 2026-12-24. Prices already listed in [phase2.md](phase2.md#list-prices) are used for Claude Opus 4.5, DeepSeek V3.2, Gemini 3 Pro and Kimi K2.5. GPT-5.2 costs $1.75 and $14.00.

| Model | Input | Output | Source |
|---|---|---|---|
| Claude Opus 4.6 | $5.00 | $25.00 | [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing) |
| Claude Sonnet 4.5 | $3.00 | $15.00 | Same page |
| Claude Sonnet 4.5, requests above 200,000 input tokens | $6.00 | $22.50 | [Anthropic](https://docs.claude.com/en/docs/about-claude/pricing), read as a search result |
| Claude Haiku 4.5 | $1.00 | $5.00 | [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing) |
| GPT-5 mini | $0.25 | $2.00 | [OpenAI](https://developers.openai.com/api/docs/models/gpt-5-mini) |
| Gemini 3 Flash | $0.50 | $3.00 | [Google, launch announcement](https://blog.google/products/gemini/gemini-3-flash/) |
| GLM-5 | $1.00 | $3.20 | [Z.ai](https://docs.z.ai/guides/overview/pricing) |
| MiniMax M2.5 | $0.30 | $1.20 | [Price Per Token](https://pricepertoken.com/pricing-page/model/minimax-minimax-m2.5), not an official source. The [announcement](https://www.minimax.io/news/minimax-m25) gives $0.30 and $2.40 for the faster version and says that this one costs half, without stating both prices |

These are current or last listed prices. Prices at the time of the runs could not be confirmed. The same prices are used for the jobs run and the actual cost, so an error in a price level has little effect. An error in the ratio of input to output price could matter slightly.

## Checks of the records before grading

Done on 2026-12-25 from counts only. No token totals, costs or errors were seen.

| Version | Jobs without a recorded request | Rejected answers left out | Jobs stopped by a limit | Shared jobs |
|---|---|---|---|---|
| Claude Opus 4.5 (original) | 0 | 2 (0.01%) | 7 | |
| Claude Haiku 4.5 | 0 | 18 (0.05%) | 0 | 500 |
| Claude Sonnet 4.5 | 0 | 7 (0.03%) | 1 | 500 |
| Claude Opus 4.6 | 0 | 0 | 8 | 500 |
| DeepSeek V3.2 | 0 | 570 (1.29%) | 1 | 500 |
| Gemini 3 Flash | 2 | 5 (0.02%) | 0 | 498 |
| Gemini 3 Pro | 9 | 2 (0.01%) | 11 | 491 |
| GLM-5 | 0 | 75 (0.20%) | 10 | 500 |
| GPT-5.2 | 0 | 3 (0.02%) | 0 | 500 |
| GPT-5 mini | 0 | 117 (1.15%) | 0 | 500 |
| Kimi K2.5 | 0 | 902 (3.52%) | 1 | 500 |
| MiniMax M2.5 | 0 | 6 (0.02%) | 3 | 500 |

**Token fields.** Every record has token counts, the total always equals input plus output, and cached text never exceeds the input. All model names are the expected ones. Two differences were found and explained, and their exact counts are listed in the grader (`ACCEPTED`):
- **More reasoning tokens than output tokens** in some requests of GLM-5 (817), Kimi K2.5 (399), MiniMax M2.5 (14) and DeepSeek V3.2 (6). The excess is usually small, at most double. All of these requests were charged at the provider's usual price for the *output* tokens, and almost none would fit a charge for the reasoning tokens. The output count is therefore the billed one, and the reasoning count is only an estimate. The test uses the output count, so nothing changes. To check this, the unit price of each request was compared by a script that printed only how many requests matched.
- **One request without an answer** in 4 jobs of Gemini 3 Flash and 11 jobs of Gemini 3 Pro. All 15 jobs ended with a server error or a timeout, and the failed request was counted by the agent. No tokens were recorded for it.

**One very large record.** One GLM-5 file is 1.7 GB. Its longest texts are skipped while reading, to save memory. Reading 60 ordinary files in both ways gave the same result.

**Settings.** The prompts, limits and agent version are the same, except in 8 jobs of Gemini 3 Pro, which used another agent version and instructions. The model settings differ from the original's for the other companies' models and for Claude Opus 4.6, as expected.

## Pass criteria

Version 2 passes if all three statements are true.

| | Criterion |
|---|---|
| **1. Accuracy** | In at least 8 of 11 comparisons, the whole-list error is at most 10% in at least 80% of repetitions |
| **2. Honest range** | In at least 9 of 11 comparisons, the 90% range contains the actual cost in at least 85% of repetitions |
| **3. Improvement** | Averaged over the 11 comparisons with equal weight, the whole-list error of version 2 is smaller than that of the simple estimate, which uses the same measured costs for the jobs run |

If any comparison cannot be graded, there is no overall result and no cost or error is shown.

## Limits on claims

These rules do not change the result, but limit what the report may say.
- **A pass would not show that the formula is better.** In the holdout test, a plain average was as accurate as version 2. If their average errors differ by at least 0.5 points, the report says which was smaller.
- **The stopping rule** is not tested by the criteria. It may be called supported only if the rule in [holdout.md](holdout.md#limits-on-claims) is met by the results with the normal limit. Comparisons in which fewer than 85% of success reports were right are named.
- **Criterion 3 is easy.** The number of comparisons in which version 2 had the smaller error is also reported.
- Shares within 5 points of a threshold are inconclusive. If a pass depends on such comparisons, it is called a narrow pass.
- The error for the jobs not run is always shown next to the whole-list error.

## Also reported

These figures do not change the result.
- The error for the jobs not run
- The same figures with 50, 75 and 150 jobs, using the same sampling order and without stopping early
- Version 2 with its normal limit, which here means at most 400 jobs: jobs run, success reports, and how many were right
- Version 1 and the plain average with the same jobs. A difference in average error below 0.5 points is called "no clear difference"
- Early endings, failed requests and mismatched request counts for each version

## Expectations and limits

- **A failure is possible.** On simulated lists of 500 jobs drawn from data already used, 9 of 14 comparisons (64%) met the accuracy condition with 100 jobs. Here, 8 of 11 (73%) are needed.
- **Only changes of model are tested,** and only one coding agent. Nothing is learned about changes to prompts or code.
- **Each job was stopped at a cost of $3, as counted by the agent, or at 250 requests.** This cuts off very expensive jobs, so the test is probably easier than real applications. It cannot show how version 2 handles rare, extremely expensive jobs, its main known weakness. The number of jobs stopped by a limit is reported for each version.
- All comparisons share one original, the same 500 jobs and mostly the same random samples. The evidence is closer to one application than to 11 independent tests.
- Each job was run once, so chance and real differences between jobs cannot be separated.
- The result concerns lists of about 500 jobs, not 1,000 or more.
- SWE-bench tasks were also part of the holdout test, with other agents.
- Real applications often pay less for repeated text (caching). List prices ignore this.
