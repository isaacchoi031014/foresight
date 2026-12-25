# Evaluation summary

Foresight has been tested five times. This page summarizes the results. Each protocol defines the method and pass criteria, which were fixed before any prediction was graded.

## Results

| | First experiment | Independent validation | Holdout test | Long-list test | Three applications |
|---|---|---|---|---|---|
| **Date** | 2026-12-23 | 2026-12-24 | 2026-12-24 | 2026-12-25 | 2026-12-25 |
| **Predictor** | Version 1 | Version 1, unchanged | Version 2 | Version 2, unchanged | Version 2, unchanged |
| **Data** | 4 purpose-built applications | AppWorld, BrowseCompPlus, airline and retail agents | SWE-bench and telecom agents | mini-SWE-agent on SWE-bench Verified | PR-Agent, PaperQA and gptme, run live |
| **Changes** | 6: model, prompt, code | 14: model, agent | 8: model, agent, policy | 11: model | 6: prompt, release, model |
| **Jobs run** | 40 of 100 | 30 of 50 to 114 | 53 to 75 of about 100 | 100 of about 500 | 30 of 60 |
| **Average error, whole list** | Not measured | Not measured | 3.9% | 5.8% | 2.8% |
| **Average error, jobs not run** | 1.4% | 15.4% | 13.1% | 7.3% | 5.5% |
| **Simple estimate's error, same basis as the outcome** | 11.1% | 47.6% | 15.4% | 44.8% | 3.1% |
| **Outcome** | Passed | **Not passed** (3 of 14; 12 needed) | Passed | Passed narrowly | **Not passed** (1 of 3 applications; 3 needed) |
| **API cost** | $33.41, with live checks and pilot | $0 | $0 | $0 | $34.22 |
| **Documents** | [Protocol and results](experiments.md) | [Protocol](phase2.md), [results](validation-results.md) | [Protocol](holdout.md), [results](holdout-results.md) | [Protocol](long-list.md), [results](long-list-results.md) | [Protocol](agent-apps-test.md), [results](three-apps-results.md) |

The tests have different criteria, data and sample sizes, so their figures are not directly comparable. In particular, the first two were graded on the jobs not run, and the others on the whole list. The last test measured half of each list. The whole-list error includes measured costs and is therefore easier to keep low.

## What the evidence supports

- **A balanced sample predicts total cost well.** With 100 of about 500 jobs run, the prediction was within 10% in at least 80% of repetitions for 8 of 11 model changes.
- **More jobs reduce the error.** In the long-list test, the whole-list error fell from 8.7% with 50 jobs to 4.4% with 150.
- **The 90% range is close to its stated level.** It met its condition in 7 of 8 comparisons in the holdout test, in all 11 of the long-list test and in 5 of 6 of the three-application test.
- **External applications can be connected.** All 540 jobs of PR-Agent, PaperQA and gptme were run and their costs recorded.
- **Assuming unchanged token usage can be unreliable.** Its error was large in most comparisons on public data. In the three-application test, however, the simple estimate met the 10% target for all six changes.

## What the evidence does not support

- **That the formula is better than a plain average.** In the holdout and long-list tests, there was no clear difference between them.
- **That Foresight is always better than the simple estimate.** In the three-application test, each was more accurate in three of six changes.
- **That a success report means a better prediction.** The rule for stopping early was not supported by either test of version 2.
- **That Foresight works for every application.** The tests on public data cover only agents. Real code changes were tested on three applications, with one such change each.
- **That rare, expensive jobs are detected.** In stress tests, they caused predictions that were too low and ranges that were too narrow.

## Safeguards against bias

- **Criteria first.** Methods and pass criteria were fixed in writing before grading. Changes made before grading are described in the protocols.
- **Reserved data.** The holdout and long-list data was locked by the program and graded once.
- **Unchanged predictor.** Each graded version has a Git tag, and its fingerprint (SHA-256) is checked or saved with the results.
- **Repeated sampling.** Results are based on 1,000 random samples with a seed fixed in advance.
- **Full reporting.** Failed tests, early endings, failed requests and data left out are reported.

One change deserves particular attention: the improvement criterion of the first experiment was relaxed after the first live checks, but before any prediction was graded. Under the original rule, that experiment would not have passed. See [experiments.md](experiments.md#pass-criteria).
