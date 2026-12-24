# Results of the holdout test

**Date:** 2026-12-24. **API cost:** $0. **Code:** Git tag `predictor-v2`. **Plan and criteria:** [holdout.md](holdout.md), fixed before grading. The data was graded once.

## Result: passed, with one criterion met exactly at its limit

| Criterion | Needed | Result | |
|---|---|---|---|
| **1. Reliable reports** | 85% of success reports within 10% | 98.1% (4,486 of 4,574) | Met |
| **2. Honest range** | 7 of 8 comparisons | **7 of 8** | Met, with no margin |
| **3. Usefulness** | 4 of 8 comparisons | 5 of 8 | Met |
| **4. Improvement** | Smaller error than the simple estimate | 3.9% against 15.4% | Met |

Seeds 1 and 2 give the same result for every criterion.

## What the result does not show

- **The prediction itself is less accurate than 3.9%.** That figure is the error for the whole list, of which 67% of the cost was measured, not predicted. For the jobs that were not run, the average error was **13.1%**.
- **The formula is not better than a plain average.** The average cost of the jobs run, multiplied by the number of jobs not run, had an error of 3.8%. Version 1 had 4.8% with the same jobs.
- **The stopping rule is not supported.** Over all comparisons, success reports were within 10% more often than other predictions (98.1% against 88.3%). Within the same comparison they were not (-1.2 points on average, where +5 was needed). A success report mainly shows that an application is easy to predict.
- **Always running 75 jobs and always reporting success** would have been right in 94.3% of cases, and would also have met criteria 1 and 3.
- **The savings were small.** Version 2 ran 53 to 75 of about 100 jobs. For telecom it always ran 75 of 114.

## Results by comparison

| Comparison | Jobs run | Whole-list error | Error for jobs not run | Success reported | In 90% range |
|---|---|---|---|---|---|
| SWE-bench, Kimi K2.5 | 75 of 98 | 5.5% | 25.1% | 0.2% | 88.9% |
| SWE-bench, `openai_solo` | 75 of 100 | 4.7% | 19.2% | 2.2% | 91.0% |
| SWE-bench, `smolagents_code` | 53 of 100 | 3.8% | 8.1% | 100% | 91.6% |
| Telecom, Claude 3.7 Sonnet | 75 of 114 | 2.8% | 8.2% | 85.0% | **82.0%** (not met) |
| Telecom, GPT-4.1 mini | 75 of 114 | 6.1% | 18.7% | 0.7% | 88.1% |
| Telecom, o4-mini | 75 of 114 | 2.5% | 7.4% | 99.8% | 89.9% |
| Telecom, new policy | 75 of 114 | 3.1% | 9.2% | 86.3% | 87.6% |
| Telecom, `op` agent | 75 of 114 | 3.0% | 8.9% | 83.2% | 87.9% |

- **Success reports must not be called reliable** for Kimi K2.5 (1 of 2 right), `openai_solo` (17 of 22) and GPT-4.1 mini (5 of 7). There were very few of them.
- **The range is inconclusive** for Kimi K2.5 and all telecom comparisons, because their shares are within 5 points of the 85% limit. For Claude 3.7 Sonnet, the actual cost was above the range in 11.4% of cases, where about 5% is expected.
- **Usefulness:** 1 of 3 comparisons for SWE-bench and 4 of 5 for telecom.

## Error with fewer jobs

Average whole-list error over the 8 comparisons:

| Jobs run | Version 2 | Version 1 |
|---|---|---|
| 30 | 9.5% | 11.5% |
| 50 | 6.3% | Not calculated |
| 75 | 3.7% | Not calculated |

This confirms on new data that running more jobs reduces the error.

## Incomplete records

- In SWE-bench, 62 of 100 `openai_solo` sessions ended early and 366 requests failed. Kimi K2.5 had 12 unfinished sessions, 27 failed requests and 2 jobs without a match. The original had 6 early endings and 1 failed request.
- In telecom, 32 of 456 runs of GPT-4.1 mini reached the limit of steps, as did 3 of the original and 1 of Claude 3.7 Sonnet.
- Failed requests are counted as free. All runs were kept at their recorded cost.

## Limits

- Only lists of about 100 jobs were tested. The result says nothing direct about lists of 1,000 jobs, where the savings would matter most.
- The evidence is closer to two applications than to 8 independent tests.
- Recorded data was used. Running a real changed application was not tested.
- If version 2 is changed because of this result, this data is no longer a holdout for it.

The full output is in `data/results/holdout-seed0-20261224-174008-309470.txt`, which is not stored in Git.
