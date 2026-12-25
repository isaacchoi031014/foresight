# Version 3: comparison with version 2

**Version 3 is not adopted.** On average it is as accurate as version 2, not better. It improves some comparisons and makes others clearly worse. The rule was fixed [in advance](method.md#comparison-on-recorded-data), and two of its three conditions were missed.

| | |
|---|---|
| **Date and cost** | 2026-12-26, $0 (saved data only) |
| **Data** | 39 comparisons from 10 applications, of experiments 2 to 5. All results of versions 1 and 2 on this data were already known |
| **Repetitions** | 1,000 for each comparison, with seed 0 |
| **Command** | `uv run python -m validation.compare_v3 --run` |

## Decision

| Condition | Result | |
|---|---|---|
| **1. Not worse on average,** with 30 jobs and with the largest number | 30 jobs: 9.14% against 9.12% for version 2. Largest: 6.29% against 6.33% | **Not met** |
| **2. Never much worse:** at most 1 point for the whole list, and 15% for the jobs not run | Exceeded in 7 of 39 comparisons | **Not met** |
| **3. Better for PR-Agent** (a check of the program) | 2.5% against 3.3% | Met |

Condition 1 was missed by 0.03 points, which has no practical meaning. Condition 2 was missed clearly, so the decision does not depend on condition 1.

## Average error

Whole list, all 39 comparisons.

| Method | 30 jobs | Largest number of jobs |
|---|---|---|
| **Version 2** | 9.1% | 6.3% |
| **Version 3** | 9.1% | 6.3% |
| First draft of version 3 | 9.4% | 6.4% |
| PPI++ (published method) | 9.1% | 6.4% |
| Simple estimate, same measured jobs | 34.5% | 27.6% |

All differences between the first four methods are smaller than 0.5 points, which the rule calls "no clear difference". The result is the same if each application counts equally.

## Where version 3 was better or worse

With 30 jobs, version 3 was better in 12 comparisons, worse in 23 and equal in 4 (within 0.05 points). The comparisons shown are the three largest gains, PR-Agent and all seven that broke condition 2.

| Comparison | Simple estimate | Version 2 | Version 3 | Difference |
|---|---|---|---|---|
| BrowseCompPlus, Kimi K2.5 | 6.5% | 21.8% | 13.8% | -8.0 points |
| SWE-bench Verified, GPT-5.2 | 1.7% | 11.9% | 6.5% | -5.4 points |
| Telecom, policy telecom-workflow | 6.2% | 7.4% | 6.3% | -1.1 points |
| PR-Agent, model-change | 2.0% | 3.8% | 2.8% | -1.0 points |
| PR-Agent, prompt-change | 1.5% | 2.8% | 2.1% | -0.7 points |
| Telecom, `op` | 33.9% | 7.5% | 8.6% | +1.1 points |
| SWE-bench Verified, GPT-5 mini | 140.1% | 11.7% | 12.8% | +1.1 points |
| BrowseCompPlus, `smolagents_code` | 77.4% | 17.5% | 19.1% | +1.6 points |
| BrowseCompPlus, `openai_solo` | 40.3% | 15.3% | 17.6% | +2.3 points |
| SWE-bench (Exgentic), Kimi K2.5 | 55.1% | 14.9% | 17.4% | +2.5 points |
| AppWorld, Kimi K2.5 | 35.5% | 12.9% | 15.5% | +2.6 points |
| SWE-bench Verified, Claude Opus 4.6 | 45.3% | 14.7% | 17.4% | +2.7 points |

- **The largest gains** occur where the simple estimate was already good, as intended.
- **The largest losses** occur where the simple estimate was wrong, but the sample was too uneven to show it clearly. Version 3 then stays too close to the wrong estimate. The [theory](method.md#what-theory-predicts) predicts this.
- With 75 or 100 jobs, the evidence is stronger and both versions are nearly equal, with two exceptions: version 3 is 2.2 points better for GPT-5.2 and 0.7 points worse for Claude Opus 4.6.

**The two versions cannot simply be combined.** The gains and losses depend on whether the simple estimate is right, and this is not known before the jobs are run.

## Rare, expensive jobs

Artificial lists of 1,000 jobs, of which 100 are run, with 200 lists for each of the 14 open comparisons. The table shows the average signed error. A negative value means that the prediction is too low.

| 1% of jobs become more expensive | Version 2 | Version 3 |
|---|---|---|
| 10 times, nothing else changed | +0.1% | -3.1% |
| 30 times, nothing else changed | +0.3% | **-8.3%** |
| 10 times, in the 14 open comparisons | +0.4% | -0.8% |
| 30 times, in the 14 open comparisons | +0.7% | **-5.0%** |

Version 2 is right on average, although single predictions can be far off. Version 3 is systematically too low, because it discounts the few expensive jobs that it finds. For a tool that should warn of cost increases, this is a serious disadvantage.

## What follows

- **Version 2 remains the predictor.** The formula of version 3 is not adjusted, because an adjustment to known results would prove nothing.
- **Four formulas give nearly the same average error.** None of the three alternatives to version 2 brought a clear improvement with the same jobs and the same information.
- The more promising way to better predictions is therefore **more information**: more jobs, a better simple estimate (such as the [rehearsal](../../experiments/05-pr-agent-paperqa-gptme/pr-agent-protocol.md#rehearsal)), or a history of earlier changes.

## Limits

- This was a check on known data, not an independent test.
- The 39 comparisons come from 10 applications, so they are not 39 independent results.
- For 20 of the 39 comparisons, both sizes are 30 jobs.
