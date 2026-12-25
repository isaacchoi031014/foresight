# Three-application experiment: protocol for gptme and PaperQA

The fifth test covers three external applications. [pr-agent-test.md](pr-agent-test.md) defines the test of PR-Agent. This document adds two agents, whose model decides how many requests a job needs.

| | |
|---|---|
| **Status** | Complete: [not passed](three-apps-results.md). Written on 2026-12-25 and revised after a statistical review, before any cost was measured. Later additions are marked |
| **Criteria** | The thresholds of [pr-agent-test.md](pr-agent-test.md#pass-criteria), unchanged, applied to the three versions and two changes of each application, as described under [Reduced plan](#reduced-plan). Decided by the owner on 2026-12-25 |
| **Predictor** | Version 2, Git tag `predictor-v2`, unchanged |

Everything in pr-agent-test.md applies, except where this document says otherwise.

## Applications

| | gptme | PaperQA |
|---|---|---|
| **What it does** | A coding agent that reads and edits files and runs tests | An agent that searches papers, gathers evidence and answers a question |
| **License** | MIT | Apache 2.0 |
| **Requests per job** | About 6 in free runs with scripted answers | About 13 in free runs with scripted answers |
| **Jobs** | The first 100 Exercism Python practice exercises by name, without deprecated ones | One question on each of the first 100 papers of the QASPER development set by identifier, with the next two papers as distractors |
| **Versions** | `original`, `release`, `model` and `repeat`. The commits are listed in the configuration files in `apps/` | Same |

All versions use Claude Sonnet 5.5, except `model`, which uses Claude Opus 5.5.

## Reduced plan

On 2026-12-25, before any cost was measured, the owner asked for a smaller experiment. For all three applications:

- **60 jobs** on each version, of which the predictor may run 30. For PR-Agent, these are ranks 1 to 6 of each repository. For the agents, they are the first 60 in a random order with seed 0.
- **One real code change and one change of model.** The code change is `prompt` for PR-Agent, and `release` for gptme and PaperQA, which covers more changes than their single prompt commits. For PR-Agent, `release` is left out: it sends nearly the same requests as `prompt`, and the one job in which it differs strongly, `fastapi-16954`, is not among the 60.
- **`repeat` on 30 jobs,** drawn at random with seed 1.

Criteria 2 and 3 must be met by both changes of an application. Criterion 1 applies to its three versions, and criterion 4 is averaged over its two changes.

**What is lost:** the test of rare, very expensive jobs, and the comparison of several real changes within one application.

## Differences from the PR-Agent test

1. **No rehearsal.** The number of requests changes between identical runs, so requests cannot be paired with those of a rehearsal. The simple estimate is the original's tokens at the new model's price, for every job. This was decided before any cost was seen. In criterion 4, this estimate replaces the one with rehearsal. It ignores known growth of the prompt, so a pass shows improvement only over assuming unchanged tokens.
2. **Prompt caching.** gptme uses it. Writing to the cache costs 1.25 times the input price, or 2 times for one hour. Reading costs 0.05 times. Cached text can be shared between jobs, so a job's bill depends on which job ran shortly before. To remove this effect, cache reads in the **first request** of each job are priced as cache writes, as if each job ran alone. This applies to every version and to the simple estimate. The spending guard uses the billed cost, which is also reported.
3. **`repeat`** covers 30 jobs. It shows how much the total cost of the same version changes by chance. It is reported as a further comparison and does not decide the result.
4. **Limits.** A single answer is limited to 8,000 tokens in PaperQA and 16,000 in gptme. Applications keep their own step limits, including ones that depend on the model. They are listed in the configuration files. The gateway also ends any job after 50 requests. A job ended by a step, request or time limit counts at its full cost and is not repeated, if every request sent to the provider was answered. Otherwise, expensive jobs would be left out.
5. **Confinement.** gptme runs commands written by the model. Each job is confined to its own folder, without internet access and without access to the owner's files. A job that cannot be confined is not run.
6. **No job must count.** The special rule for `fastapi-16954` does not apply, because that job is not in the list of 60.
7. **Quality is not judged.** Whether an exercise is solved or an answer is correct does not affect the result. The share of solved exercises is reported for gptme.

## Size and spending

These rules replace the sizing and budget rules of pr-agent-test.md.

1. **Cost check.** Five randomly drawn jobs of the 60 of each application are run on `original` only, for at most $3 in total.
   No setting may be changed after the cost check.
2. **Estimate.** For an agent, it is the mean cost of its check jobs that count, times 60 for each version, doubled for `model`, plus the same mean times 30 for `repeat`. PR-Agent keeps its own formula, without the 25%, and also includes `repeat`.
3. **Limit.** The main run may cost at most twice the estimate, and never more than what remains of the project's total limit of **$75**. $33.41 had been spent before this experiment. The limit is not raised during the run.
4. **Start.** The run starts if 1.5 times the estimate fits what remains. If it does not, the experiment is made smaller in this order, until it fits:
   - a. `repeat` is left out for all three
   - b. the factor of 1.5 is lowered to 1.25
   - c. the agent with the higher estimated cost is left out. The experiment is then incomplete and cannot pass as a whole, but the other two applications are graded

   If it still does not fit, nothing is run. The choice depends only on the costs of `original`, so it cannot favor a result.
5. **Order.** The applications run in the order PR-Agent, PaperQA, gptme. Jobs run in blocks of 10, in a random order with seed 0 for the agents and by rank for PR-Agent. Each block is run on all versions, and the version that starts changes from block to block. Changes in the provider's service over time then affect all versions alike. `repeat` runs last, so it also contains effects of time.
6. **During the run,** the program shows only counts, time and total spending.
7. **If the limit is reached,** an application whose 60 jobs are not complete on all versions has no result.
8. **Fixed in advance.** Commits, settings, job lists, time limits and the grader are committed to Git before the cost check.

### Outcome of the cost check and one addition

The cost check ran on 2026-12-25. All 15 jobs counted, without application errors, and cost $0.77.

| | Mean cost of a job on `original` |
|---|---|
| PR-Agent | $0.034 |
| PaperQA | $0.091 |
| gptme | $0.029 |

By rule 4, `repeat` is left out, the factor is 1.25, and PaperQA is left out as the costlier agent. The estimate for PR-Agent and gptme is $16.41.

**Addition made after the cost check.** The owner wants all three applications tested. PR-Agent and gptme are therefore run first. When both are complete, PaperQA is run on the same terms as planned if the remaining money is at least 1.1 times its estimate of $21.88 (240 times the mean cost of its check jobs). All applications that are complete are graded together, once. If PaperQA is completed, the experiment is complete and its overall rule applies.

When this rule was added, only costs of `original` in the cost check had been seen. No changed version had been run, and no prediction had been made. The pass criteria are unchanged. The smaller factor means a higher risk that the limit ends the PaperQA run early. It then has no result.

**Interim report.** During the run, the owner asked to see the results of PR-Agent and gptme before those of PaperQA. They are graded with the unchanged grader after the PaperQA run has started. Its versions, jobs, settings and limit are then already fixed, so the interim results cannot influence it. If the PaperQA run is interrupted, it may only be resumed with the same plan. The official result remains the joint grading of all applications. This was written before any prediction was graded.

Without `repeat`, normal variation is not measured. The report can therefore not say whether the effect of a code change is larger than chance.

## Result of the experiment

- Each application passes or fails on its own four criteria.
- The experiment as a whole passes only if all three applications pass.
- **Connection and accuracy are separate claims.** That Foresight can run a complex external application is supported by criterion 1 alone. That it predicts costs well needs criteria 2 to 4.
- An application without a result means that the experiment is not passed. Finished applications are still reported.
- Application errors are reported for each version. If they affect more than 5% of the jobs in any version, no claim about connection is made for that application. This does not change whether it passes. The report states both.
- A pass supports only these applications, changes and job lists, with 30 of 60 jobs measured. A failure is reported by criterion, without a new grading.
- All three are graded together, once, after the last run has ended.

## Expectations and limits

- **A failure is possible.** The cost of an agent's job can differ widely between identical runs, and the predictor sees each job once.
- **Chance** is defined as 2 × √N × the standard deviation of the differences per job between `original` and `repeat`, where N is the number of jobs that count in the comparison of the code change. If the total effect of the code change is smaller, the report says that it cannot be separated from chance. This does not change the result.
- Three applications are not a random selection. They were chosen because they can run on a laptop, are widely used or actively developed, and have documented changes.
- Exercism exercises are small tasks that the model may know from training. Real coding tasks are longer and vary more.
- PaperQA was given settings that differ from its defaults: keyword search instead of embeddings, no metadata lookup, and less evidence for each question. It normally forces the model to call a tool, which current Claude models reject. Instead, one sentence in the agent's instructions asks for a tool call in every turn, equally in all versions. If the model still answers with text, the job may fail.
