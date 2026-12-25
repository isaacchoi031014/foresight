# Experiment 5, PaperQA and gptme: protocol and joint rules

PR-Agent sends one request for each job. This part adds two agents, whose model decides how many requests a job needs. It also contains the rules for all three applications together.

| | |
|---|---|
| **Predictor** | [Version 2](../../predictor/v2/method.md), unchanged, Git tag `predictor-v2` |
| **Criteria** | Those of the [PR-Agent protocol](pr-agent-protocol.md#pass-criteria), applied to each application. Decided on 2026-12-25, before any cost was measured |
| **Outcome** | PaperQA passed, and gptme missed one of four criteria. See the [results](results.md) |

Everything in the PR-Agent protocol applies, except where this document says otherwise.

## Applications

| | [PaperQA](https://github.com/Future-House/paper-qa) | [gptme](https://github.com/gptme/gptme) |
|---|---|---|
| **What it does** | Searches papers, gathers evidence and answers a question | Reads and edits files and runs tests |
| **License** | Apache 2.0 | MIT |
| **Jobs** | 60 questions on papers of the QASPER development set, each with two other papers as distractors | 60 Exercism Python exercises |
| **`original`** | Commit `565cbb13`, with Claude Sonnet 5.5 | Commit `4ac96251`, with Claude Sonnet 5.5 |
| **`release`** | Release v2025.12.17 (`f3f08535`), 112 commits later | Commit `167f6f0d`, 484 commits later |
| **`model-change`** | Claude Opus 5.5 | Claude Opus 5.5 |

The 60 jobs are the first of 100 in a random order with seed 0. The lists are in [`apps/`](../../../apps/).

## Differences from the PR-Agent test

1. **No rehearsal.** The number of requests changes between identical runs, so requests cannot be paired. The simple estimate is the original's tokens at the new model's price.
2. **Prompt caching.** gptme uses it. Cache reads in the first request of a job are priced as cache writes, as if each job ran alone. Otherwise, a job's cost would depend on the job before it. The billed cost is reported as well.
3. **Limits.** One answer may have 8,000 tokens in PaperQA and 16,000 in gptme, and a job may send 50 requests. A job ended by a limit counts at its full cost if every request was answered.
4. **Confinement.** gptme runs commands written by the model. Each job is confined to its own folder, without internet access.
5. **Settings of PaperQA.** It normally forces the model to call a tool, which current Claude models reject. One sentence in its instructions asks for a tool call instead, equally in all versions. It uses keyword search instead of embeddings, no metadata lookup, and less evidence for each question than by default.
6. **Quality is not judged.** Whether an exercise is solved or an answer is correct does not affect the result.

## Joint rules

- Each application passes or fails on its own four criteria. **The experiment passes only if all three pass.**
- **Connection and accuracy are separate claims.** Criterion 1 alone supports the claim that Foresight can run an application.
- If application errors affect more than 5% of the jobs in any version, no claim about connection is made.
- A failure is reported by criterion, without a new grading. All applications are graded together, once.

**Spending.** The project's total limit was $75, of which $33.41 had been spent. Five jobs of each application were first run on `original` to estimate the cost. If the estimate did not fit, the experiment was reduced in an order fixed in advance. That choice depended only on the costs of the original, so it could not favor a result.

## Changes before grading

All were recorded before any prediction was graded.

| Change | Reason |
|---|---|
| 60 jobs instead of 100, and two changes for each application | The owner asked for a smaller experiment, before any cost was measured |
| No second run of the original, which would have measured normal variation | Left out by rule after the cost check |
| PaperQA was left out, then added again | Left out by rule as the most expensive application. The owner wanted all three, so a condition was added: it runs if the remaining money is at least 1.1 times its estimate. The condition was met |
| Interim grading of PR-Agent and gptme | Requested by the owner. It took place after the PaperQA run had started with fixed settings |

## Expectations and limits

- The cost of an agent's job can differ widely between identical runs, and the predictor sees each job once.
- Three applications are not a random selection. They were chosen because they run on a laptop, are widely used or actively developed, and have documented changes.
- Exercism exercises are small tasks that the model may know from training.
