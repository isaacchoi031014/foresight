# Experiments

Foresight has been tested in eight experiments. In each one, the method and pass criteria were fixed in writing before any prediction was graded.

## Results

| | [1. Internal applications](01-internal-apps/results.md) | [2. Exgentic and tau2-bench](02-exgentic-tau2/results.md) | [3. Holdout](03-holdout/results.md) | [4. SWE-bench Verified](04-swe-bench/results.md) | [5. PR-Agent, PaperQA, gptme](05-pr-agent-paperqa-gptme/results.md) |
|---|---|---|---|---|---|
| **Outcome** | Passed | **Not passed** (3 of 14; 12 needed) | Passed | Passed narrowly | **Not passed** (1 of 3 applications; 3 needed) |
| **Date** | 2026-12-23 | 2026-12-24 | 2026-12-24 | 2026-12-25 | 2026-12-25 |
| **Question** | Does the method work at all? | Does it work on data made by others? | Does version 2 work on unseen data? | Are 100 of 500 jobs enough? | Can it run and predict real applications? |
| **Data** | 4 own applications | 4 agent applications | 2 agent applications | 1 coding agent | PR-Agent, PaperQA, gptme |
| **Changes** | 6: model, prompt, code | 14: model, agent | 8: model, agent, policy | 11: model | 6: model, prompt, release |
| **Predictor** | Version 1 | Version 1 | Version 2 | Version 2 | Version 2 |
| **Jobs run** | 40 of 100 | 30 of 50 to 114 | 53 to 75 of about 100 | 100 of about 500 | 30 of 60 |
| **Error, whole list** | Not measured | Not measured | 3.9% | 5.8% | 2.8% |
| **Error, jobs not run** | 1.4% | 15.4% | 13.1% | 7.3% | 5.5% |
| **Simple estimate's error** | 11.1% | 47.6% | 15.4% | 44.8% | 3.1% |
| **API cost** | $33.41 | $0 | $0 | $0 | $34.22 |

**Reading the table**
- *Error* is the average absolute error over all changes and 1,000 random samples.
- The *simple estimate* assumes that token usage does not change and applies the new prices. Its error is given on the basis used for the outcome: the jobs not run in experiments 1 and 2, and the whole list in the others.
- The whole-list error includes costs that were measured, so it is always lower than the error for the jobs not run.
- The experiments differ in data, sample size and criteria. Their figures are not directly comparable.

**[6. AI-guided sampling](06-ai-guided-sampling/results.md)** (2026-12-26, $0.06) tested an addition to version 2 and is therefore not part of the table. An AI judged which jobs a change affects, and the sample was balanced accordingly. **Not passed:** the error fell from 3.6% to 3.4% on one new comparison, and a pass was out of reach. The planned paid runs were not needed.

**[7. Code impact analysis](07-code-impact/results.md)** (2026-12-26, $5.15) tested whether an AI can tell which commands of PR-Agent a pull request affects, and whether this improves predictions. The AI found all 13 affected commands and released 43 of 44 unaffected ones. The error fell from 4.7% to 2.0% and from 6.1% to 4.2%. **Not passed:** in the second comparison, the 90% range was right in only 69% of the repetitions instead of the required 85%. A free comparison of rehearsed requests was as accurate as the AI.

**[8. Code impact analysis on agents](08-agent-code-impact/results.md)** (2026-12-26, $0.25) repeated the first question with PaperQA and gptme, whose later requests depend on real answers. **Criteria met:** in PaperQA, the AI found all 5 request changes that a basic rehearsal missed, and raised no false alarm for 12 other pull requests. However, a free rehearsal that uses the agent's tools, added afterward, found 3 to 5 of them, depending on the order of the tools. gptme had no such case.

## Conclusions

**Supported**
- **A balanced sample predicts the total cost well.** With 100 of about 500 jobs, 8 of 11 model changes were predicted within 10% in at least 80% of repetitions.
- **More jobs reduce the error.** On the long list, it fell from 8.7% with 50 jobs to 4.4% with 150.
- **The 90% range is usually honest.** It met its condition in 7 of 8, 11 of 11 and 5 of 6 comparisons in experiments 3 to 5.
- **External applications can be connected.** All 540 jobs of three applications ran, and their costs were recorded.

**Not supported**
- **That the formula beats a plain average** of the same sample. In experiments 3 and 4, there was no clear difference.
- **That Foresight always beats the simple estimate.** In experiment 5, each was more accurate in three of six changes.
- **That a small sample is enough for short lists.** Experiments 3 and 5 measured half of the list or more.
- **That a success report means a better prediction.** The stopping rule was not supported in experiments 3 and 4.
- **That rare, expensive jobs are detected.** In stress tests, single predictions were often far off and ranges too narrow. A sample that misses such jobs predicts too low.
- **That the results hold for every application.** Public data covers only agents, and only three external applications were run.

