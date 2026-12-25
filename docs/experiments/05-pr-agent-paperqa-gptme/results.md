# Experiment 5, PR-Agent, PaperQA and gptme: results

Foresight ran three applications written by others and predicted every change within 10%, but it was not consistently better than a simple estimate. See the protocols for [PR-Agent](pr-agent-protocol.md) and for the [two agents and the joint rules](agent-apps-protocol.md).

| | |
|---|---|
| **Outcome** | **Not passed.** PaperQA passed. PR-Agent and gptme each missed one criterion, and all three had to pass |
| **Connection** | Supported for all three: all 540 jobs count |
| **Error** | 2.8% for the whole list and 5.5% for the jobs not run. The simple estimate's whole-list error was 3.1% |
| **Date and cost** | 2026-12-25, $34.22 |

## Results

| Criterion | PR-Agent | PaperQA | gptme |
|---|---|---|---|
| 1. Connection | Met (180 of 180) | Met (180 of 180) | Met (180 of 180) |
| 2. Accuracy | Met | Met | Met |
| 3. Honest range | Met | Met | **Not met** for the model change (80.3%) |
| 4. Improvement | **Not met** (3.3% against 1.7%) | Met (2.5% against 3.1%) | Met (2.5% against 4.3%) |
| **Result** | **Not passed** | **Passed** | **Not passed** |

Seeds 1 and 2 gave the same verdicts.

| Application | Change | Actual | Predicted: median (90% of repetitions) | Within 10% | In range |
|---|---|---|---|---|---|
| PR-Agent | Prompt | −0.4% | −0.3% (−6.1% to +4.9%) | 100.0% | 94.5% |
| PR-Agent | Opus 5.5 | +105.9% | +106.3% (+89.5% to +121.0%) | 98.0% | 93.8% |
| PaperQA | Release | −3.9% | −4.2% (−7.7% to −0.1%) | 100.0% | 92.7% |
| PaperQA | Opus 5.5 | +116.8% | +116.1% (+103.0% to +131.0%) | 99.2% | 92.7% |
| gptme | Release | +12.1% | +12.1% (+9.3% to +14.8%) | 100.0% | 94.3% |
| gptme | Opus 5.5 | +89.1% | +90.3% (+77.4% to +100.6%) | 100.0% | **80.3%** |

| Application | Change | Whole list: version 2 | Whole list: simple estimate | Whole list: plain average | Jobs not run: version 2 | Jobs not run: simple estimate |
|---|---|---|---|---|---|---|
| PR-Agent | Prompt | 2.8% | 1.5% | 4.8% | 5.6% | 3.0% |
| PR-Agent | Opus 5.5 | 3.8% | 2.0% | 5.7% | 7.5% | 3.8% |
| PaperQA | Release | 1.9% | 2.3% | 1.9% | 3.9% | 4.7% |
| PaperQA | Opus 5.5 | 3.1% | 3.9% | 3.0% | 6.1% | 7.7% |
| gptme | Release | 1.2% | 5.5% | 1.8% | 2.4% | 10.8% |
| gptme | Opus 5.5 | 3.8% | 3.1% | 4.3% | 7.5% | 6.5% |

## Interpretation

**Supported**
- **Foresight can run these applications and record their costs,** including two agents that decide for themselves how many requests to send.
- **With half of the list measured, all six changes were predicted within the 10% target.**

**Not supported**
- **That version 2 is better than the simple estimate.** Each was more accurate in three of six changes, and the simple estimate also met criterion 2 every time. Three of the six changes were changes of model, which mainly altered the price and not how much the model wrote. The rehearsal made no difference to the results of version 2.
- **That a small sample is enough.** Half of each list was measured, which makes criterion 2 lenient.
- **That the range is always reliable.** For gptme with Opus 5.5, every miss was in the same direction: the actual cost was above the range.
- **That small effects are real.** Normal variation was not measured, so −0.4% and −3.9% cannot be separated from chance.

**Problems.** No request failed, and no job was repeated. One job of PR-Agent with Opus 5.5 (`vscode-354286`) ended with exit code 1 for an unknown reason. Its cost was recorded in full, so it counts.

## Costs

| | Original | Code change | Opus 5.5 |
|---|---|---|---|
| PR-Agent | $1.4853 | $1.4787 | $3.0576 |
| PaperQA | $5.4754 | $5.2624 | $11.8721 |
| gptme, billed | $1.4348 | $1.5592 | $2.5912 |
| gptme, as graded | $1.9021 | $2.1324 | $3.5970 |

## Limits

- Three applications are not a random selection. They were chosen because they run on a laptop, are widely used or actively developed, and have documented changes.
- Exercism exercises are small, and gptme solved all of them on every version. Real coding tasks are longer and vary more.
- Each application has only one real code change, and each job was run once.
- Rare, very expensive jobs were not tested.
