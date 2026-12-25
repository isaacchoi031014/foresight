# Experiment 3, holdout: protocol

A test of version 2 on data that was locked while it was developed.

| | |
|---|---|
| **Question** | Does version 2 work on data that was not used to develop it? |
| **Predictor** | [Version 2](../../predictor/v2/method.md), Git tag `predictor-v2` |
| **Criteria** | Approved before any cost or error of this data was calculated |
| **Outcome** | Passed. See the [results](results.md) |

## Data

The two applications that were locked during [experiment 2](../02-exgentic-tau2/results.md) and the development of version 2. Before the criteria were fixed, only settings, job counts and the quality of the token records were checked. The published average token counts for SWE-bench had been seen earlier.

| Application | Original | Changed versions | Jobs |
|---|---|---|---|
| **SWE-bench** (coding) | `tool_calling`, DeepSeek V3.2 | Kimi K2.5; agents `openai_solo` and `smolagents_code` | 98 to 100 |
| **Telecom** (customer service) | GPT-4.1 | Claude 3.7 Sonnet; GPT-4.1 mini; o4-mini; policy `telecom-workflow`; agent `op`, which is given a plan | 114 |

Versions with estimated token counts, or with more than one difference from the original, were left out.

## Method

- Costs, prices and simple estimates are those of experiment 2.
- Version 2 decides how many jobs to run, with a limit of **75 jobs**, so that some jobs are left to predict.
- There are 1,000 repetitions. Seed 0 decides, and seeds 1 and 2 are reported. Every method uses the same sampled jobs.
- The **whole-list error** is the difference between the predicted and actual cost of all jobs, divided by the actual cost. The prediction is the measured cost of the jobs run plus the predicted cost of the others.
- The range concerns the jobs not run. A missing range counts as not containing the actual cost.

## Pass criteria

Approved before any cost or error of this data was calculated. All four had to be met.

| | Criterion |
|---|---|
| **1. Reliable reports** | Of all repetitions, over the 8 comparisons, in which version 2 reports success, at least 85% have a whole-list error of at most 10% |
| **2. Honest range** | In at least 7 of 8 comparisons, the 90% range contains the actual cost in at least 85% of repetitions |
| **3. Usefulness** | In at least 4 of 8 comparisons, version 2 reports success in more than half of the repetitions |
| **4. Improvement** | Averaged over the 8 comparisons with equal weight, the whole-list error of version 2 is smaller than that of the simple estimate, which uses the same measured costs for the jobs run |

If any comparison could not be graded, or its number of shared jobs differed from the expected one, there was no overall result, and no cost or error was shown.

## Limits on claims

Fixed together with the criteria. They limit what the report may say, but do not change the result.

- **The stopping rule** is supported only if predictions with a success report were at least 5 percentage points more often within 10% than the others. This must hold over all comparisons together and, on weighted average, within the comparisons that had both outcomes.
- **Success reports** of a comparison must not be called reliable if fewer than 85% of them were right.
- **Usefulness** must not be claimed for an application in which no comparison meets the condition of criterion 3.
- **Clear difference:** version 2 is compared with version 1 and with a plain average. Average errors that differ by less than 0.5 percentage points show "no clear difference".
- **Inconclusive:** a share within 5 points of its threshold.
- **Also reported:** the error for the jobs not run, and the same figures with a fixed 30, 50 and 75 jobs.
