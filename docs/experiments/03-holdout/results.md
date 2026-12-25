# Experiment 3, holdout: results

Version 2 passed, but two thirds of the cost was measured, not predicted. See the [protocol](protocol.md) for the method and criteria.

| | |
|---|---|
| **Outcome** | **Passed**, with one criterion met exactly at its limit |
| **Error** | 3.9% for the whole list and 13.1% for the jobs not run. The simple estimate's whole-list error was 15.4% |
| **Date and cost** | 2026-12-24, $0 |

## Results

| Criterion | Needed | Result | |
|---|---|---|---|
| **1. Reliable reports** | 85% | 98.1% (4,486 of 4,574) | Met |
| **2. Honest range** | 7 of 8 | **7 of 8** | Met, with no margin |
| **3. Usefulness** | 4 of 8 | 5 of 8 | Met |
| **4. Improvement** | Smaller error | 3.9% against 15.4% | Met |

Seeds 1 and 2 gave the same result for every criterion.

| Comparison | Jobs run | Whole-list error | Error, jobs not run | Success reported | In range |
|---|---|---|---|---|---|
| SWE-bench, Kimi K2.5 | 75 of 98 | 5.5% | 25.1% | 0.2% | 88.9% |
| SWE-bench, `openai_solo` | 75 of 100 | 4.7% | 19.2% | 2.2% | 91.0% |
| SWE-bench, `smolagents_code` | 53 of 100 | 3.8% | 8.1% | 100% | 91.6% |
| Telecom, Claude 3.7 Sonnet | 75 of 114 | 2.8% | 8.2% | 85.0% | **82.0%** (not met) |
| Telecom, GPT-4.1 mini | 75 of 114 | 6.1% | 18.7% | 0.7% | 88.1% |
| Telecom, o4-mini | 75 of 114 | 2.5% | 7.4% | 99.8% | 89.9% |
| Telecom, new policy | 75 of 114 | 3.1% | 9.2% | 86.3% | 87.6% |
| Telecom, `op` agent | 75 of 114 | 3.0% | 8.9% | 83.2% | 87.9% |

The range is inconclusive, because it is within 5 points of the threshold, for Kimi K2.5 and all telecom comparisons.

## What the result does not show

- **High accuracy of the prediction itself.** 67% of the cost was measured, not predicted.
- **A better formula.** The average cost of the jobs run, multiplied by the number of jobs not run, had an error of 3.8%. Version 1 had 4.8% with the same jobs.
- **A useful stopping rule.** Within the same comparison, success reports were not more often right than other predictions (-1.2 points, where +5 was needed). Always running 75 jobs and always reporting success would have been right in 94.3% of cases.
- **Reliable success reports** for Kimi K2.5 (1 of 2 right), `openai_solo` (17 of 22) and GPT-4.1 mini (5 of 7).
- **Large savings.** For telecom, version 2 always ran 75 of 114 jobs.

**Effect of the number of jobs.** The whole-list error of version 2 was 9.5% with 30 jobs, 6.3% with 50 and 3.7% with 75.

## Limits

- Only lists of about 100 jobs were tested.
- The comparisons share two originals. The evidence is closer to two applications than to 8 independent tests.
- In SWE-bench, 62 of 100 `openai_solo` sessions ended early and 366 of its requests failed. In telecom, 32 of 456 runs of GPT-4.1 mini reached the limit of steps. All runs were kept at their recorded cost.
- This data has now been seen and cannot serve as a holdout for a later version.
