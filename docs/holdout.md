# Holdout test: protocol

This document defines the third test of Foresight, on data that was reserved while version 2 was developed.

| | |
|---|---|
| **Status** | Graded once, 2026-12-24 |
| **Outcome** | Passed. See the [results](holdout-results.md) |
| **Predictor** | Version 2, Git tag `predictor-v2` |
| **Criteria** | Approved before any cost or error of the holdout data was calculated. They must not be changed |

## Purpose

Version 2 was developed on the open data, so its results there are optimistic. This test measures it once on data that was not used to develop it. If version 2 is changed because of the result, this data can no longer serve as a holdout for it.

## Data

The holdout is the locked set of [phase2.md](phase2.md): SWE-bench (Exgentic) and telecom (tau2-bench). AppWorld and BrowseCompPlus are also part of Exgentic, but were used to develop version 2.

Before the criteria were fixed, only settings, job counts and the quality of the token records were checked. No token amounts, costs or errors were shown. The published average token counts for SWE-bench had been seen earlier.

The comparisons follow the rule of phase2.md: one original for each application, and every version that differs from it in one way, has measured token usage and shares at least 80 jobs with it.

| Application | Original | Changed version | Kind | Shared jobs |
|---|---|---|---|---|
| **SWE-bench** | `tool_calling`, DeepSeek V3.2 | Kimi K2.5 | Model | 98 |
| | | `openai_solo` | Agent | 100 |
| | | `smolagents_code` | Agent | 100 |
| **Telecom** | GPT-4.1, `default` | Claude 3.7 Sonnet | Model | 114 |
| | | GPT-4.1 mini | Model | 114 |
| | | o4-mini | Model | 114 |
| | | `telecom-workflow` policy | Policy | 114 |
| | | `op` agent, which is given a plan | Agent | 114 |

**Left out**
- `claude_code` with DeepSeek V3.2: 8 requests have no response number, so their token counts may be estimates.
- Versions of SWE-bench with Claude, Gemini or GPT-5.2 and the `tool_calling`, `openai_solo` or `smolagents_code` agent, for the same reason.
- The `no-user` versions of telecom: they change both the agent and the simulated customer.
- Versions that differ from the original in more than one way.

**Choice of the original for SWE-bench.** DeepSeek V3.2 is used because it was the original for BrowseCompPlus and has all 100 jobs. Kimi K2.5 was also possible: it has measured usage, and would have given four comparisons with 92 to 98 shared jobs. The choice was made without seeing costs.

**Matching.** SWE-bench jobs are matched by the start of the task text, as in the importer. Kimi K2.5 has 98 recorded sessions instead of 100, so 2 jobs are left out. The reason they are missing is not known. In all five telecom comparisons, the simulated customer is the same.

**Known extra differences.** GPT-4.1 mini was recorded with another version of the test program, and o4-mini used high reasoning effort, as in phase2.md.

**The `op` agent** is handed a plan for each job. A real application would not have one.

**Known difficulty.** In SWE-bench, 62 of 100 sessions of `openai_solo` ended early. They are kept at their recorded cost.

## Method

1. Costs, prices, simple estimates and incomplete records follow phase2.md. Every telecom job has four recorded runs of each version. Each repetition draws one at random for every job. SWE-bench jobs have one run.
2. Version 2 uses its final rules ([predictor-v2.md](predictor-v2.md)) with a limit of **75 jobs**. Without this limit, it could run 100 of the 114 telecom jobs, and little would be left to predict.
3. There are 1,000 repetitions, and seed 0 decides. Seeds 1 and 2 are reported.
4. The **whole-list error** is the difference between the predicted and actual cost of all jobs, divided by the actual cost of all jobs. The prediction is the measured cost of the jobs run plus the predicted cost of the others.
5. The following details are fixed:
   - The actual cost is the sum of the drawn changed run of every job, including the jobs that were sampled.
   - Every method uses the same sampled jobs. For each seed, comparisons of one application share the same sampling order if they have the same jobs. SWE-bench with Kimi K2.5 has 98 jobs instead of 100, so its order differs. The `telecom-workflow` records are treated as the application telecom.
   - The simple estimate in criterion 4 is the measured cost of the jobs run plus the uncorrected simple estimates of the others.
   - Errors are absolute values, averaged over all repetitions, whether or not success was reported.
   - The range is the one at the last step, for the jobs not run. A missing range counts as not containing the actual cost.
   - Exactly 10% and exactly 85% count as met. "More than half" means at least 501 of 1,000. Without any success report, criterion 1 is not met.
   - No limit in money is used. If version 2 stops for a reason other than the target, the job limit or the end of the list, the program stops with an error.
6. Version 2 "reports success" when it states that the target was reached.

## Pass criteria

Version 2 passes if all four statements are true.

| | Criterion |
|---|---|
| **1. Reliable reports** | Of all repetitions, over the 8 comparisons, in which version 2 reports success, at least 85% have a whole-list error of at most 10% |
| **2. Honest range** | In at least 7 of 8 comparisons, the 90% range contains the actual cost in at least 85% of repetitions |
| **3. Usefulness** | In at least 4 of 8 comparisons, version 2 reports success in more than half of the repetitions |
| **4. Improvement** | Averaged over the 8 comparisons with equal weight, the whole-list error of version 2 is smaller than that of the simple estimate, which uses the same measured costs for the jobs run |

