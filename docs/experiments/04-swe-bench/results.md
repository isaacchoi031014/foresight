# Experiment 4, SWE-bench Verified: results

Running one fifth of the list was usually enough to predict the total cost within 10%. See the [protocol](protocol.md) for the method and criteria.

| | |
|---|---|
| **Outcome** | **Passed narrowly:** 8 of 11 comparisons met the accuracy criterion, exactly the number needed |
| **Error** | 5.8% for the whole list and 7.3% for the jobs not run. The simple estimate's whole-list error was 44.8% |
| **Date and cost** | 2026-12-25, $0 |

## Results

| Criterion | Needed | Result | |
|---|---|---|---|
| **1. Accuracy** | 8 of 11 | **8 of 11** | Met, with no margin |
| **2. Honest range** | 9 of 11 | 11 of 11 | Met |
| **3. Improvement** | Smaller error | 5.8% against 44.8% | Met |

Seeds 1 and 2 gave the same result for every criterion.

| Changed version | Within 10% | Whole-list error | Error, jobs not run | In range | Simple estimate's error |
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

**Why the pass is narrow.** Results within 5 points of a threshold are inconclusive.
- *Accuracy:* 5 comparisons met the condition by more than 5 points, and 8 were needed. GPT-5 mini, GPT-5.2 and GLM-5 are inconclusive.
- *Range:* 4 comparisons met it by more than 5 points, and 9 were needed. The other 7 are inconclusive. This is expected even from a correct 90% range, because 90% is only 5 points above the threshold.

| Jobs run | Whole-list error | Error, jobs not run | Comparisons meeting the accuracy criterion |
|---|---|---|---|
| 50 | 8.7% | 9.7% | 0 of 11 |
| 75 | 6.8% | 8.1% | 5 of 11 |
| **100 (the test)** | **5.8%** | **7.3%** | **8 of 11** |
| 150 | 4.4% | 6.3% | 11 of 11 |
| Version 2 decides (on average 175) | 4.0% | 6.2% | 11 of 11 |

When version 2 decided for itself, it ran 117 to 271 jobs, and more for the changes that were harder to predict. The smaller error may come only from the larger number of jobs, and this was not a criterion.

## What the result does not show

- **A better formula.** A plain average of the same jobs had an error of 6.0%, and version 1 had 6.1%. Neither difference is clear. The accuracy comes from the balanced sample.
- **That the simple estimate is always worse.** For GPT-5.2 its error was 1.7%, because the model happened to use about as many tokens as the original. This cannot be known without running jobs.
- **A useful stopping rule.** With the normal limit, version 2 reported success in every repetition, so there was nothing to compare with.

## Limits

- Only changes of model were tested, with one coding agent. All comparisons share one original and the same jobs.
- Jobs were stopped at a cost of $3, as counted by the agent, or at 250 requests. The test is therefore probably easier than real applications, and says nothing about extremely expensive jobs.
- The raw records (5 GB) were deleted after the test. Tables of token counts, checked against the files, are kept in `data/external/mini-swe-tokens`. The repository states no license, so they are not published.
- This data has now been seen and cannot serve as an unseen test again.
