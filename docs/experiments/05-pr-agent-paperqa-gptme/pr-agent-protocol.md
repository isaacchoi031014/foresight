# Experiment 5, PR-Agent: protocol

A test of real changes to an application written by others. It was planned first and then extended by two agents. The rules for all three applications are in [agent-apps-protocol.md](agent-apps-protocol.md).

| | |
|---|---|
| **Question** | Can Foresight run an external application without changing its code, and predict the cost of real changes to it? |
| **Predictor** | [Version 2](../../predictor/v2/method.md), unchanged, Git tag `predictor-v2` |
| **Criteria** | Approved on 2026-12-25, before any cost was measured |
| **Outcome** | Not passed: one of four criteria was missed. See the [results](results.md) |

## Application

[PR-Agent](https://github.com/The-PR-Agent/pr-agent) (MIT license) reads one code change and writes a review. It sends one request for each job.

| Version | Difference from the original |
|---|---|
| `original` | Commit `c3f0b121`, with Claude Sonnet 5.5 |
| `prompt-change` | Commit `cc014f5f`, the next commit. The prompt asks for a fix with each finding, and for up to six findings instead of three |
| `model-change` | Claude Opus 5.5 |

A later release (`e34269a5`, 264 commits later) was planned as well. It was left out when the experiment was reduced to 60 jobs: it sends the same requests as `prompt-change` in 93 of 100 jobs, and the one job in which it differs strongly is not among the 60.

**Jobs.** The 6 most recently merged pull requests, up to 2026-12-19, of each of 10 well-known repositories: Django, FastAPI, React, Next.js, VS Code, Hugo, Tokio, Rails, Kubernetes and Kafka. Changes made by automated accounts are left out. The size of a change played no part in the selection. The list is in [pr-agent-jobs.json](../../../apps/pr-agent-jobs.json).

**Seen before the criteria were fixed:** the size of every request, from free runs against a simulated provider. No real answer, token count or cost had been seen.

## Rehearsal

The rehearsal improves the simple estimate at no cost. Every job is run on both versions against a simulated provider.

- **Input** = the real original input × the change in request size between the two rehearsals.
- **Output** = the real original output.
- Both are priced at the model that the changed version asks for.
- If the number of requests differs from that of the original run, the original's tokens are used instead.

A rehearsal shows changes in what an application sends. It cannot show changes in the length of answers.

## Method

1. Every version is run on every job once, so the actual cost of the list is known. The predictor is then tested on the saved costs, without further requests.
2. Version 2 may run 30 of the 60 jobs. There are 1,000 repetitions, and seed 0 decides. The definitions of [experiment 3](../03-holdout/protocol.md#method) apply.
3. Prices per million input and output tokens are $2 and $10 for Claude Sonnet 5.5, and $4 and $20 for Claude Opus 5.5, [checked](https://platform.claude.com/docs/en/about-claude/pricing) on 2026-12-25.
4. Answers are limited to 8,000 tokens, including reasoning. PR-Agent's own retries are switched off.
5. **A job counts** if the provider answered all of its requests completely, whatever the application did with the answers. A job interrupted by a connection error, a temporary provider error or the time limit is repeated once, and the extra cost is reported.
6. A job that does not count in either version is left out of that comparison and reported.

## Pass criteria

All four must be met.

| | Criterion |
|---|---|
| **1. Connection** | At least 95% of the jobs count on each version and in each comparison, without any change to the application's code |
| **2. Accuracy** | The whole-list error is at most 10% in at least 80% of repetitions |
| **3. Honest range** | The 90% range contains the actual cost of the jobs not run in at least 85% of repetitions |
| **4. Improvement** | Averaged over the changes, the whole-list error of version 2 is smaller than that of the simple estimate with rehearsal, which uses the same measured costs for the jobs run. In no change is it more than 2 points larger |

Criteria 2 and 3 must be met by both changes.
