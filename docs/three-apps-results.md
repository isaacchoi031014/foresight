# Three-application experiment: results

The fifth evaluation, and the first with external applications. PR-Agent, PaperQA and gptme were run with Claude through Foresight's gateway. The protocols are [agent-apps-test.md](agent-apps-test.md) and [pr-agent-test.md](pr-agent-test.md).

| | |
|---|---|
| **Date** | 2026-12-25 |
| **Outcome** | **Not passed.** PaperQA passed. PR-Agent and gptme each missed one criterion, and all three had to pass |
| **Connection** | Supported for all three applications: all 540 jobs of the test count |
| **Predictor** | Version 2, Git tag `predictor-v2`, unchanged |
| **Sample** | 30 of 60 jobs for each change |
| **API cost** | $34.22 |

## Results by criterion

| Criterion | PR-Agent | PaperQA | gptme |
|---|---|---|---|
| 1. At least 95% of jobs count on each version | Met (180 of 180) | Met (180 of 180) | Met (180 of 180) |
| 2. Whole-list error within 10% in at least 80% of repetitions | Met | Met | Met |
| 3. The 90% range contains the cost of the jobs not run in at least 85% of repetitions | Met | Met | **Not met** for the model change (80.3%) |
| 4. Smaller average error than the simple estimate, and in no change more than 2 points larger | **Not met** (3.3% against 1.7%) | Met (2.5% against 3.1%) | Met (2.5% against 4.3%) |
| **Result** | **Not passed** | **Passed** | **Not passed** |

## Predictions

Figures are based on 1,000 random samples with seed 0. The predicted change is the median. Seeds 1 and 2 gave the same verdicts.

| Application | Change | Actual | Predicted (90% of repetitions) | Within 10% | Actual cost in the 90% range |
|---|---|---|---|---|---|
| PR-Agent | Prompt | −0.4% | −0.3% (−6.1% to +4.9%) | 100.0% | 94.5% |
| PR-Agent | Opus 5.5 | +105.9% | +106.3% (+89.5% to +121.0%) | 98.0% | 93.8% |
| PaperQA | Release, 112 commits | −3.9% | −4.2% (−7.7% to −0.1%) | 100.0% | 92.7% |
| PaperQA | Opus 5.5 | +116.8% | +116.1% (+103.0% to +131.0%) | 99.2% | 92.7% |
| gptme | Release, 484 commits | +12.1% | +12.1% (+9.3% to +14.8%) | 100.0% | 94.3% |
| gptme | Opus 5.5 | +89.1% | +90.3% (+77.4% to +100.6%) | 100.0% | **80.3%** |

Average error by method. All methods measured 30 jobs, except in the last column, which shows the error of version 2 for the jobs not run.

| Application | Change | Version 2 | Simple estimate | Plain average | Version 2, jobs not run |
|---|---|---|---|---|---|
| PR-Agent | Prompt | 2.8% | 1.5% | 4.8% | 5.6% |
| PR-Agent | Opus 5.5 | 3.8% | 2.0% | 5.7% | 7.5% |
| PaperQA | Release | 1.9% | 2.3% | 1.9% | 3.9% |
| PaperQA | Opus 5.5 | 3.1% | 3.9% | 3.0% | 6.1% |
| gptme | Release | 1.2% | 5.5% | 1.8% | 2.4% |
| gptme | Opus 5.5 | 3.8% | 3.1% | 4.3% | 7.5% |

## Interpretation

**Supported**
- **Foresight can run these external applications and record their costs.** They include two agents, one of which needed 4 to 28 requests for a job. The applications were connected through configuration files and, for the two agents, a small driver script. PaperQA also needed an adjusted option and one added sentence, as described in the protocol.
- **With half of the list measured, the total cost was predicted within the 10% target** for all six changes.

**Not supported**
- **That version 2 is better than a simple estimate.** Each was more accurate in three of the six changes, and the simple estimate also met criterion 2 every time. For PaperQA, there was no clear difference between version 2 and the plain average.
- **That a small sample is enough.** Half of each list was measured, and the whole-list error includes those measured costs. This makes criterion 2 lenient.
- **That the 90% range is always reliable.** For gptme with Opus 5.5, every miss was in the same direction: the actual cost was above the range. No claim is made for this change.
- **That small effects are real.** `repeat` was left out, so normal variation was not measured. The effects of the code changes, including −0.4% and −3.9%, cannot be separated from chance.

A likely reason for the result of PR-Agent is that it sends one request for each job, whose size is known from the free rehearsal. Little is then left for a sample to correct. This was not tested.

## Problems and completeness

- No request failed, no job was repeated and no limit was reached.
- One job had an application error: `vscode-354286` of PR-Agent with Opus 5.5 ended with exit code 1, for an unknown reason. Its cost was recorded in full, so it counts under the rules.
- gptme solved all exercises on all versions. The exercises were therefore easy for both models, and harder tasks may vary more.

## Costs

| Application | Original | Code change | Opus 5.5 |
|---|---|---|---|
| PR-Agent | $1.4853 | $1.4787 | $3.0576 |
| PaperQA | $5.4754 | $5.2624 | $11.8721 |
| gptme, billed | $1.4348 | $1.5592 | $2.5912 |
| gptme, graded | $1.9021 | $2.1324 | $3.5970 |

The graded costs of gptme differ from the billed ones because cache reads in the first request of a job are priced as cache writes. The cost check of $0.77 is included in the figures for the original versions.

## Deviations from the first plan

All were recorded in the protocol before any prediction was graded:

- The experiment was reduced to 60 jobs and two changes for each application.
- `repeat` was left out by rule after the cost check.
- PaperQA was first left out by the same rule, then added under a condition that the remaining money met.
- PR-Agent and gptme were graded in an interim report after the PaperQA run had started. The final grading gave the same results.
