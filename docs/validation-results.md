# Results of the validation on independent data

This report gives the results of the test defined in [phase2.md](phase2.md). The method, the comparisons and the pass criteria were committed before grading (commit `5da2db9`) and have not been changed. The grading used recorded data, so it cost nothing.

## Result

**Foresight did not pass.** The official run was made on 2026-12-24 with 30 sampled jobs and seed 0.

| Criterion | Required | Result |
|---|---|---|
| 1. Accuracy and honest range | At least 12 of 14 comparisons | **Not met:** 3 of 14 |
| 2. Improvement on other methods | Smallest average error | **Met:** Foresight 15.4%, plain random sampling 18.1%, simple estimate 47.6% |

- **Other seeds:** seeds 1 and 2 give the same result, with 3 and 3 comparisons met.
- **Leave-one-out:** none of the 364 removals changes the overall result. Between 1 and 3 comparisons are met.
- **Limit on claims:** none of the 4 agent changes met the first criterion. Foresight must not be described as working for changes of agent.

**What the result supports:** with 30 sampled jobs, the method was accurate for the retail application, where a model change affected jobs fairly evenly. It was not accurate enough for the other three applications.

## Results by comparison

"Within 10%" is the share of repetitions in which the prediction was within 10% of the actual cost. "In range" is the share in which the 90% range contained it. "Range width" is the median width as a share of the actual cost. "Jobs needed" is an approximate number of sampled jobs for being within 10% in 80% of cases, for an application with 1,000 jobs.

| Application | Change | Foresight error | Simple estimate error | Random sampling error | Within 10% | In range | Range width | Both conditions | Jobs needed |
|---|---|---|---|---|---|---|---|---|---|
| AppWorld | model DeepSeek V3.2 | 17.4% | 27.1% | 15.9% | 36.2% | 100.0% | 184% | Not met | 300 |
| AppWorld | model Kimi K2.5 | 20.8% | 51.8% | 20.9% | 31.5% | 93.3% | 96% | Not met | 300 |
| AppWorld | model Gemini 3 Pro | 12.7% | 143.1% | 17.1% | 48.1% | 96.8% | 81% | Not met | 100 |
| AppWorld | agent openai_solo | 15.1% | 49.6% | 20.9% | 41.5% | 92.6% | 78% | Not met | 300 |
| BrowseCompPlus | model Kimi K2.5 | 30.2% | 9.1% | 35.4% | 19.1% | 99.9% | 631% | Not met | More than 300 |
| BrowseCompPlus | agent openai_solo | 21.9% | 57.8% | 29.6% | 28.1% | 100.0% | 301% | Not met | More than 300 |
| BrowseCompPlus | agent smolagents_code | 25.5% | 110.6% | 32.1% | 24.4% | 99.0% | 175% | Not met | More than 300 |
| BrowseCompPlus | agent claude_code | 12.2% | 37.1% | 12.0% | 48.2% | 100.0% | 1343% | Not met | 100 |
| Airline | model Claude 3.7 Sonnet | 14.7% | 53.5% | 16.2% | 41.2% | 88.6% | 60% | Not met | 100 |
| Airline | model GPT-4.1 mini | 12.5% | 15.9% | 15.4% | 49.1% | 89.3% | 56% | Not met | 50 |
| Airline | model o4-mini | 15.2% | 22.9% | 17.0% | 39.5% | 90.0% | 68% | Not met | 100 |
| Retail | model Claude 3.7 Sonnet | 5.7% | 45.1% | 6.9% | 84.4% | 92.6% | 25% | Met | 20 |
| Retail | model GPT-4.1 mini | 5.7% | 13.1% | 6.8% | 84.5% | 92.4% | 25% | Met | 20 |
| Retail | model o4-mini | 5.9% | 29.5% | 7.1% | 82.1% | 90.6% | 25% | Met | 30 |

A share within about 5 points of a threshold is inconclusive. This applies to the 80% condition in all three retail comparisons.

## Why it failed

**1. Costs changed very unevenly between jobs.** In BrowseCompPlus with `claude_code`, the middle job cost 2.75 times as much as before, but one job cost 111 times as much. With Kimi K2.5, the figures were 2.14 and 89 times. A sample of 30 jobs cannot represent such cases reliably. For Exgentic, chance and real differences between jobs cannot be separated, because each job was run once.

**2. For airline, the target was not achievable.** Only 20 jobs remained to be predicted, and identical runs differ widely. Even a prediction that already knew the average cost of every unseen job would have missed the 80% condition:

