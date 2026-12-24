# Validation on independent data

This document defines the second test of Foresight. The method and pass criteria were approved before any prediction was graded, and must not be changed.

**Status:** The design was reviewed twice by the `statistics-reviewer`, and its corrections are included. The owner approved the pass criteria on 2026-12-24, before any prediction was graded. They must not be changed.

## Purpose

In the first experiment, the applications, the jobs, the changes and the prediction method were all designed for this project. This test asks whether the same method works on records that other people made for another purpose.

> Can the unchanged predictor, given a sample of 30 jobs, predict the cost of the remaining jobs of agents it was not designed for?

Validation is finished when Foresight either meets the pass criteria or fails under conditions that the report explains clearly. A fail is reported as a fail.

## Data

Two public datasets are used. Their records were made by other people for another purpose, and using them costs nothing.

| | Exgentic Agent LLM Traces v2 | tau2-bench |
|---|---|---|
| **Source** | [Hugging Face](https://huggingface.co/datasets/Exgentic/agent-llm-traces-v2), revision `a6662312` | [GitHub](https://github.com/sierra-research/tau2-bench), commit `9daa383b` |
| **License** | CDLA-Permissive-2.0 | MIT |
| **Applications** | Personal assistant (AppWorld), deep research (BrowseCompPlus), software engineering (SWE-bench) | Customer service: airline, retail, telecom |
| **Changes recorded** | The model, and the structure of the agent | The model; for telecom also the policy and the agent |
| **Runs of each job** | One | Four |
| **Why it is needed** | Different applications and structural changes | Shows how much identical runs differ |

Exgentic also contains the tau2-bench domains. They are not used from there, because its records do not identify the task.

**Matching jobs.** Exgentic gives every run a new number, so jobs are matched by the beginning of the task text (up to 300 characters), ignoring punctuation, spacing and capital letters. For AppWorld, the email address of the person making the request is also used. If a text matches more than one run in either version, that job counts as unmatched, is left out and is reported.

This was checked before approval, without looking at costs. In all eight open Exgentic comparisons, all 100 jobs were matched, with no duplicates and no missing runs.

| Set | Applications | Use |
|---|---|---|
| **Open** | AppWorld, BrowseCompPlus, airline, retail | Tests the current predictor now. May be used to develop a later version afterward |
| **Locked** | SWE-bench, telecom | Must not be graded until a later predictor is finished. Both predictors are then tested on it once |

Before this plan was written, only settings, job identifiers, task texts, the number of runs and messages, and a few single requests were examined. The published descriptions also show average token counts by model, by agent and by benchmark. No costs were compared between versions of the same application. The locked set is therefore not completely unseen.

**Rules for the locked set.** Its pass criteria, and the rule for comparing the two predictors, will be fixed in writing before the later predictor is graded on it. The program refuses to grade the locked set until then. Some of its models and agents also appear in the open set, so it mainly tests new applications. The telecom records in Exgentic are locked as well. The published averages for SWE-bench had been seen, but the choice was based on the kind of application.

## Comparisons

The comparisons follow one rule, set before any result was seen. Each application has one original. Every recorded version that differs from it in **one** way, and shares at least 80 jobs with it (all 50 for airline), is a comparison.

| Application | Jobs | Original | Model changed to | Agent changed to |
|---|---|---|---|---|
| **AppWorld** | 100 | `tool_calling`, Claude Opus 4.5 | DeepSeek V3.2, Kimi K2.5, Gemini 3 Pro | `openai_solo` |
| **BrowseCompPlus** | 100 | `tool_calling`, Claude Opus 4.5 | Gemini 3 Pro, GPT-5.2 | `openai_solo`, `smolagents_code` |
| **Airline** | 50 | GPT-4.1 | Claude 3.7 Sonnet, GPT-4.1 mini, o4-mini | None recorded |
| **Retail** | 114 | GPT-4.1 | Claude 3.7 Sonnet, GPT-4.1 mini, o4-mini | None recorded |

This gives **14 comparisons**: 11 changes of model and 3 changes of agent.

Claude Opus 4.5 with `tool_calling` is the original for Exgentic because the first experiment also used Claude, and `tool_calling` is the plainest of the recorded agents. The choice was made without looking at costs. Three BrowseCompPlus versions differ in one way but are excluded because they share too few jobs with the original: DeepSeek V3.2 (13), Kimi K2.5 (13) and `claude_code` (51).

## Method

1. **Job cost.** Recorded tokens of the agent, at each provider's standard list price. Discounts for repeated text (caching) are ignored, as in the first experiment. The cost of the AI customer is left out. Prices, with their source and date, are listed in this document before grading. Input means all input tokens, including any read from or written to a cache. Output means all billed output tokens, including reasoning. Cost figures stored in the source files are not used. The meaning of each provider's token fields is checked before grading, without comparing costs between versions. If a provider charges a different price above a certain request size, that price is applied to each request separately. Models with open weights are priced at their developer's own list price.
2. **Simple estimate.** The original run's tokens at the changed model's prices. This is weaker than the simple estimate in the first experiment, which also counted new input, because the application itself is not run here.
3. **Predictor.** The version tagged `predictor-v1`, without any change. Each domain is predicted separately, as a customer with one application would use it.
4. **Repetitions.** For each comparison, 1,000 repetitions are made with seed 0. For tau2-bench, one of the four original runs and one of the four changed runs is drawn at random for every job in each repetition, independently of all other jobs. Exgentic has one run of each job, which is always used. The predictor receives only the drawn original run of every job and the drawn changed run of the sampled jobs. It never receives the other runs. Size groups are formed from the drawn original runs. The range uses 2,000 draws. Separate random streams are used for the original runs, the samples, the changed runs and the range. All comparisons in an application therefore use the same original runs and samples.
5. **Actual cost.** The total changed cost of the jobs that were not sampled, using the drawn run for tau2-bench and the only recorded run for Exgentic. This is the cost of running each job once, which is what a customer pays. For tau2-bench, results against the average of the four runs are also reported but do not decide anything.
6. **Sample size.** 30 jobs decide the result. Results for 3, 5, 10 and 20 jobs are also reported, with the measured cost of running each sample, to show the balance between accuracy and expense. With 3 or 5 sampled jobs, the range is reported as an "approximate range", not as a 90% range, because so few jobs cannot show how much jobs differ.
7. **Incomplete records.** Runs that ended early are kept at their recorded cost. If a tau2-bench job does not have four runs in both versions, or a successful request has no token count, or a run has a cost of zero, the comparison cannot be graded. The reason is reported. Failed requests have no token count in the records and are counted as free; their number is reported for each version. Apart from unmatched jobs, no job or run is removed or replaced. Exgentic's publishers removed failed attempts that were repeated successfully, so their cost is missing from the records.
8. **Other methods.** All are given the same number of sampled jobs and graded on the jobs they did not sample.
   - (a) **Simple estimate:** runs nothing. It is graded on the same unseen jobs as Foresight.
   - (b) **Plain random sampling:** a simple random sample, ignoring job size. The prediction is the average changed cost of the sample multiplied by the number of unseen jobs.
   - (c) **Correction without size groups:** the same sample as (b). The prediction is the sample's total changed cost divided by its total simple estimate, multiplied by the total simple estimate of the unseen jobs.
   - (d) **Foresight:** its own sample, chosen by size group.

   The average cost of running each method's sample is also reported, because samples of the same size can differ in cost.

## Pass criteria

The result is decided with 30 sampled jobs and seed 0. Foresight passes if both statements are true:

1. **Accuracy and honest range:** at least 12 of the 14 comparisons each meet **both** conditions:
   - the prediction is within 10% of the actual cost in at least 80% of repetitions;
   - the 90% range contains the actual cost in at least 85% of repetitions.
2. **Improvement:** averaged over the 14 comparisons with equal weight, Foresight's average error is smaller than that of the simple estimate **and** that of plain random sampling.

If any comparison cannot be graded, there is no overall result.

"12 of 14" is a decision rule, not a statistical test, because the comparisons share jobs and originals. It is easier than the first experiment, in which every version had to be accurate. The simple estimate is weak here, so meeting the second criterion alone is little evidence.

**Limits on what a pass may claim.** Results are also shown separately for model changes and agent changes. If fewer than all 3 agent changes meet the first criterion, the report must not claim that Foresight works for agent changes, even if the overall result is a pass. If the average errors of Foresight and plain random sampling differ by less than 0.5 percentage points, the report says that there is no clear difference, whatever the official result.

**This test may be impossible to pass.** If identical runs differ widely in cost, even a perfect method cannot be within 10% often enough, especially for airline, where only 20 jobs remain. The threshold is kept because 10% is what the product should promise.

**Explaining a failure.** If a comparison misses the 10% condition and the perfect-knowledge prediction also misses it, the report says: "Not achievable with this number of unseen jobs, because identical runs differ too much." The comparison still counts as not met. This explanation is used only for tau2-bench. For Exgentic, the report says that chance and real differences between jobs cannot be separated.

**Reported but not used as pass criteria**
- The average error of Foresight and of the simple estimate, and the number of comparisons in which Foresight's was smaller
- **Perfect-knowledge error** (tau2-bench only, because it needs repeated runs): the error of a prediction that already knows the average cost of each unseen job. In every repetition, the four changed runs of each unseen job are averaged and added up, then compared with the same actual cost used to grade Foresight. The average error and the share within 10% are reported. On average, no method can be expected to do clearly better. With only four runs per job, it slightly understates real variation
- The results of every method in step 8 at every sample size
- **Failure cases:** every comparison that misses a condition, with the likely reason
- The width of the 90% range as a share of the actual cost (median and 95th percentile), and how often the actual cost was above or below it
- For tau2-bench, the 16 pairings of whole recorded trials, which show whether runs of the same trial share an effect
- The largest cost ratios of single jobs, which show how uneven each change is
- Runs that ended early
- **Leave-one-out check:** each job is removed in turn from all comparisons of its domain, and the result is judged again. If any removal changes the overall result, it is described as fragile. Seeds 1 and 2 are also reported. Neither check changes the official result

## Stress tests

Situations are created by changing recorded costs of the open set in known ways. They show when Foresight fails, and are not pass criteria. Only the changed costs are altered, for sampled and unseen jobs alike. The original costs and simple estimates stay the same, and the predictor is not told. Randomly affected jobs are chosen again in each repetition, before the sample and independently of it. Numbers of jobs are rounded to the nearest whole number, with halves rounded up and at least one job.

| Situation | How it is created |
|---|---|
| A few jobs become far more expensive | 1%, 5% or 20% of jobs, chosen at random, cost 10 times as much |
| An agent repeats its work | 10% of jobs, chosen at random, cost 3 times as much |
| One kind of user is affected | The 20% of jobs with the highest original cost, or the 20% with the lowest, cost 3 times as much |
| Longer answers | Output tokens are doubled for every job. The extra input this may cause in later requests is not included |

Each situation is applied in two ways: to an unchanged application, where the changed cost otherwise equals the original cost, and to each of the 14 comparisons. The first shows the effect of the situation alone.

**Sampled jobs needed.** This is estimated with simulated lists of 1,000 jobs, drawn with repeats from the recorded jobs. Sample sizes of 10, 20, 30, 50, 100, 200 and 300 are tried. The report gives the smallest that meets the accuracy condition, or "more than 300". These figures are approximate, because the simulated jobs are copies of at most 114 real ones.

## Limits

- All the applications are agents. No public data was found with costs before and after a change for a retrieval (RAG) system, a document pipeline or an application that combines models. These require new paid runs.
- There are no small prompt changes in the open set. Changing the whole agent is a much larger change than most pull requests.
- The same jobs and original appear in several comparisons, so the 14 results are not independent.
- The tasks come from benchmarks, not from real users, and the customers in tau2-bench are played by AI.
- With one run of each job, Exgentic cannot show how much of an error is caused by chance.
- The predictor is tested, but running a changed application is not.
- A sample of 30 is 60% of the airline jobs, and 26% to 30% of the others. The airline result depends on only 20 remaining jobs.
- The 1,000 repetitions reuse the same jobs and runs. They show how much the result depends on which jobs and runs are drawn, not how accurate Foresight would be on other jobs. A share within about 5 points of a threshold is inconclusive.
- Costs are at list price without caching. Actual bills would differ.
