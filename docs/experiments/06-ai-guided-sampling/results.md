# Experiment 6, AI-guided sampling: results

**Not passed.** The AI's judgments contained real information, but too little to improve predictions noticeably. The paid test with PR-Agent was not run, because the [rule fixed in advance](protocol.md#procedure) showed that a pass was out of reach.

| | |
|---|---|
| **Date** | 2026-12-26 |
| **Cost** | $0.0567 for one AI request. $0 of the $1.50 for application runs was used |
| **Repetitions** | 10,000, with seed 0. Seeds 1 and 2 agree |
| **Command** | `uv run python -m validation.guided_test --grade` |

## Criteria

| Criterion | Result | |
|---|---|---|
| **1. More accurate:** error at most 0.90 times that of version 2, over A and B | 0.95 in A. B would have needed 0.86, but correct labels reach only 0.97 there | **Not met** (out of reach) |
| **2. Not harmful** | A: error 0.2 points lower, range correct in 91.8% | Met in A |
| **3. Better than chance:** `p` at most 0.05 | A only: `p` = 0.001 | Met in A only |

## Error of the whole list, 30 of 114 jobs

| Method | A: workflow, o4-mini | C: workflow, GPT-4.1 (reported only) |
|---|---|---|
| **Version 2** | 3.6% | 7.5% |
| **AI-guided** | 3.4% | 7.6% |
| Labels for the largest jobs | 3.6% | 8.1% |
| 90% range correct: version 2, AI-guided | 92.1%, 91.8% | 87.0%, 85.7% |
| `p` for the AI's labels | 0.001 | 0.162 |

- **In A, the gain is real but small.** None of the 1,000 random labelings was as good as the AI's. The error fell by 0.2 points, less than the 0.5 points that this project calls a clear difference.
- **In C, there was no gain.** The same labels did not help with another model.
- **Job size does not explain the result in A.** Labels for the largest jobs were no better than chance (`p` = 0.256).

## What the AI did

*This was examined after grading and does not affect the outcome.*

The AI divided the jobs by the customer's complaint. It marked all 49 jobs about picture messages, 24 of 36 about slow mobile data and none of 29 about missing service as likely affected.

| Actual change in cost | A | C |
|---|---|---|
| All jobs | −34.3% | −8.0% |
| Marked as likely affected | −35.2% | −6.0% |
| Others | −31.7% | −12.9% |

The categories were sensible, but the workflow changed the cost of all of them by similar amounts. Balancing the sample across them therefore had little effect.

## Why the gain is limited

- **Even correct judgments help little.** In the [simulation](../../predictor/v5/method.md#result-of-the-simulation), an AI that was always right lowered the average error from 9.8% to 9.4% when affected jobs became twice as expensive, and not measurably for increases up to 50%.
- **A random sample already contains most kinds of jobs** in roughly the right proportion.
- **Measuring more of the likely affected jobs did not help on average.** It was better with a correct AI and large effects, and worse with a wrong AI.

## An additional result for version 2

A had never been graded before. With 30 of 114 jobs, version 2 predicted a cost reduction of 34% with an average error of 3.6%, was within 10% in 97% of the repetitions, and its range was correct in 92%. The simple estimate, which assumes unchanged token usage, would have been wrong by the whole reduction.

## Limits

- One change and one application decide. The experiment does not show that AI guidance never helps.
- The AI saw only the customer's first message, and many of these are nearly identical.
- The decision not to run B is based on averages. A single list could have done better by chance.
- tau2-bench is public, so the AI may have known its tasks.
