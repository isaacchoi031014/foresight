# Decision record

This document records the main design decisions, the alternatives considered and the reasons for each choice. It follows the idea of an Architecture Decision Record (ADR): a short, permanent note explaining why a project is built the way it is.

All entries were recorded on **2026-12-23**. If a decision changes, a new entry is added and the original is marked as replaced.

## Summary

| No. | Topic | Decision |
|---|---|---|
| [1](#1-purpose-of-the-first-version) | First version | Accuracy experiment |
| [2](#2-languages-and-providers) | Languages and providers | Python applications; Claude for live runs |
| [3](#3-product-format) | Product format | GitHub App, built after the experiment |
| [4](#4-api-budget) | Budget | $20 hard limit (replaced by 26) |
| [5](#5-variation-between-runs) | Variation between runs | Measure before deciding on repeats |
| [6](#6-drift-during-replay) | Drift | Replay recorded inputs and flag drift |
| [7](#7-supported-application-types) | Application types | Support four types |
| [8](#8-replay-unit) | Replay unit | Trace by default, session when needed |
| [9](#9-source-of-the-original-cost) | Original cost | Recorded cost with a small check |
| [10](#10-test-application-coverage) | Test application | All four types, each small |
| [11](#11-test-inputs) | Test inputs | Public and created data |
| [12](#12-definition-of-success) | Success | Accurate and better than the price ratio |
| [13](#13-sample-size) | Sample size | Up to 10 jobs per type |
| [14](#14-fair-grading) | Grading | Grade only unseen jobs, many times |
| [15](#15-variation-threshold) | Variation threshold | 15% |
| [16](#16-amount-to-build-first) | Initial build | Small core |
| [17](#17-agent-tools-during-replay) | Agent tools | Simulated tools |
| [18](#18-models-tested) | Models | Sonnet and Opus only (replaced by 21) |
| [19](#19-development-tools) | Development tools | Short list |
| [20](#20-build-order) | Build order | One application type first |
| [21](#21-predicting-any-change) | Scope of changes | Model, prompt and code changes |
| [22](#22-combined-change) | Realistic pull request | Add a version with several changes |
| [23](#23-prediction-method) | Prediction method | Correct the simple estimate using a sample |
| [24](#24-improvement-criterion) | Improvement criterion | Better on average, and never much worse |
| [25](#25-size-and-method-of-the-full-experiment) | Full experiment | All 100 jobs, using batch processing (method replaced by 26) |
| [26](#26-higher-limit-and-standard-service) | Limit and service | $35 hard limit; standard service |
| [27](#27-validation-on-independent-data) | Independent validation | Test the unchanged predictor on two public datasets |
| [28](#28-direction-of-the-prediction-engine) | Prediction engine | Measurement first; machine learning only as a component |

---

## Scope

### 1. Purpose of the first version
- **Decision:** Build an accuracy experiment before a product.
- **Reason:** The product is useful only if its predictions are better than a simple calculation.
- **Consequence:** There is no user-facing product until the results are known.

### 2. Languages and providers
- **Decision:** Support Python applications and use only Claude for live runs.
- **Consequence:** Accuracy on other providers is not measured. Support for OpenAI records was originally part of the first version and was postponed by decision 16.

### 3. Product format
- **Options:** A GitHub Action, or a GitHub App.
- **Decision:** Build a GitHub App after accuracy has been demonstrated. Replays will run in the customer's own GitHub Actions environment.
- **Reason:** Customer code, records and API keys remain under the customer's control.
- **Consequence:** A small hosted service will be needed to manage comments and history.

### 4. API budget
- **Decision:** Limit the initial evaluation to $20 of the $100 available credit.
- **Consequence:** The number of jobs depends on the cost measured in the pilot. The limit cannot be raised without the owner's approval.

---

## Assumptions

### 5. Variation between runs
- **Context:** The same request can produce answers of different lengths, and therefore different costs.
- **Options:** (A) Run each job once. (B) Run every job two or three times. (C) Measure the variation first.
- **Decision:** C.
- **Reason:** A small test costs about $0.50 and shows whether repeated runs are necessary.
- **Consequence:** The test must wait until the application exists. Saved responses must be disabled, or the repeated runs would be identical.

### 6. Drift during replay
- **Context:** Recorded customer messages were replies to the original model and may not suit a new model's answers.
- **Options:** (A) Replay the messages without checks. (B) Use AI to simulate the customer. (C) Replay the messages and flag drift.
- **Decision:** C.
- **Reason:** It costs little and identifies less reliable results. AI simulation adds cost and further variation.
- **Consequence:** Drift is detected but not corrected. Simulation may be reconsidered if many jobs are flagged.

### 7. Supported application types
- **Context:** Early discussions focused too heavily on chatbots.
- **Decision:** Design for single-turn applications, pipelines, chatbots and agents.
- **Reason:** Each type can change cost differently. A single-turn answer may become longer, a pipeline step may pass more text to the next, a conversation may drift, and an agent may take a different path.

### 8. Replay unit
- **Options:** (A) Request. (B) Trace. (C) Session. (D) Trace by default, and session when traces depend on each other.
- **Decision:** D, for all four application types.
- **Reason:** A single request misses effects on later steps. A trace is too small for a conversation, while a session may combine unrelated tasks.
- **Consequence:** Each part of the test application must declare its replay unit. Automatic detection is postponed.

### 9. Source of the original cost
- **Context:** Comparing the same job on both models removes differences caused by job size.
- **Options:** (A) Use the recorded cost. (B) Rerun the original model for every sampled job. (C) Use the recorded cost and check a small sample.
- **Decision:** C.
- **Reason:** The check reuses the runs from decision 5, so it adds almost no cost.
- **Consequence:** If the recordings clearly differ from the new runs, the project will use option B.

### 10. Test application coverage
- **Options:** (A) All four types. (B) Single-turn, chatbot and agent. (C) Single-turn and agent.
- **Decision:** A, with each type kept small.
- **Reason:** Every application type that Foresight claims to support should be tested.
- **Consequence:** There are fewer jobs per type, so results for individual types are approximate.

### 11. Test inputs
- **Options:** (A) Inputs written entirely by AI. (B) Public data only. (C) A combination.
- **Decision:** C. Documents come from public sources, chatbot customers are played by AI, and agent tasks are written for the test tools.
- **Reason:** Public documents add realistic variety. Public chat logs are unsuitable because their customers were responding to a different chatbot.
- **Consequence:** The mix of job sizes is an assumption and must be described as such in the report.

---

## Evaluation

### 12. Definition of success
> **Updated by [decision 21](#21-predicting-any-change):** the rule now applies to every change, and the simple estimate replaces the price ratio.

- **Options:** (A) Predict the total cost within 10%. (B) Perform better than the price ratio. (C) Meet both conditions.
- **Decision:** C, for each model switch.
- **Reason:** A prediction of "no change" could pass the 10% test when costs change only slightly. A better method could also still be inaccurate.
- **Consequence:** If the price ratio is already very accurate, Foresight may have limited value for simple model switches.

### 13. Sample size
- **Options:** (A) 5% of jobs. (B) Up to 10 jobs per application type. (C) Option B, with results also reported for 3, 5 and 15 jobs.
- **Decision:** C, with 10 jobs as the fixed pass mark.
- **Reason:** The number of jobs usually matters more than the percentage. Reporting other sizes also shows how accuracy changes with cost.
- **Consequence:** Ten jobs may be about 40% of a type in this experiment, so it cannot directly prove large savings.

### 14. Fair grading
- **Context:** Foresight would have an unfair advantage if graded on jobs whose results it had already seen.
- **Options:** (A) Grade all jobs. (B) Grade only unseen jobs. (C) Pay for a second full replay.
- **Decision:** B, repeated with many random samples.
- **Reason:** It is fair, adds no API cost and reduces the effect of a lucky or unlucky sample.
- **Consequence:** Expensive jobs are not given special priority. Some have a high recorded cost only by chance, and favoring them could bias the prediction.
- **Confirmed:** The owner approved the requirement to succeed in at least 80% of samples on 2026-12-23.

### 15. Variation threshold
- **Options:** (A) 10%. (B) 15%. (C) 25%.
- **Decision:** B.
- **Reason:** Variation of 15% per job becomes about 5% when averaged across 10 jobs of similar size. This leaves room for other errors within the 10% target.
- **Consequence:** The pilot is small, so a result close to 15% will be reviewed by the owner.

---

## Design and delivery

### 16. Amount to build first
- **Options:** (A) The full proposed system. (B) A small core. (C) Temporary scripts.
- **Decision:** B.
- **Reason:** The experiment needs only six components, and a small core can be extended if it succeeds.
- **Consequence:** Code-change detection, record imports and the GitHub App are postponed.

### 17. Agent tools during replay
- **Options:** (A) Recorded tool results. (B) Simulated tools with fictional data. (C) Real tools.
- **Decision:** B.
- **Reason:** Recorded results fail when the new model takes a different path, and real tools could cause unwanted actions.
- **Consequence:** Safe replay with customers' real tools remains unsolved.

### 18. Models tested
> **Replaced by [decision 21](#21-predicting-any-change).**

- **Options considered:** Sonnet 5.5 and Opus 5.5 only; one switch from Sonnet 5.6 to Opus 5.6; or three switches from Sonnet 5.5.
- **Decision:** Three switches from Sonnet 5.5: to Sonnet 5.6, Opus 5.5 and Opus 5.6.
- **Revision:** Haiku 5.5 was initially included. The owner removed it and limited the test to Sonnet and Opus.
- **Reason:** Sonnet 5.6 tests a switch with no price difference. The two Opus models have the same price, so the price ratio cannot distinguish between them.
- **Consequence:** No switch to a cheaper model is tested. The estimated cost of the full experiment rose from about $7 to $10.
- **To confirm:** This lineup is an interpretation of the owner's request to use Sonnet, Opus 5.5 and Opus 5.6.

### 19. Development tools
- **Options:** (A) The original list of about a dozen libraries. (B) A short list. (C) An existing AI evaluation platform.
- **Decision:** B: Python 3.12, uv, the Anthropic library, SQLite, NumPy and pytest.
- **Reason:** Fewer tools are easier to learn, understand and maintain.
- **Consequence:** The project will contain slightly more custom code.

### 20. Build order
- **Options:** (A) Build everything before testing. (B) Complete one application type, then add the others. (C) Run the paid pilot as early as possible.
- **Decision:** B.
- **Reason:** Problems are found early, before significant spending. The predictor and grader are also completed before results are available, which prevents the rules from being adjusted to fit them.
- **Consequence:** Some early code may need to be revised as application types are added.

### 21. Predicting any change
- **Context:** The owner decided that Foresight must predict the cost of any change, not only a model switch. Success with model switches would not show that other changes can be predicted.
- **Options:** (A) Three model switches. (B) Two model switches and three other changes. (C) Three model switches and three other changes.
- **Decision:** B. The changes are Sonnet 5.6, Opus 5.6, longer instructions, more detailed answers and an added checking step.
- **Reason:** Option C could exceed the $20 limit. Opus 5.5 was removed because it has the same price as Opus 5.6, so removing it saves the most money for the least lost information.
- **Method:** Foresight compares the application before and after a change by running the same jobs on both. It does not need to know what was changed.
- **Consequences:**
  - The price ratio is replaced by a stronger simple estimate, because the price ratio always predicts no change when only a prompt or code is edited.
  - The estimated cost of the full experiment rises to about $12 to $16.
  - Versions share the answers to identical requests to save money. This makes the added checking step easier to predict, which must be stated in the report.
  - New features without recorded jobs, and changes in user behavior, remain outside the scope.
  - Finding the affected parts of an application automatically remains postponed.

### 22. Combined change
- **Context:** The final product must compare the complete application before and after a pull request, regardless of how many changes it contains.
- **Decision:** Keep the five individual changes and add **combined-change**, which contains a new model, longer instructions and a checking step.
- **Reason:** Individual changes show where predictions succeed or fail. The combined version tests Foresight in a realistic situation, where changes can affect one another.
- **Choice of changes:** This combination was proposed by Claude. It covers model, prompt and code changes. Sonnet 5.6 was used instead of Opus 5.6 to limit the cost.
- **Consequences:**
  - Combined-change must meet the same pass criteria as the other versions.
  - Predictions for a pull request come from running the complete changed application, not from adding separate predictions.
  - At 100 jobs, the experiment could exceed the $20 limit. Its size will be reduced after the pilot. This replaces the cost estimate in decision 21.

### 23. Prediction method
- **Context:** Foresight runs a small sample of jobs on the changed application and must predict the cost of the rest.
- **Options:** (A) Multiply each job's original cost by the average change in the sample. (B) Calculate the simple estimate for every job, then correct it by the average error found in the sample.
- **Decision:** B, chosen by the owner.
- **Reason:** The added input can be counted for free, so the sample is needed only for what cannot be known in advance, mainly the length of the answers. Option A works poorly when a change adds a fixed amount to every job, because small jobs then grow by a much larger percentage than large ones.
- **Consequences:**
  - The simple estimate is both the starting point of the prediction and the method Foresight must outperform. Foresight can therefore pass only if the correction improves the estimate.
  - A small or unusual sample can make the prediction worse than the simple estimate.
  - The method is a statistical calculation, not machine learning.
- **Statistical review:** an independent review before implementation found the method sound and led to three changes: each group is weighted by its share of the jobs still to be predicted, the prediction range is calculated in a way that is less likely to be too narrow, and at least 5 jobs of each type must remain for grading.

### 24. Improvement criterion
> **Updates [decision 12](#12-definition-of-success) and [decision 21](#21-predicting-any-change).** The accuracy criterion is unchanged.

- **Context:** Foresight had to have a smaller average error than the simple estimate in every version. The statistical review showed that when the simple estimate is already accurate, a small sample adds more error than it removes. In simulations, a correctly working Foresight then won only about 13% of the time, so a single such version could decide the whole experiment.
- **Options:** (A) Keep the rule for every version. (B) Require a smaller error on average over the six versions, and an error no more than 2 percentage points larger in any version.
- **Decision:** B, chosen by the owner.
- **Reason:** Foresight is useful if it is better overall and never much worse. Option A would mostly test whether the simple estimate happened to be accurate.
- **Consequences:**
  - This rule is easier to pass than the original one, and the final report must say so. The report will also show which versions would have passed the original rule.
  - The 2-point allowance was proposed by Claude.
  - **Timing:** the decision was made after five jobs had been run in the live checks. In those jobs, the simple estimate for combined-change was 3% to 14% below the actual cost. No prediction had been graded.

### 25. Size and method of the full experiment
> **Partly replaced by [decision 26](#26-higher-limit-and-standard-service).** The size of 100 jobs still applies.

- **Context:** The pilot showed that running all 100 jobs on all seven versions would cost about $32 at standard prices, above the $20 limit.
- **Options:** (A) Reduce the experiment to 60 jobs. (B) Keep all 100 jobs and use Anthropic's batch processing, which costs half as much but takes longer. (C) Raise the limit to about $35.
- **Decision:** B, chosen by the owner. The $20 limit is unchanged.
- **Reason:** In simulations, results from 60 jobs depended much more on chance than results from 100 jobs. Batch processing uses the same models.
- **Consequences:**
  - The cost of a job is always calculated at standard prices, so the discount does not affect the comparison. The spending record uses the amount actually paid.
  - The spending guard must support batch prices and be reviewed again before any batch is sent.
  - Most batches finish within an hour, but they can take up to 24 hours. Because some applications must wait for one answer before the next request, the experiment may take more than a day.
  - Answers saved during the live checks and the pilot are reused. They came from the standard service.
  - Following the pilot, each job is run once.

### 26. Higher limit and standard service
- **Context:** Batch processing was still being built, and an experiment in batches could take more than a day.
- **Decision:** The owner raised the hard limit from $20 to $35 and chose to run the full experiment immediately with the standard service.
- **Consequences:**
  - This replaces the budget in decision 4 and the use of batches in decision 25. All 100 jobs are still run once on all seven versions.
  - The total is estimated at about $33, which leaves little room. If the guard stops the experiment, the owner decides how to continue.
  - The unfinished batch code is kept on the Git branch `batch-unfinished`. It has not been reviewed and is not used.

### 27. Validation on independent data
- **Context:** The first experiment used applications, jobs and changes designed for this project, and sampled 40% of the jobs.
- **Options:** (A) Build the GitHub App. (B) First test the unchanged predictor on records made by others. (C) Use tau2-bench alone, or together with another dataset.
- **Decision:** B, using Exgentic Agent LLM Traces v2 and tau2-bench. The predictor is fixed at the Git tag `predictor-v1`. SWE-bench and telecom records are locked for a later test.
- **Pass criteria:** Approved by the owner on 2026-12-24, before grading. At least 12 of 14 comparisons must meet both the accuracy and range conditions, and Foresight's average error must be smaller than that of the simple estimate and of plain random sampling. This is easier than the first experiment, in which every version had to be accurate. See [phase2.md](phase2.md#pass-criteria).
- **Reason:** Exgentic adds different applications and changes to the agent's structure. tau2-bench ran every job four times, which shows how much of an error is due to chance. Both are free to use.
- **Consequences:** Retrieval systems, document pipelines and applications that combine models are not covered, because no suitable public data was found.

### 28. Direction of the prediction engine
- **Options:** (A) Measure a sample of real runs and correct an estimate. (B) Predict each part of the cost separately and add them up. (C) Train a model to predict the cost from the code change alone.
- **Decision:** A. Parts of B may be used to explain a change, and C only as a competitor.
- **Reason:** On the first experiment's data, a simple regression was only slightly better than the current method (2.48% against 2.63% average error for one application, with 10 sampled jobs), and mixing in the results of earlier changes made predictions worse. These figures come from data already seen, so they are only a guide.
- **Consequences:** Machine learning may improve the starting estimate, but the final figure is always corrected by measured runs. A learned method is adopted only if it is more accurate on new data.

### 29. Measured token counts for BrowseCompPlus
- **Context:** A check before grading showed that the BrowseCompPlus records of Claude, Gemini and GPT-5.2 contain estimated tokens instead of measured usage. Four of the 14 comparisons depended on them.
- **Options:** (A) Use DeepSeek V3.2 as the original, with the versions that have measured usage. (B) Grade only the other 10 comparisons under new criteria. (C) Keep the plan, which would give no overall result.
- **Decision:** A, approved by the owner on 2026-12-24, before any cost or prediction error was seen.
- **Reason:** It keeps 14 comparisons and the same pass criteria.
- **Consequences:** This changes the list of comparisons in decision 27. There are now 10 model changes and 4 agent changes, and all 4 agent changes must meet the first criterion before any claim about them. All 100 BrowseCompPlus jobs are still matched. See [phase2.md](phase2.md#correction-before-grading).

### 30. Predictor v2 with a target of 10%
> **Partly replaced by [decision 31](#31-target-for-the-whole-list-and-holdout-test).** The target of 10% still applies.

- **Context:** The unchanged predictor failed the independent validation. Tests on the open data showed that running more jobs reduces the error, while a different formula hardly does.
- **Options:** (A) A target of 20%, using about 93 jobs on average. (B) A target of 10%, using about 271 jobs on average with the final rules.
- **Decision:** B, chosen by the owner on 2026-12-24. Version 2 is built as a new module, and version 1 stays unchanged.
- **Reason:** An error below 10% is what the product should promise, as in the earlier pass criteria.
- **Consequences:**
  - The sample needs almost three times as many jobs as with a target of 20%.
  - Short job lists and very uneven applications will often be reported as "not reliable yet".
  - Following the statistics review, version 2 never runs more than half of a list of more than 60 jobs, and never reports success before 100 jobs. Lists of 31 to 199 jobs therefore cannot reach the target, unless nothing changed.
  - These two rules and the default limit of 500 jobs were proposed by Claude and can be changed.
  - See [predictor-v2.md](predictor-v2.md) for the method and evidence.

### 31. Target for the whole list, and holdout test
- **Context:** The target first concerned only the jobs that were not run. This group shrinks as more jobs are run, so running more could make the target harder to reach. For the total cost of the list, more jobs always helped.
- **Options:** (A) Apply the 10% to the total cost of the whole list. (B) Keep it for the jobs not run, with the rule of never running more than half of the list.
- **Decision:** A, approved by the owner on 2026-12-24, together with the [holdout test](holdout.md) and its pass criteria. No cost or error of the holdout data had been calculated.
- **Reason:** Users want to know the total cost.
- **Consequences:**
  - This target is easier, because the total includes costs that were measured. The error for the jobs not run is always reported as well.
  - The half-list rule is removed. Success needs at least 100 jobs, or half of the list if it has fewer than 200 jobs.
  - SWE-bench and telecom are unlocked for one grading.
  - The result of the independent validation does not change.

### 32. Test on a list of 500 jobs
- **Context:** In the holdout test, up to three quarters of the jobs were run. Whether version 2 is accurate with a small share of a long list was not tested on real, different jobs.
- **Decision:** The owner approved a test on public records of mini-SWE-agent on 2026-12-24, with 100 of 500 jobs run, 11 changes of model and three pass criteria. See [long-list.md](long-list.md).
- **Rejected answers:** Some requests have no token counts, because the agent rejected the answer and did not store them. The owner decided to leave them out, before any cost was seen. Recorded costs are therefore slightly too low.
- **Data:** The owner asked for the downloaded records (about 6 GB) to be deleted after the test. A small table of token counts is kept locally.

---

## Confirmed items

The owner confirmed the following on 2026-12-23, before the pilot:
- **Contents of combined-change:** Sonnet 5.6, long instructions and the checking step
- **Accuracy requirement:** at least 80% of random samples
- **Experiment settings:** as listed in [common settings](experiments.md#common-settings)