## Later checks on the same data

The data of all experiments has now been seen. It can be used to develop a new predictor, but not to prove that it works. [Version 3](../predictor/v3/comparison.md) was compared with version 2 in this way, and was not adopted.

## Safeguards against bias

- **Criteria first.** Changes made before grading are described in each document.
- **Reserved data.** The data of experiments 3 and 4 was locked by the program and graded once.
- **Fixed code.** Each graded predictor has a Git tag, and its SHA-256 fingerprint is checked or saved with the result.
- **Fixed random seed.** Seed 0 decides. Seeds 1 and 2 are reported.
- **Full reporting.** Failed tests, failed requests, early endings and excluded data are reported.

One change deserves attention. The improvement criterion of experiment 1 was relaxed after the first live checks, but before any prediction was graded. Under the original rule, that experiment would not have passed.

Each experiment has a protocol (question, data, method and criteria) and a results document. On 2026-12-26 they were shortened, without changing any criterion or result. The complete protocols, as approved before grading, are in the Git history: `git show 12cc2f9:docs/` lists them.

## Paid runs

Experiments 2 to 4 used recorded data and cost nothing. Experiment 6 used recorded data and one paid request.

| Date | Purpose | Models | Jobs | Cost | Outcome |
|---|---|---|---|---|---|
| 2026-12-23 | Single-turn live check | Sonnet 5.5, Sonnet 5.6 | 1 job on 3 versions | $0.0471 | Completed; no flags |
| 2026-12-23 | Pipeline live check | Sonnet 5.5, Sonnet 5.6 | 1 job on 2 versions | $0.1087 | Completed; no flags |
| 2026-12-23 | Pipeline rerun | Sonnet 5.5, Sonnet 5.6 | 1 job on 2 versions | $0.1110 | Completed; no flags |
| 2026-12-23 | Chatbot live check | Sonnet 5.5, Sonnet 5.6 | 1 job on 2 versions | $0.1316 | Completed; possible drift in 2 of 4 replies |
| 2026-12-23 | Agent live check | Sonnet 5.5, Sonnet 5.6 | 2 jobs on 2 versions | $0.1507 | Completed; no flags |
| 2026-12-23 | Pilot | Sonnet 5.5, Sonnet 5.6, Opus 5.6 | 10 jobs three times on the original; 4 jobs on 6 versions | $1.3140 | Completed; no flags. Some answers came from the live checks |
| 2026-12-23 | Experiment 1: full run | Sonnet 5.5, Sonnet 5.6, Opus 5.6 | 100 jobs on 7 versions | $31.5507 | Completed; no flags. Overall result: PASS. Some answers came from earlier runs |
| 2026-12-25 | Experiment 5: cost check | Sonnet 5.5 | 5 jobs of each application on the original | $0.7686 | Completed; all 15 jobs count |
| 2026-12-25 | Experiment 5: PR-Agent and gptme | Sonnet 5.5, Opus 5.5 | 60 jobs on 3 versions of each | $11.2941 | Completed; 360 of 360 count; 1 application error. Some jobs came from the cost check |
| 2026-12-25 | Experiment 5: PaperQA | Sonnet 5.5, Opus 5.5 | 60 jobs on 3 versions | $22.1540 | Completed; 180 of 180 count. Some jobs came from the cost check. Overall result of the three: [NOT PASSED](05-pr-agent-paperqa-gptme/results.md) |
| 2026-12-26 | Experiment 6: AI judgment of 114 jobs | Sonnet 5.6 | 1 request | $0.0567 | Completed; usable. Overall result: [NOT PASSED](06-ai-guided-sampling/results.md). The 40 planned jobs of PR-Agent ($1.50) were not run |
| 2026-12-26 | Experiment 7: AI analysis of 20 pull requests | Sonnet 5.6 | 20 requests | $0.4535 | Completed; all usable. Criteria 1 and 2 met |
| 2026-12-26 | Experiment 7: PR-Agent with three commands | Sonnet 5.5 | 30 diffs, 180 runs, 204 requests | $4.6925 | Completed; 180 of 180 count. Overall result: [NOT PASSED](07-code-impact/results.md) |
| 2026-12-26 | Experiment 8: AI analysis of 18 pull requests | Sonnet 5.6 | 18 requests | $0.2452 | Completed; all usable. Overall result: [criteria met](08-agent-code-impact/results.md) |
| 2026-12-31 | [Demonstration on GitHub](../architecture/github-action.md#tested-on-github) | Sonnet 5.6, Opus 5.6 | 10 jobs recorded; 2 pull requests of 10 jobs | $0.1083 | Completed; all jobs count. Paid on GitHub's computers and entered in the local ledger by hand, as one amount, rounded up |
| | **Total** | | | **$73.1869** | |
