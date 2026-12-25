# First experiment

This document contains the protocol and results of the first experiment, which tested version 1 of the predictor on purpose-built applications. For the later tests, see the [evaluation summary](evaluation.md).

| | |
|---|---|
| **Status** | Complete, 2026-12-23 |
| **Outcome** | [Passed](#full-experiment), under an improvement criterion that was [relaxed before grading](#pass-criteria) |
| **Average error** | 1.44%, against 11.13% for the simple estimate |
| **API cost** | $33.4139, including live checks and pilot |

The pass criteria were set before any prediction was graded and must not be changed.

## Test application

| Type | Task | Input source |
|---|---|---|
| **Single-turn** | Answer a question about a document | Public documents |
| **Pipeline** | Analyze a document, extract facts and write a short report | The same public documents |
| **Chatbot** | Handle customer support conversations | Customers played by AI |
| **Agent** | Complete tasks using simulated tools | Tasks written for the available tools |

The pipeline makes three separate requests: it writes notes on the document, lists facts from the notes, and writes a report from the facts for a specific reader. Only the first request includes the document, so a change in one step's output affects the cost of the next.

In the chatbot, an AI plays each customer once while talking to the original application. The same customer messages are then sent to every version. The cost of the AI customer counts toward the spending limit but not toward the cost of a job.

In the agent, a shop employee gives one task, such as canceling an order. The model chooses which tools to use, and the application runs them in a simulated shop with 18 products, 14 customers and 35 orders. The shop returns to the same starting state before every run, and its date is fixed at 2026-12-15. The tools enforce the shop's rules, so some tasks should end with a refusal.

The experiment uses 100 jobs, 25 of each type. Each type includes many small jobs and a few very large ones. This mix is an assumption about real traffic. The documents are 25 US Federal Register publications from November and December 2026: 15 small, 6 medium and 4 large. They were selected at random, except that two politically contested documents were replaced. US government works are generally in the public domain. Sources are listed in [sources.json](../src/test_app/documents/sources.json).

The AI-played customers are used only while recording the original conversations. Their messages are then reused in every replay.

## Changes tested

The original application uses Claude Sonnet 5.5. Five versions each contain one change, which shows how well Foresight handles each kind of change. The last version combines several changes, as a typical pull request does. Every version covers all four application types.

| Version | Change | What it tests |
|---|---|---|
| **original** | None | The starting point |
| **sonnet-5-6** | Model changed to Claude Sonnet 5.6 | A newer model at the same price |
| **opus-5-6** | Model changed to Claude Opus 5.6 | A model at twice the price |
| **long-instructions** | A long set of instructions added to the prompt | More input |
| **detailed-answers** | The prompt asks for more detailed answers | More output |
| **answer-check** | The code adds a step in which the model checks its answer | An additional request |
| **combined-change** | Claude Sonnet 5.6, the long instructions and the checking step together | A realistic pull request with model, prompt and code changes |

The cost of **combined-change** is predicted by running that complete version. It is not calculated by adding the results of the individual changes, because changes can affect one another. For example, longer instructions are paid for twice when a checking step is added.

| Model | Input price | Output price |
|---|---|---|
| Claude Sonnet 5.5 and 5.6 | $2 | $10 |
| Claude Opus 5.6 | $4 | $20 |

Prices are per million tokens. They were confirmed against [Anthropic's price list](https://platform.claude.com/docs/en/about-claude/pricing) on 2026-12-23 and must be confirmed again before any later paid run.

A **no-change control** is also included. Foresight must predict a change of $0 without making any paid calls.

When a changed version sends exactly the same request as the original, the saved answer is reused. For example, **answer-check** reuses all of the original answers and pays only for the additional step. In the pipeline, this means that three of its four answers are reused. In the chatbot, only the first reply is reused, because later replies follow a different conversation. In the agent, every response before the checking step is reused. Reused answers still count toward the job's cost.

Reuse saves money but makes **answer-check** easier to predict than the other changes, because the cost of the reused answers is already known. In real use, those answers would be generated again and could vary. The error on the cost change must therefore be shown next to its result.

## Simple estimate

Foresight is compared with a method that needs no paid calls:

1. Build the changed version's requests using the recorded answers.
2. Count their input tokens with Anthropic's free counting service.
3. Assume that each answer keeps its recorded length, measured in billed output tokens. This includes any reasoning. An added step is assumed to produce an answer as long as the recorded final answer.
4. Apply the prices of the model used.

In the chatbot, where a check follows every reply, each check is assumed to be as long as the recorded reply it checks.

Recorded reasoning is accepted only in the conversation that produced it, so it cannot be counted together with changed instructions. It is removed before counting, and its size, measured separately under the original instructions, is added back. Otherwise the simple estimate would be too low, which would favor Foresight.

This is a stronger comparison than the price ratio, which would always predict no change when only the prompt or code is edited.

## Prediction method

Foresight predicts the cost of a changed version as follows:

1. Calculate the simple estimate for every job.
2. For each application type, sort the jobs by original cost. The cheapest 60% are small, the next 25% are medium and the rest are large.
3. Select the sample at random. Each group receives places in proportion to its number of jobs, and at least one.
4. Run the selected jobs on the changed version.
5. For each application type, divide the actual cost of the sample by its simple estimate, weighting each group by its share of the jobs that remain to be predicted. This is the **correction**. For example, a correction of 1.16 means that the jobs cost 16% more than estimated.
6. Multiply the simple estimates of the remaining jobs by the correction, and add the application types together.

The prediction includes a 90% range. It is found by measuring how far each sampled job was from the corrected estimate, then repeatedly applying randomly chosen differences of that size to both the correction and the remaining jobs (a method called bootstrapping). The range is intended to contain the actual cost 90% of the time, but small samples make it somewhat too narrow. In simulations with assumed variation, the range for all four application types together did so about 85% of the time with 3 jobs per type and 89% with 10. For a single application type, it did so about 75% of the time with 3 jobs and 84% to 87% with 10. If one type makes up most of the cost, the result will be closer to the figures for a single type.

If a change leaves every request of an application type the same, its predicted change is $0 and no jobs are run.

Jobs that failed or stopped early are included at their actual cost, and their number is reported.

This method was reviewed for statistical soundness and fixed on 2026-12-23, before the pilot. The pilot may change the number of jobs, the number of repeats and the output limit, but not the method. See [decision 7](decisions.md#7-correct-a-simple-estimate-with-a-sample).

## Pass criteria

Foresight must meet **both** criteria:

1. **Accuracy:** for **each** changed version, including **combined-change**, the predicted total cost is within 10% of the actual total in at least 80% of random samples.
2. **Improvement:**
   - Averaged over the six changed versions, with equal weight, Foresight's average error is smaller than the simple estimate's.
   - In **no** version is Foresight's average error more than 2 percentage points larger than the simple estimate's.

If any of the six versions cannot be graded, the experiment has no overall result.

The **average error** of a version is the average, over the random samples with 10 jobs per type, of the absolute difference between the predicted and actual cost of the unseen jobs, divided by their actual cost. All application types are added together. An equal average over the six versions does not pass. An error exactly 2 points larger in one version does.

The 80% threshold was confirmed on 2026-12-23, before the pilot.

The criteria were extended from model switches to all changes on 2026-12-23, before any paid run. See [decision 2](decisions.md#2-measure-the-changed-application). The second criterion originally had to be met by each version separately. It was relaxed on 2026-12-23, after the live checks but before any prediction had been graded. See [decision 11](decisions.md#11-judge-improvement-on-average).

## Grading method

1. Divide jobs into small, medium and large groups.
2. Select up to 10 jobs per application type at random across these groups.
3. Weight each group by its share of the jobs that were not selected.
4. Predict the total cost of the jobs that were **not** selected.
5. Compare Foresight and the simple estimate with the actual cost of those same jobs.
6. Repeat with 1,000 random samples, using saved results at no additional cost. The result is decided with random seed 0, so other samples cannot be tried to obtain a better one.

Results for samples of 3, 5 and 15 jobs per type will also be reported, but only the 10-job result determines whether Foresight passes. A sample size is graded only if at least 5 jobs of every type remain unseen, except for types whose requests did not change, which need no sample. The deciding test therefore needs at least 15 jobs per type.

**How to read the results**
- The 1,000 samples reuse the same jobs. They show how much the result depends on which jobs are selected, not how accurate Foresight would be on other jobs or applications. A result close to 80% is inconclusive.
- If the simple estimate is already accurate, Foresight may have a larger error than the simple estimate even when it works as intended, because a small sample adds some error of its own. The second criterion allows for this in individual versions, but not on average. A narrow pass may also be due to chance. One version with a very poor simple estimate can also raise the average enough for Foresight to pass while losing in most other versions, so the results of all six versions must be read together.
- Results for different sample sizes are graded on different numbers of unseen jobs, so they are not directly comparable.
- Each actual cost normally comes from one run, so it includes some random variation that no method can predict.

**Reported but not used as pass criteria**
- Error in the predicted cost change
- How far, and in which direction, the simple estimate is wrong on average, and how often it is within 10%
- How often the actual cost falls within the predicted range
- Results for each application type
- Number of jobs flagged for drift

## Common settings

These settings were chosen for consistency. They were confirmed on 2026-12-23, before the pilot:

- All versions use the same effort level, starting with low. Effort controls how much a model reasons before answering, and this reasoning is charged as output.
- Prompt caching is disabled because its discount depends on timing.
- AI-played customers use Claude Sonnet 5.5.
- Failed, refused and incomplete jobs keep their actual cost and are flagged.
- If an attempt fails without a known cost and is then repeated, the job is flagged. Only the successful attempt counts toward the job's cost, while the full amount held for the failed attempt counts toward the spending limit.
- Each answer is limited to 4,000 output tokens, including reasoning. Longer answers are cut off and flagged. If this happens often in the pilot, the limit will be raised for every version.
- The pipeline stops if a step does not finish normally or has no text, and the job is flagged. Its cost includes only the steps that were run.
- A chatbot conversation that stops early is flagged as incomplete.
- An agent job may send at most 20 requests, including the checking step. A job that reaches this limit before finishing is flagged as incomplete.
- The agent may use tools again during the checking step.
- **Drift** in the chatbot is flagged when the original reply asks a question and the new reply does not, or the reverse. This is only a rough sign that the next recorded customer message may not fit. It does not affect the pass criteria.
- If a request from the AI customer fails and is repeated, the job is not flagged, because the customer is not part of the job's cost.
- The checking step is skipped if the answer before it is cut off, refused or empty. A job that ends with an empty answer is flagged as incomplete.

## Results

### Full experiment
Completed on 2026-12-23 with the standard service. All 100 jobs were completed on all seven versions, and none were flagged. The experiment cost $31.5507, which brings total spending to $33.4139 of the $35 limit.

**Overall result: PASS.** Both criteria were met. The result was decided with random seed 0 and 10 sampled jobs per application type.

| Version | Actual cost compared with the original | Within 10% | Foresight's average error | Simple estimate's average error | Original, stricter rule |
|---|---|---|---|---|---|
| sonnet-5-6 | 1.06× | 100% | 1.35% | 6.14% | Would pass |
| opus-5-6 | 2.02× | 100% | 1.19% | 1.19% | Would fail |
| long-instructions | 1.22× | 100% | 1.33% | 6.29% | Would pass |
| detailed-answers | 1.54× | 100% | 2.28% | 34.73% | Would pass |
| answer-check | 1.68× | 100% | 0.78% | 4.70% | Would pass |
| combined-change | 2.11× | 100% | 1.70% | 13.74% | Would pass |
| **Average** | | | **1.44%** | **11.13%** | |

- **The rule used is easier than the original one.** The original rule required a smaller error in every version. Under that rule the experiment would have failed, because Foresight was very slightly worse than the simple estimate for **opus-5-6**.
- **The advantage depends on the change.** The simple estimate was within 10% in every sample for four of the six versions. Foresight was clearly more useful for **detailed-answers** and **combined-change**, where answers became longer. The simple estimate cannot foresee longer answers.
- The simple estimate was too low on average in all six versions.
- The no-change control predicted a change of exactly $0.
- Removing any single job did not change the result. Repeating the grading with random seeds 1 and 2 also gave a pass. These repeats were made only to check stability.

**Results for each application type.** The table shows Foresight's average error with 10 sampled jobs and, in brackets, the share of samples within 10%. These results are not pass criteria.

| Version | Single-turn | Pipeline | Chatbot | Agent |
|---|---|---|---|---|
| sonnet-5-6 | 1.5% (100%) | 2.2% (100%) | 2.3% (100%) | 4.6% (94%) |
| opus-5-6 | 1.1% (100%) | 2.1% (100%) | 2.3% (100%) | 3.9% (99%) |
| long-instructions | 1.3% (100%) | 2.8% (100%) | 2.8% (100%) | 2.2% (100%) |
| detailed-answers | 4.2% (94%) | 3.8% (98%) | 5.4% (85%) | 2.8% (100%) |
| answer-check | 1.5% (100%) | 0.5% (100%) | 2.5% (100%) | 0.8% (100%) |
| combined-change | 2.2% (100%) | 3.1% (100%) | 3.3% (99%) | 5.3% (88%) |

- Errors are larger for one application type than for all four together, because errors in different types partly cancel out. A customer with a single application should expect the larger figures.
- With only 3 sampled jobs per type, Foresight's average error for all types together was between 0.95% and 3.09%.
- With 10 sampled jobs per type, the actual cost was inside the 90% range in 91% to 99% of samples. The ranges are therefore somewhat wider than necessary. With 3 jobs per type, the figure was 84% to 98%.
- Possible drift was reported for 1 to 14 of the 25 chatbot jobs, depending on the version.

**Limits of this result.** The applications and jobs were designed for this experiment. Ten of every 25 jobs were sampled, which is a much larger share than a real customer would want to run. The result shows that the method works here. It does not show how accurate Foresight would be on real applications.

### Simulation of uneven changes
Calculated on 2026-12-23, after the full experiment, at no cost. It is not part of the pass criteria. It uses the predictor on 1,000 artificial jobs of one application type, repeated 300 times for each row. Job sizes are based on the experiment.

| Assumed change | Jobs sampled | Within 10% | Actual cost inside the 90% range |
|---|---|---|---|
| As uneven as **detailed-answers** in the chatbot | 10 | 95% | 88% |
| As uneven as **detailed-answers** in the chatbot | 50 | 100% | 92% |
| 5% of jobs cost 3 times as much | 10 | 64% | 50% |
| 5% of jobs cost 3 times as much | 50 | 89% | 86% |
| 20% of jobs cost 3 times as much | 50 | 69% | 87% |
| 20% of jobs cost 3 times as much | 100 | 84% | 90% |
| 1% of jobs cost 10 times as much | 50 | 63% | 36% |
| 1% of jobs cost 10 times as much | 200 | 83% | 79% |

- When a change affects jobs evenly, a small sample is enough, even from a large number of jobs.
- When a few jobs become much more expensive, a small sample may contain none of them. The prediction is then too low, and the range does not show the risk. This is the main known weakness of the method.

### Run log

| Date | Purpose | Models | Jobs | Cost | Outcome |
|---|---|---|---|---|---|
| 2026-12-23 | Single-turn live check | Sonnet 5.5, Sonnet 5.6 | 1 job on 3 versions | $0.0471 | Completed; no flags |
| 2026-12-23 | Pipeline live check | Sonnet 5.5, Sonnet 5.6 | 1 job on 2 versions | $0.1087 | Completed; no flags |
| 2026-12-23 | Pipeline rerun | Sonnet 5.5, Sonnet 5.6 | 1 job on 2 versions | $0.1110 | Completed; no flags |
| 2026-12-23 | Chatbot live check | Sonnet 5.5, Sonnet 5.6 | 1 job on 2 versions | $0.1316 | Completed; possible drift in 2 of 4 replies |
| 2026-12-23 | Agent live check | Sonnet 5.5, Sonnet 5.6 | 2 jobs on 2 versions | $0.1507 | Completed; no flags |
| 2026-12-23 | Pilot | Sonnet 5.5, Sonnet 5.6, Opus 5.6 | 10 jobs three times on the original; 4 jobs on 6 versions | $1.3140 | Completed; no flags. Some answers came from the live checks |
| 2026-12-23 | Full experiment | Sonnet 5.5, Sonnet 5.6, Opus 5.6 | 100 jobs on 7 versions | $31.5507 | Completed; no flags. Overall result: PASS. Some answers came from earlier runs |
| 2026-12-25 | Three applications: cost check | Sonnet 5.5 | 5 jobs of each application on the original | $0.7686 | Completed; all 15 jobs count |
| 2026-12-25 | Three applications: PR-Agent and gptme | Sonnet 5.5, Opus 5.5 | 60 jobs on 3 versions of each | $11.2941 | Completed; 360 of 360 count; 1 application error. Some jobs came from the cost check |
| 2026-12-25 | Three applications: PaperQA | Sonnet 5.5, Opus 5.5 | 60 jobs on 3 versions | $22.1540 | Completed; 180 of 180 count. Some jobs came from the cost check. Overall result of the three: [NOT PASSED](three-apps-results.md) |

## Appendix: preliminary runs

These runs confirmed that the system worked with the real API and measured normal variation. They were not used to judge accuracy.

### Single-turn live check
Completed on 2026-12-23. One job, **single-01**, was run on three versions at low effort. Its purpose was to confirm that the system works with the real API, not to measure accuracy.

| Version | Requests used | Input tokens | Output tokens | Job cost | New spending |
|---|---|---|---|---|---|
| original | 1 | 3,908 | 191 | $0.0097 | $0.0097 |
| answer-check | 2 | 8,035 | 394 | $0.0200 | $0.0103 |
| combined-change | 2 | 9,954 | 722 | $0.0271 | $0.0271 |

- All four requests were completed, and none were flagged.
- The free token counts matched the billed input for all four requests.
- The saved first answer was reused by **answer-check**, and a repeated run cost $0.
- These results come from one short document and must not be used to judge accuracy.

### Pipeline live check
Completed on 2026-12-23. One job, **pipeline-01**, was run on two versions at low effort. It uses the same document as **single-01**.

| Version | Requests | Input tokens | Output tokens | Job cost |
|---|---|---|---|---|
| original | 3 | 6,153 | 3,084 | $0.0431 |
| combined-change | 4 | 11,366 | 4,290 | $0.0656 |

- All seven requests were completed, and none were flagged.
- Output accounted for most of the cost, so document length alone is a poor guide to the cost of a pipeline.
- The check cost $0.1087, compared with an estimate of $0.06 to $0.07, because the notes and facts were longer than expected.
- These results come from one short document and must not be used to judge accuracy.

### Pipeline rerun
Completed on 2026-12-23. **pipeline-01** was run again with new requests instead of saved answers, to see how much the cost changes when nothing else does.

| Version | First run | Second run | Difference |
|---|---|---|---|
| original | $0.0431 | $0.0422 | 2% lower |
| combined-change | $0.0656 | $0.0688 | 5% higher |

- All seven requests were completed, and none were flagged.
- The combined change cost 1.5 times the original in the first run and 1.6 times in the second.
- Two runs of one job are too few to measure normal variation. The pilot will do that.

### Chatbot live check
Completed on 2026-12-23. One conversation, **chatbot-21**, was run on two versions at low effort. It has five customer messages.

| Version | Requests | Input tokens | Output tokens | Job cost |
|---|---|---|---|---|
| original | 5 | 10,798 | 1,075 | $0.0323 |
| combined-change | 10 | 31,938 | 2,719 | $0.0911 |

- All 19 requests were completed, including four from the AI customer, and none were flagged.
- The AI customer cost a further $0.0082, which is not part of the job cost.
- The combined change cost 2.8 times the original. Input made up most of the cost of both versions, because each request includes the conversation so far.
- Possible drift was reported in two of the four replies that were followed by another customer message. On reading the conversation, the recorded customer messages still fit. The drift signal can therefore raise false alarms.
- These results come from one conversation and must not be used to judge accuracy.

### Agent live check
Completed on 2026-12-23. Two jobs were run on two versions at low effort: **agent-03**, which looks up an order, and **agent-17**, which refunds a lost parcel.

| Job | Version | Requests | Input tokens | Output tokens | Job cost |
|---|---|---|---|---|---|
| agent-03 | original | 4 | 8,987 | 340 | $0.0214 |
| agent-03 | combined-change | 5 | 16,804 | 712 | $0.0407 |
| agent-17 | original | 5 | 12,947 | 618 | $0.0321 |
| agent-17 | combined-change | 6 | 22,178 | 1,220 | $0.0566 |

- All 20 requests were completed, and none were flagged. The check cost $0.1507.
- Both versions completed both tasks correctly and used the same tools in the same order.
- The combined change cost 1.9 times the original for **agent-03** and 1.8 times for **agent-17**.
- In **agent-17**, both versions requested the two refunds in one response, which saved a request.
- Because the tool path did not change, this check does not show what happens to the cost when it does.
- These results come from two jobs and must not be used to judge accuracy.

### Pilot design

**Purpose:** measure actual costs and normal variation before the full experiment.
**Expected cost:** about $1.40, with an approved limit of $2.

| Check | Method | Action |
|---|---|---|
| **Variation** | Run 10 jobs three times each on Sonnet 5.5, with saved responses disabled | Below 15%: run each job once. Above 15%: run jobs two or three times and average the results |
| **Recording accuracy** | Compare these runs with the original recordings | If they clearly differ, rerun the sampled jobs on Sonnet 5.5 |
| **Cost per job** | Run a few jobs on each version | Choose the number of jobs that fits the budget |

**Variation** is the typical difference between a job's cost and its own average, shown as a percentage (standard deviation divided by the mean).

**Jobs**, chosen before the pilot to cover small and larger jobs of each type:
- **Variation:** single-01, single-17, single-21, pipeline-01, pipeline-19, chatbot-06, chatbot-21, agent-03, agent-17 and agent-24. Saved runs from the live checks count toward the three runs.
- **Cost per version:** single-01, pipeline-01, chatbot-06 and agent-03 on all six changed versions.

With 10 jobs, the pilot includes only two or three of each type, so its result is a guide. Agents are examined separately, and only agent jobs are repeated if they alone exceed the threshold. A result close to 15% requires a separate decision.

### Pilot results
Completed on 2026-12-23. It cost $1.3140, within the approved $2. All requests were completed, and no job was flagged.

**Variation.** Ten jobs were run three times each on the original version.

| Job | Run 1 | Run 2 | Run 3 | Variation |
|---|---|---|---|---|
| single-01 | $0.0097 | $0.0098 | $0.0098 | 0.3% |
| single-17 | $0.0240 | $0.0238 | $0.0241 | 0.7% |
| single-21 | $0.0346 | $0.0346 | $0.0367 | 3.5% |
| pipeline-01 | $0.0431 | $0.0422 | $0.0430 | 1.2% |
| pipeline-19 | $0.0464 | $0.0477 | $0.0483 | 2.1% |
| chatbot-06 | $0.0116 | $0.0126 | $0.0126 | 4.7% |
| chatbot-21 | $0.0323 | $0.0346 | $0.0313 | 5.2% |
| agent-03 | $0.0214 | $0.0215 | $0.0217 | 0.9% |
| agent-17 | $0.0321 | $0.0325 | $0.0325 | 0.7% |
| agent-24 | $0.0504 | $0.0502 | $0.0493 | 1.2% |

- The average variation was 2.0% and the highest was 5.2%, well below the 15% threshold. **Each job will therefore be run once.**
- The recorded first runs were close to the later runs. The largest difference was 8%, for chatbot-06. The original jobs do not need to be run again.
- Agent jobs used the same number of requests in every run.
- Only the original version was repeated, so variation on the changed versions was not measured.

**Cost per version.** One job of each type was run on every version. The table shows the cost compared with the original and, in brackets, the actual cost divided by the simple estimate.

| Version | single-01 | pipeline-01 | chatbot-06 | agent-03 |
|---|---|---|---|---|
| sonnet-5-6 | 1.04× (1.04) | 0.93× (0.93) | 1.16× (1.16) | 1.05× (1.05) |
| opus-5-6 | 1.98× (0.99) | 1.75× (0.88) | 2.17× (1.08) | 2.07× (1.04) |
| long-instructions | 1.23× (1.05) | 1.08× (0.96) | 1.38× (1.06) | 1.34× (1.01) |
| detailed-answers | 1.77× (1.76) | 1.54× (1.53) | 1.76× (1.74) | 1.10× (1.09) |
| answer-check | 2.06× (1.01) | 1.34× (1.02) | 2.56× (1.23) | 1.43× (1.02) |
| combined-change | 2.79× (1.16) | 1.52× (1.03) | 3.54× (1.32) | 1.91× (1.05) |

- The simple estimate was far too low for **detailed-answers** in three of the four jobs, because it cannot know that the answers will be longer.
- It was close for most other versions. The errors also differed by application type.
- These are single jobs and must not be used to judge accuracy. The prediction method and pass criteria are unchanged.
