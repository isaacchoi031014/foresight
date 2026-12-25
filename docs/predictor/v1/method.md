# Prediction method: version 1

Version 1 runs a fixed number of jobs and corrects the simple estimate with a single ratio. It is no longer used, but it is kept unchanged for comparison.

| | |
|---|---|
| **Status** | Replaced by [version 2](../v2/method.md) |
| **Fixed on** | 2026-12-23, after a statistical review and before the pilot. Git tag `predictor-v1` |
| **Code** | [predictor.py](../../../src/foresight/predictor.py) |
| **Used in** | [Experiment 1](../../experiments/01-internal-apps/results.md) (passed) and [experiment 2](../../experiments/02-exgentic-tau2/results.md) (not passed) |

## Method

1. **Estimate.** Calculate the simple estimate of every job: its expected cost if token usage does not change, at the new prices.
2. **Group.** For each application, sort the jobs by original cost. The cheapest 60% are small, the next 25% medium and the rest large.
3. **Sample.** Choose jobs at random. Each group receives places in proportion to its number of jobs, and at least one.
4. **Run** the chosen jobs on the changed version.
5. **Correct.** Divide the actual cost of the sample by its simple estimate, weighting each group by its share of the jobs not run. A correction of 1.16 means that jobs cost 16% more than estimated.
6. **Predict.** Multiply the simple estimates of the remaining jobs by the correction, and add the applications together.

If a change leaves every request of an application the same, its predicted change is $0 and no jobs are run. Jobs that failed or stopped early are included at their actual cost, and their number is reported.

## The 90% range

The range is calculated by *bootstrapping*: the differences between the sampled jobs and the corrected estimate are drawn again at random, many times, and applied to both the correction and the remaining jobs.

Small samples make the range too narrow. In simulations, it contained the actual cost in this share of cases:

| | 3 jobs for each application | 10 jobs for each application |
|---|---|---|
| One application | about 75% | 84% to 87% |
| Four applications together | about 85% | 89% |

## Limits

- The number of jobs is fixed, although uneven applications need more. This led to version 2.
- The range is too narrow for small samples.

The reasons for correcting an estimate with a sample are given in [decision 7](../../decisions/decisions.md#7-correct-a-simple-estimate-with-a-sample).
