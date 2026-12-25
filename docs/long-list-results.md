# Results of the long-list test

**Date:** 2026-12-25. **API cost:** $0. **Code:** Git tag `long-list-test`, with the predictor of tag `predictor-v2`. **Plan and criteria:** [long-list.md](long-list.md), fixed before grading. The data was graded once.

## Result: a narrow pass

Version 2 ran 100 of about 500 jobs and predicted the cost of the whole list.

| Criterion | Needed | Result | |
|---|---|---|---|
| **1. Accuracy** | 8 of 11 comparisons within 10% in 80% of repetitions | **8 of 11** | Met, with no margin |
| **2. Honest range** | 9 of 11 comparisons hold the actual cost in 85% of repetitions | 11 of 11 | Met |
| **3. Improvement** | Smaller error than the simple estimate | 5.8% against 44.8% | Met |

Seeds 1 and 2 give the same result for every criterion.

**Why the pass is narrow.** Only 5 comparisons met the accuracy condition by more than 5 points, and 4 met the range condition by more than 5 points. For the range, this means above 90%, which is what a correct 90% range achieves on average. It is therefore expected and does not show a fault in the range. For accuracy, it is a real weakness: one comparison fewer would have been a failure.

## What the result shows

- **Running one fifth of a list of 500 jobs was usually enough** to predict the cost of the whole list within 10%. The average error was 5.8%. About 20% of the cost was measured, much less than the 67% of the [holdout test](holdout-results.md).
- **For the jobs that were not run, the average error was 7.3%.** In the holdout test it was 13.1%.
- **The 90% range was honest.** It held the actual cost in 86.8% to 91.2% of repetitions.

## What the result does not show

- **The formula is not better than a plain average.** The average cost of the jobs run, multiplied by the number of jobs not run, had an error of 6.0%. Version 1 had 6.1%. Both differences are below 0.5 points, so there is no clear difference. This also happened in the holdout test. The accuracy comes from running a balanced sample of jobs, not from the formula.
- **100 jobs are not always enough.** Three comparisons did not meet the accuracy condition: MiniMax M2.5 (66.4%), Claude Opus 4.6 (74.4%) and Kimi K2.5 (74.9%).
- **The simple estimate can be better.** For GPT-5.2 its error was 1.7%, against 6.1% for version 2, because GPT-5.2 happened to use about as many tokens as the original. This cannot be known without running jobs.
- **Criterion 3 is easy.** Using the old number of tokens fails when a new model works differently. For GPT-5 mini, that error was 118.9%.
- **The stopping rule is not supported.** With the normal limit, version 2 reported success in every repetition, so there was nothing to compare with.

## Results by comparison

Each version replaces Claude Opus 4.5. "Within 10%" is the share of 1,000 repetitions, and at least 80% is needed.

| Changed version | Within 10% | Whole-list error | Error for jobs not run | In 90% range | Simple estimate's error |
|---|---|---|---|---|---|
| Claude Sonnet 4.5 | 94.6% | 4.2% | 5.3% | 89.7% | 29.3% |
| Gemini 3 Flash | 93.2% | 4.3% | 5.4% | 88.5% | 48.3% |
| DeepSeek V3.2 | 92.6% | 4.7% | 5.9% | 90.3% | 57.4% |
| Claude Haiku 4.5 | 87.6% | 5.0% | 6.3% | 87.7% | 49.6% |
| Gemini 3 Pro | 87.1% | 5.3% | 6.6% | 90.6% | 45.8% |
| GPT-5 mini | 83.3% | 5.9% | 7.4% | 89.4% | 118.9% |
| GPT-5.2 | 83.1% | 6.1% | 7.6% | 91.2% | 1.7% |
| GLM-5 | 81.8% | 6.1% | 7.7% | 89.6% | 47.4% |
| Kimi K2.5 | **74.9%** (not met) | 6.9% | 8.6% | 87.9% | 19.8% |
| Claude Opus 4.6 | **74.4%** (not met) | 7.2% | 9.1% | 91.2% | 38.6% |
| MiniMax M2.5 | **66.4%** (not met) | 8.2% | 10.3% | 86.8% | 36.3% |

- **Accuracy is inconclusive** (within 5 points of 80%) for GPT-5 mini, GPT-5.2 and GLM-5, which all met the condition.
- **The range is inconclusive** (within 5 points of 85%) for Claude Haiku 4.5, Claude Sonnet 4.5, Gemini 3 Flash, GLM-5, GPT-5 mini, Kimi K2.5 and MiniMax M2.5.

## Error with more or fewer jobs

Averages over the 11 comparisons. These figures are for information and do not change the result.

| Jobs run | Whole-list error | Error for jobs not run | Comparisons within 10% in 80% of repetitions |
|---|---|---|---|
| 50 | 8.7% | 9.7% | 0 of 11 |
| 75 | 6.8% | 8.1% | 5 of 11 |
| **100 (the test)** | **5.8%** | **7.3%** | **8 of 11** |
| 150 | 4.4% | 6.3% | 11 of 11 |
| Version 2 decides (117 to 271, on average 175) | 4.0% | 6.2% | 11 of 11 |

When version 2 decided for itself, it ran about 35% of the jobs and was within 10% in 92.9% to 97.1% of repetitions. It ran more jobs for the comparisons that were harder to predict: 271 for MiniMax M2.5 and 117 for Claude Sonnet 4.5. This suggests that the normal limit is a better choice than a fixed 100 jobs, but it was not a criterion of this test.

## Limits

- **Only changes of model were tested,** and only one coding agent. Nothing was learned about changes to prompts or code.
- **Very expensive jobs were cut off** at $3, as counted by the agent, or at 250 requests. The test is probably easier than real applications and says nothing about rare, extremely expensive jobs.
- The 11 comparisons share one original, the same jobs and mostly the same samples. The evidence is closer to one application than to 11 independent tests.
- Rejected answers have no recorded token counts and were left out, so the recorded costs are too low. The share is below 1.3% of requests for ten of the changed versions and 3.5% for Kimi K2.5.
- The price of MiniMax M2.5 is from an unofficial source. List prices ignore the lower price of repeated text (caching).
- Each job was run once, and the result concerns lists of about 500 jobs, not 1,000 or more.

## Records

The raw records (5 GB) were deleted after the test, as the owner requested. Before that, all 6,000 files were compared with the SHA-256 values in the saved token tables, and all matched. The tables are kept in `data/external/mini-swe-tokens`, and the full report is in `data/results/`. Neither is in Git. This data has now been seen and cannot be used as an unseen test again.
