# PR-Agent test: protocol

This document defines the fifth test of Foresight: real changes to an application written by someone else, run with a real model.

| | |
|---|---|
| **Status** | Criteria approved on 2026-12-25, after a statistical review and before any cost was measured. They must not be changed |
| **Predictor** | Version 2, Git tag `predictor-v2`, unchanged |
| **Budget** | Shared with two other applications, within the total limit of $75. See [agent-apps-test.md](agent-apps-test.md#size-and-spending) |

## Purpose

The earlier tests used our own applications or records made by others. This test asks two questions:
1. Can Foresight run an external application without changes to its code?
2. Does it predict the cost of real changes to that application?

## Data

**Application.** [PR-Agent](https://github.com/The-PR-Agent/pr-agent) (MIT license), command `review`, in its plain-diff mode. It reads one code change and writes a review.

**Versions.** All use Claude Sonnet 5.5, except the model change.

In the configuration file, `prompt` is called `prompt-change`, `model` is called `model-change`, and `repeat` is run 2 of `original`.

| Name | Version | Kind of change |
|---|---|---|
| `original` | Commit `c3f0b121` | |
| `prompt` | Commit `cc014f5f`, the next commit | Prompt: offer a fix with each finding, and report up to six findings instead of three |
| `release` | Release v0.51.0, commit `e34269a5`, 264 commits later | Logic, settings and prompt |
| `model` | `original` with Claude Opus 5.5 | Model |
| `repeat` | `original`, run a second time | None. Measures normal variation |

`prompt` was chosen because its description announces longer answers. `release` is the newest release that was considered. Both were chosen before any cost was measured.

**Jobs.** 100 public code changes: the 10 most recently merged pull requests, up to 2026-12-19, of each of 10 well-known repositories (Django, FastAPI, React, Next.js, VS Code, Hugo, Tokio, Rails, Kubernetes and Kafka). Changes made by automated accounts are left out. All repositories use the MIT, BSD or Apache 2.0 license. The size of the changes played no part in the selection. The list, with the source and checksum of each file, is in [pr-agent-jobs.json](../apps/pr-agent-jobs.json).

**What was seen before the criteria were fixed.** All jobs were run with `original`, `prompt` and `release` against a simulated provider. Each job sent one request. The size of every request is therefore known, but no real answer, token count or cost. `release` changes the request of only 7 jobs compared with `prompt`. In one of them, `fastapi-16954`, the request grows about ninefold, because the limit on the text read was raised from 32,000 to 256,000 tokens. That job accounts for almost all of the growth in input.

## Rehearsal

The rehearsal is a new source for the simple estimate, which the predictor uses as its starting point. It was designed after the finding above, so this test cannot show that it helps other applications.

1. Every job is run on both versions against the simulated provider. This costs nothing.
2. If both rehearsals of a job send the same number of requests as its real original run, then for each request in order:
   - estimated input = real original input × (size of the changed request ÷ size of the original request), both from the rehearsals
   - estimated output = real original output
   - both are priced at the model that the changed version asked for
3. Otherwise, the job keeps the earlier estimate: the original's tokens at the new model's price.
4. The size of a request is the number of characters of its system and message text. The predictor still forms its size groups from the real original cost. The rule used for each job is fixed before any cost of the changed version is read. No job is marked as unchanged.

The number of jobs that used each rule is reported. Rehearsal shows changes in what an application sends. It cannot show changes in the length of answers, and is of little use where later requests depend on earlier answers. The predictor's formula, sampling and stopping rule do not change.

## Method

1. A job's cost is the sum of its requests at list prices: $2 and $10 per million input and output tokens for Claude Sonnet 5.5, $4 and $20 for Claude Opus 5.5. The [prices](https://platform.claude.com/docs/en/about-claude/pricing) were checked on 2026-12-25. Long inputs cost no more per token. Caching is not used.
2. Answers are limited to 8,000 tokens, including reasoning. PR-Agent's automatic retries after a timeout or a rejected request are switched off. It still asks once more after an empty answer. This is its normal behavior, so both requests count in the job's cost.
3. **Every version is run on every job once,** so the actual cost of the whole list is known. The predictor is then tested on the saved costs by drawing samples, without further requests.
4. Version 2 runs with a limit of **50 jobs for a planned list of 100, and 30 jobs for a list of 80 or 60**. The limit does not change if jobs are left out. There are 1,000 repetitions with different random samples. Seed 0 decides; seeds 1 and 2 are reported. The definitions in [holdout.md](holdout.md#method) apply.
5. **Which jobs count.** A job counts if the provider answered every one of its requests completely, whatever the application did with the answer. Refusals and answers cut off at the length limit count, because they are billed. A job interrupted by a connection error, a temporary provider error or the time limit is repeated once, and its first attempt is reported as an extra cost. A request rejected as invalid or too long is not repeated. The time limit is longer than an answer of 8,000 tokens needs, and an answer is recorded even if the application stops waiting for it. Such a job counts and is not repeated.
6. A job that does not count in either version is left out of that comparison and reported. A comparison with fewer than 95% of the jobs does not meet criteria 2 and 3, and criterion 4 is then not met.
7. If `fastapi-16954` is in the list but does not count in `original` or `release`, then `release` does not meet criteria 2 and 3. Otherwise, its removal would make that comparison easy.
8. `repeat` runs last. If the limit is reached, rule 7 of [agent-apps-test.md](agent-apps-test.md#size-and-spending) applies.
9. **One grading.** The grader is tested on artificial data, reviewed and committed before the main run. If a program error is found afterward, only that error is corrected and both results are published.

## Cost check and number of jobs

**Replaced on 2026-12-25, before any cost was measured.** PR-Agent is tested together with two other applications. The [rules for size and spending](agent-apps-test.md#size-and-spending) of that experiment apply instead of steps 3 to 5 below. The [reduced plan](agent-apps-test.md#reduced-plan) also applies: 60 jobs, and `prompt` and `model` as the only changes.

Five jobs, drawn at random, are first run on `original` only. No changed version is run, so nothing is learned about the size of any change. These runs are part of the main test. The main test is then sized by this rule:

1. **Input** of each version = billed tokens per character in the five jobs (all their tokens divided by all their characters) × the known size of its requests. The size for `model` is that of `original`.
2. **Output** of each job = the mean of the five jobs, doubled for `prompt` and `release`.
3. Each version is priced at its model's prices, and 25% is added to the sum.
4. The sum is compared with the budget that remains after the cost check. If it is too high, `repeat` is limited to 30 jobs drawn at random.
5. If it is still too high, the list is cut to the 8, then 6, most recent changes of each repository. If 60 jobs do not fit, the test stops and the owner decides.

`fastapi-16954` is in the lists of 100 and 80, but not in the list of 60. Jobs of the cost check that fall outside a shortened list are reported but not graded. The spending guard stops the run at the approved amount in every case.

## Pass criteria

The three changes are `prompt`, `release` and `model`. `prompt` and `release` send the same request in 93 of 100 jobs, so they count as one kind of change. The test passes only if all four criteria are met.

| | Criterion |
|---|---|
| **1. Connection** | At least 95% of the jobs count on each of the four versions `original`, `prompt`, `release` and `model`, and in each comparison, without any change to the application's code |
| **2. Accuracy** | The whole-list error is at most 10% in at least 80% of repetitions |
| **3. Honest range** | The 90% range contains the actual cost of the jobs not run in at least 85% of repetitions |
| **4. Improvement** | Averaged over the three changes, the whole-list error of version 2 is smaller than that of the simple estimate with rehearsal, which uses the same measured costs for the jobs run. In no change is it more than 2 points larger |

**Criteria 2 and 3 must both be met by `model`, and both by the same one of `prompt` and `release`.** Any change that misses either is named, and no claim is made for it.

For the reduced plan, criterion 1 covers `original`, `prompt` and `model`, criteria 2 and 3 must be met by both `prompt` and `model`, and criterion 4 averages these two.

## Also reported

- Every change separately, with the actual change in percent and the predicted change (median and 5th to 95th percentile over the repetitions)
- `repeat`: the difference between two runs of the same version. If it covers the whole list, also the accuracy of the prediction
- Whether the simple estimate and the plain average would also meet criterion 2. Half of the list is measured, so criterion 2 alone is lenient
- A difference from the plain average below 0.5 points is called "no clear difference"
- The number of jobs that used each rule of the rehearsal
- Version 2 **without rehearsal**, with the same samples
- The error for the jobs not run, version 1 and the plain average
- Version 2 with its normal limit
- `release` with and without `fastapi-16954`, and its accuracy and range separately for samples that contain this job and samples that do not

## Expectations and limits

- **A failure is possible,** most likely on `release`. If one job makes up a large part of the total and is not in the sample, its real answer length stays unknown, and the range may then be too narrow.
- One application, three changes and one list of jobs. This is a first demonstration, not proof for other applications.
- Rehearsal was designed after the ninefold job had been seen, so `release` cannot confirm that it works in general.
- The 1,000 repetitions show how much the choice of the sample matters. They are not 1,000 independent tests.
- PR-Agent sends one request for each job here. Agents and conversations are not tested.
- Running half of a list of 100 jobs is a large share. The [long-list test](long-list-results.md) covers smaller shares.
- Each job is run once on each version. A single run contains chance, which `repeat` measures only in part.