If any comparison cannot be graded, there is no overall result and no cost or error is shown.

**Job counts.** If the number of shared jobs differs from the table above, the program stops before showing any cost.

**If something goes wrong.** The result is saved before it is shown. If a program error is found afterward, only that error is corrected and both results are published. If a comparison cannot be graded, a new list must be approved while the costs are still unseen.

**Before grading,** the code of version 2, the grader and the list of comparisons are reviewed, committed and given the Git tag `predictor-v2`. The whole program is first tested on the open data.

## Limits on claims

These rules do not change the result, but limit what the report may say.
- **The stopping rule** is supported only if predictions reported as successful were at least 5 percentage points more often within 10% than the others, measured in two ways: over all comparisons together, and within each comparison. The second is the average difference over the comparisons that had both outcomes, weighted by their number of success reports. If no comparison had both, the report says that this could not be tested. The first figure alone can mislead, because easy applications report success more often. The limit of 5 points was chosen before grading.
- A method that always runs 75 jobs and always reports success might also pass criteria 1 and 3.
- **Each comparison** in which fewer than 85% of the success reports were right is named. Its success reports must not be called reliable. Criterion 1 combines all reports, so it could hide such a case.
- **Usefulness** must not be claimed for an application in which no comparison meets the condition of criterion 3. Telecom alone could meet this criterion.
- A share within 5 points of a threshold is called inconclusive.

## Also reported

These figures do not change the result.
- The share within 10% for repetitions with a success report, for those without one, and for a method that always runs 75 jobs
- For each comparison: jobs run, share of the total cost that was measured, whole-list error, share within 10%, share of success reports and how many were right
- **The error for the jobs not run only,** because the whole-list error includes measured costs and is therefore easier
- The same figures with a fixed 30 and 50 jobs
- Version 1, given the same sampled jobs as version 2, and at a fixed 30 jobs. The two versions are compared by their average whole-list error, with the same limit of 0.5 points for a clear difference. This comparison does not affect the result
- **The plain average:** the average cost of the jobs run, multiplied by the number of jobs not run. If its average error differs from that of version 2 by less than 0.5 percentage points, the report says that there is no clear difference
- The width of the range, and how often the actual cost was above or below it
- Results for each application, and for model, agent and policy changes separately
- A leave-one-out check is not made

## Results on the open data before grading

The same program was run on the 14 open comparisons with seed 0. This is not a holdout, because version 2 was developed on this data.

| Figure | Open data |
|---|---|
| Success reports that were right | 97% |
| Comparisons with an honest range | 14 of 14 |
| Comparisons with success in more than half of the repetitions | 6 of 14 |
| Average whole-list error: version 2 / simple estimate | 4.4% / 13.9% |
| Average whole-list error: version 1 / plain average, same jobs | 4.5% / 4.4% (no clear difference) |
| Within 10% with a success report / without one / always 75 jobs | 97% / 85% / 94% |

**Within a comparison, a success report was not a sign of a better prediction.** Six comparisons had both outcomes:

| Comparison | Within 10%, with success | Within 10%, without success |
|---|---|---|
| AppWorld, DeepSeek V3.2 | 94% of 513 | 99% of 487 |
| AppWorld, Kimi K2.5 | 58% of 19 | 90% of 981 |
| AppWorld, `openai_solo` | 96% of 464 | 98% of 536 |
| Airline, Claude 3.7 Sonnet | 74% of 162 | 86% of 838 |
| Airline, GPT-4.1 mini | 90% of 258 | 90% of 742 |
| Airline, o4-mini | 83% of 103 | 82% of 897 |

The weighted average difference is about -4 points. A likely reason is that samples that miss expensive jobs look both cheap and even.

Success reports were unreliable (less than 85% right) for AppWorld Kimi K2.5, airline Claude 3.7 Sonnet and airline o4-mini.

## Expectations and limits

- **A failure is possible.** With these rules, 6 of the 11 open comparisons with at least 100 jobs met the usefulness condition.
- **On the open data, the plain average was about as accurate as version 2** with the same number of jobs. A pass would not show that the formula is better.
- **Only short lists are tested.** Up to about three quarters of the jobs are run. The test says nothing direct about lists of 1,000 jobs.
- **"Usefulness" only means that success is reported often.** Success needs 50 to 75 of about 100 jobs, so at most about half of the jobs are saved.
- **Version 2 cannot adapt for telecom.** With 114 jobs, success needs at least 57, and the limit is 75. It therefore always runs exactly 75 jobs there.
- **Criterion 4 is easy,** because the simple estimate was poor on the open data.
- The criteria were chosen with the open results in mind.
- The comparisons share two originals and their jobs, and the 1,000 repetitions reuse them. The evidence is closer to two applications than to 8 independent tests.
- Some models and agents also appear in the open data. The test mainly concerns new applications.
