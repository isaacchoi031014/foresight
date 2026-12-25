# Experiment 2, Exgentic and tau2-bench: results

With 30 jobs, version 1 was accurate for one of four applications. The failure led to version 2. See the [protocol](protocol.md) for the method and criteria.

| | |
|---|---|
| **Outcome** | **Not passed:** 3 of 14 comparisons met the accuracy criterion, and 12 were needed |
| **Error, jobs not run** | 15.4%, against 47.6% for the simple estimate |
| **Date and cost** | 2026-12-24, $0 |

## Results

| Criterion | Result |
|---|---|
| 1. Accuracy and honest range | **Not met:** 3 of 14 |
| 2. Improvement | **Met:** Foresight 15.4%, plain random sampling 18.1%, simple estimate 47.6% |

Seeds 1 and 2 gave the same result, as did removing any single job.

| Application | Change | Foresight's error | Simple estimate's error | Within 10% | In range | Both conditions |
|---|---|---|---|---|---|---|
| AppWorld | DeepSeek V3.2 | 17.4% | 27.1% | 36.2% | 100.0% | Not met |
| AppWorld | Kimi K2.5 | 20.8% | 51.8% | 31.5% | 93.3% | Not met |
| AppWorld | Gemini 3 Pro | 12.7% | 143.1% | 48.1% | 96.8% | Not met |
| AppWorld | `openai_solo` | 15.1% | 49.6% | 41.5% | 92.6% | Not met |
| BrowseCompPlus | Kimi K2.5 | 30.2% | 9.1% | 19.1% | 99.9% | Not met |
| BrowseCompPlus | `openai_solo` | 21.9% | 57.8% | 28.1% | 100.0% | Not met |
| BrowseCompPlus | `smolagents_code` | 25.5% | 110.6% | 24.4% | 99.0% | Not met |
| BrowseCompPlus | `claude_code` | 12.2% | 37.1% | 48.2% | 100.0% | Not met |
| Airline | Claude 3.7 Sonnet | 14.7% | 53.5% | 41.2% | 88.6% | Not met |
| Airline | GPT-4.1 mini | 12.5% | 15.9% | 49.1% | 89.3% | Not met |
| Airline | o4-mini | 15.2% | 22.9% | 39.5% | 90.0% | Not met |
| Retail | Claude 3.7 Sonnet | 5.7% | 45.1% | 84.4% | 92.6% | Met |
| Retail | GPT-4.1 mini | 5.7% | 13.1% | 84.5% | 92.4% | Met |
| Retail | o4-mini | 5.9% | 29.5% | 82.1% | 90.6% | Met |

No change of agent met the first criterion, so Foresight could not be described as working for such changes.

### Why it failed

1. **Costs changed very unevenly.** In BrowseCompPlus with `claude_code`, the middle job cost 2.75 times as much as before, and one job 111 times as much. Thirty jobs cannot represent such cases.
2. **For airline, the target was out of reach.** Only 20 jobs remained, and identical runs differ widely. Even a prediction that knew the average cost of every remaining job would have been within 10% in only 73% to 78% of cases.
3. **The range was honest but too wide to be useful.** Its median width was up to 13 times the actual cost.

### More jobs reduce the error

| Sampled jobs | Foresight's error | Within 10% | Comparisons meeting both conditions |
|---|---|---|---|
| 3 | 33.5% | 22.4% | 0 |
| 10 | 23.7% | 33.3% | 0 |
| 20 | 17.3% | 42.5% | 0 |
| 30 | 15.4% | 47.0% | 3 |

No fixed number suits every application. On lists of 1,000 simulated jobs, retail needed 20 to 30 jobs and most others 100 or more. At list prices, a sample of 30 would have cost between $0.75 and $683.74, depending on the application.

### Stress tests

Recorded costs were changed in known ways, in applications where nothing else changed. The table shows the lowest and highest result of the four applications.

| Situation | Within 10% | In the 90% range |
|---|---|---|
| 1% of jobs cost 10 times as much | 3% to 67% | **24% to 57%** |
| 5% of jobs cost 10 times as much | 16% to 22% | 72% to 88% |
| 20% of jobs cost 10 times as much | 17% to 27% | 87% to 91% |
| 10% of jobs cost 3 times as much | 37% to 63% | About 87% |
| The 20% most expensive jobs cost 3 times as much | 62% to 90% | 98% to 100% |
| The 20% cheapest jobs cost 3 times as much | 76% to 100% | 99% to 100% |
| Output tokens doubled | 100% | 88% to 100% |

**The most serious weakness is a small number of jobs that become far more expensive.** The sample often contains none of them, and the user receives no warning.

## Consequence

[Version 2](../../predictor/v2/method.md) was developed on this data. It decides how many jobs to run, says when a prediction is not reliable, and states the risk of rare, expensive jobs.