| Application | Change | Foresight error | Perfect-knowledge error | Perfect knowledge within 10% |
|---|---|---|---|---|
| Airline | model Claude 3.7 Sonnet | 14.7% | 6.3% | 77.9% |
| Airline | model GPT-4.1 mini | 12.5% | 6.9% | 72.9% |
| Airline | model o4-mini | 15.2% | 7.2% | 75.1% |
| Retail | model Claude 3.7 Sonnet | 5.7% | 1.6% | 100.0% |
| Retail | model GPT-4.1 mini | 5.7% | 1.9% | 100.0% |
| Retail | model o4-mini | 5.9% | 1.5% | 100.0% |

These three comparisons still count as not met. The 8 Exgentic comparisons alone would also have caused a fail.

**3. The range was honest but often too wide to use.** It contained the actual cost often enough in all 14 comparisons. However, its median width was up to 13 times the actual cost.

**4. One simple estimate was better.** For Kimi K2.5 in BrowseCompPlus, the simple estimate had an error of 9.1% and Foresight 30.2%. The likely reason is that a few extreme jobs distorted the correction.

## Accuracy and running cost

These are averages over all 14 comparisons.

| Sampled jobs | Foresight error | Random sampling error | Simple estimate error | Foresight within 10% | Comparisons meeting both conditions |
|---|---|---|---|---|---|
| 3 | 33.5% | 44.4% | 47.0% | 22.4% | 0 |
| 5 | 29.7% | 35.7% | 47.0% | 26.0% | 0 |
| 10 | 23.7% | 26.4% | 47.1% | 33.3% | 0 |
| 20 | 17.3% | 20.3% | 47.4% | 42.5% | 0 |
| 30 | 15.4% | 18.1% | 47.6% | 47.0% | 3 |

This table shows what running the sample would have cost at list prices, as the lowest and highest average of the application's comparisons:

| Application | 3 jobs | 10 jobs | 30 jobs |
|---|---|---|---|
| AppWorld | $2.84 to $97.77 | $8.93 to $227.05 | $26.24 to $683.74 |
| BrowseCompPlus | $0.43 to $1.87 | $0.73 to $3.55 | $2.43 to $10.97 |
| Airline | $0.09 to $1.25 | $0.24 to $3.47 | $0.75 to $10.41 |
| Retail | $0.09 to $1.11 | $0.27 to $3.29 | $0.83 to $9.96 |

Accuracy improves steadily with more jobs, but no fixed number suits every application. Retail needs about 20 to 30 jobs. Most of the others need 100 or more. Running 30 jobs of an expensive agent on every pull request may be too costly.

## Stress tests

Recorded costs were changed in known ways, with 30 sampled jobs. The table shows an application in which nothing else changed, as the lowest and highest result of the four applications.

| Situation | Within 10% | In 90% range |
|---|---|---|
| 1% of jobs cost 10 times as much | 3% to 67% | **24% to 57%** |
| 5% of jobs cost 10 times as much | 16% to 22% | 72% to 88% |
| 20% of jobs cost 10 times as much | 17% to 27% | 87% to 91% |
| 10% of jobs cost 3 times as much | 37% to 63% | About 87% |
| The 20% of jobs with the highest original cost cost 3 times as much | 62% to 90% | 98% to 100% |
| The 20% of jobs with the lowest original cost cost 3 times as much | 76% to 100% | 99% to 100% |
| Output tokens doubled | 100% | 88% to 100% |

**The most serious weakness is a small number of jobs that become far more expensive.** When 1% of jobs cost 10 times as much, the sample often contains none of them. The prediction is then too low, and the 90% range contains the actual cost in at most 57% of cases. The user receives no warning. The simulation after the first experiment showed the same weakness.

Changes that affect every job, or a group of jobs related to their original cost, are predicted much better.

## What this means for the next version

These are proposals. Nothing has been decided or built.

1. **Choose the sample size by measuring.** Run a few jobs, measure how unevenly they change, and run more only when needed.
2. **Say when a prediction is not reliable.** If the range is too wide, report "not enough information" instead of a single figure.
3. **Warn about rare expensive jobs.** If none of 50 sampled jobs became far more expensive, up to about 6% of all jobs might still do so (95% confidence).
4. **Limit the effect of extreme jobs** on the correction, and compare the result with the current method.

A later version may be developed on the four open applications. It must then be tested on the locked data (SWE-bench and telecom), with criteria written beforehand.

## Limits

The limits in [phase2.md](phase2.md#limits) apply. In particular, all applications are agents performing benchmark tasks. The result says nothing about retrieval (RAG) systems, document pipelines or small prompt changes. Full figures are saved in `data/results/`, which is not stored in Git.
