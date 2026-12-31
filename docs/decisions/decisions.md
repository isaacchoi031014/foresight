# Design decisions

This document records the main design decisions of Foresight, the alternatives considered and the consequences. Decisions that no longer apply are listed under [Superseded decisions](#superseded-decisions). When a decision changes, a new entry is added and the old one is moved there.

| No. | Decision | Area |
|---|---|---|
| [1](#1-prove-accuracy-before-building-a-product) | Prove accuracy before building a product | Strategy |
| [2](#2-measure-the-changed-application) | Measure the changed application | Strategy |
| [3](#3-use-statistics-before-machine-learning) | Use statistics before machine learning | Strategy |
| [4](#4-replay-complete-jobs) | Replay complete jobs | Replay |
| [5](#5-use-recorded-costs-for-the-original) | Use recorded costs for the original | Replay |
| [6](#6-simulate-tools-and-flag-drift) | Simulate tools and flag drift | Replay |
| [7](#7-correct-a-simple-estimate-with-a-sample) | Correct a simple estimate with a sample | Prediction |
| [8](#8-choose-the-sample-size-by-measuring) | Choose the sample size by measuring | Prediction |
| [9](#9-apply-the-target-to-the-whole-list) | Apply the target to the whole list | Prediction |
| [10](#10-fix-criteria-before-grading) | Fix criteria before grading | Evaluation |
| [11](#11-judge-improvement-on-average) | Judge improvement on average | Evaluation |
| [12](#12-validate-on-independent-records) | Validate on independent records | Evaluation |
| [13](#13-use-only-measured-token-counts) | Use only measured token counts | Evaluation |
| [14](#14-enforce-a-fixed-spending-limit) | Enforce a fixed spending limit | Operations |
| [15](#15-keep-the-technology-small) | Keep the technology small | Operations |
| [17](#17-test-three-external-applications-together) | Test three external applications together | Evaluation |
| [18](#18-estimate-the-input-with-a-free-rehearsal) | Estimate the input with a free rehearsal | Prediction |
| [19](#19-keep-version-2-instead-of-shrinkage) | Keep version 2 instead of shrinkage | Prediction |
| [20](#20-do-not-learn-from-numerical-job-features) | Do not learn from numerical job features | Prediction |
| [21](#21-do-not-use-ai-judgments-to-choose-the-sample) | Do not use AI judgments to choose the sample | Prediction |
| [22](#22-use-ai-code-analysis-for-explanations-not-for-predictions) | Use AI code analysis for explanations, not for predictions | Prediction |
| [23](#23-prefer-free-replays-and-rehearsals-over-ai-analysis-to-detect-changed-requests) | Prefer free replays and rehearsals over AI analysis to detect changed requests | Prediction |
| [24](#24-pause-research-and-build-the-product) | Pause research and build the product | Strategy |
| [25](#25-deliver-the-first-product-as-a-github-action) | Deliver the first product as a GitHub Action | Product |
| [26](#26-use-a-quick-check-of-30-jobs-by-default) | Use a quick check of 30 jobs by default | Product |
| [27](#27-record-the-originals-costs-once-and-again-only-when-they-are-out-of-date) | Record the original's costs once, and again only when they are out of date | Product |
| [28](#28-record-costs-with-a-second-action-and-keep-one-database-on-github) | Record costs with a second action, and keep one database on GitHub | Product |
| [29](#29-publish-the-source-code) | Publish the source code | Product |
| [30](#30-license-the-code-under-apache-20) | License the code under Apache 2.0 | Product |
| [31](#31-let-a-customer-set-the-total-spending-limit) | Let a customer set the total spending limit | Product |

---

## Strategy

### 1. Prove accuracy before building a product
**2026-12-23**

- **Context:** Foresight is useful only if its predictions are better than a simple calculation.
- **Decision:** Build and test the prediction engine first. Postpone the GitHub App, automatic change detection and customer imports.
- **Alternative:** Build the complete product and measure accuracy later. This risks building on a method that does not work.
- **Consequence:** There is no user-facing product yet, and demand has not been tested.

### 24. Pause research and build the product
**2026-12-26**

- **Decision:** Stop developing the prediction method for now, and build a [first product](../planning/plan.md#first-product) that comments on pull requests. Free methods detect the change, an optional AI analysis explains it, and version 2 predicts the cost.
- **Context:** Eight experiments showed what the method can and cannot do. What is missing most is feedback from users.
- **Alternative:** Correct the range of version 6 first. This needs new paid data, and $1.92 of the budget remains.
- **Consequence:** Known limits, such as rare expensive jobs, must be stated in each report. The improved rehearsal has not been confirmed on a second application.

### 2. Measure the changed application
**2026-12-23**

- **Context:** A pull request may change the model, prompt and code together. Code analysis cannot show how long new answers will be or how many steps an agent will take.
- **Decision:** Run the complete application before and after the change on the same jobs. Foresight does not need to know what changed.
- **Alternatives:** Predict each part of the cost separately and add the results, or train a model to predict cost from the code change. The first accumulates errors when steps affect one another. The second needs many past pull requests with known costs.
- **Consequences:** Any change to an existing application can be handled in the same way, but each prediction has a cost. New features without recorded jobs, and changes in the number of users, are outside the scope.

### 3. Use statistics before machine learning
**2026-12-24**

- **Context:** On data from the first experiment, a simple regression was only slightly better than the existing method (2.48% against 2.63% average error for one application, with 10 sampled jobs). Including the results of earlier changes made predictions worse.
- **Decision:** Base every final figure on measured runs. A learned method may improve the starting estimate, and is adopted only if it is more accurate on new data.
- **Consequence:** Predictions do not depend on a history of past changes, but they also do not yet improve with use.

---

## Replay

### 4. Replay complete jobs
**2026-12-23**

- **Context:** A single request misses the effect of one step on the next. A full session may combine unrelated tasks.
- **Decision:** Replay one trace by default, and a full session when later traces depend on earlier ones.
- **Consequence:** Each application must state which unit applies. Detecting it automatically is postponed.

### 5. Use recorded costs for the original
**2026-12-23**

- **Context:** The same request can cost different amounts in different runs. Repeating the original application for every job would double the expense.
- **Decision:** Use the recorded cost, after checking a small number of repeated runs.
- **Evidence:** In the pilot, the cost of a repeated job varied by 2.0% on average and by 5.2% at most. The threshold for repeating every job was 15%.
- **Consequence:** Each job was run once in the first experiment. Applications with greater variation may need repeated runs.

### 6. Simulate tools and flag drift
**2026-12-23**

- **Context:** Real tools could cause unwanted actions during a replay. Recorded tool results fail when the changed agent takes a different path. Recorded customer messages may not fit a new reply.
- **Decision:** Agents use simulated tools with fictional data. Chatbots reuse the recorded customer messages, and possible mismatches are flagged.
- **Alternative:** Simulate the customer with a model during replay. This adds cost and variation.
- **Consequence:** Drift is reported but not corrected. Safe replay with a customer's real tools remains unsolved.

---

## Prediction

### 7. Correct a simple estimate with a sample
**2026-12-23**

- **Context:** The cost of added input can be calculated in advance. The length of new answers cannot.
- **Decision:** Calculate a simple estimate for every job, then correct it with the error found in a random sample, balanced across small, medium and large jobs.
- **Alternative:** Multiply each original cost by the average change in the sample. This works poorly when a change adds a fixed amount to every job.
- **Consequences:** The simple estimate is both the starting point and the baseline to beat. In later tests, a plain average of the same sample was as accurate, so the balanced sample matters more than the correction.

### 8. Choose the sample size by measuring
**2026-12-24**

- **Context:** With a fixed sample of 30 jobs, version 1 did not pass the [independent validation](../experiments/02-exgentic-tau2/results.md). Running more jobs reduced the error, while other formulas hardly did.
- **Decision:** Version 2 starts with 30 jobs and continues until the 90% range is within 10% of the predicted total, or a limit is reached. Success needs at least 100 jobs, or half of a list of fewer than 200.
- **Alternative:** A target of 20%, which needed about a third as many jobs. It was rejected because an error below 10% is what the product should offer.
- **Consequences:** Uneven applications need more jobs, and some predictions end as "not reliable yet". A limit in money is needed for expensive applications.

### 9. Apply the target to the whole list
**2026-12-24**

- **Context:** The target first concerned only the jobs not run. That group shrinks as more jobs are run, so running more could make the target harder to reach.
- **Decision:** Apply the 10% target to the total cost of the list: measured costs plus predicted costs.
- **Reason:** Users want to know the total cost.
- **Consequences:** The target is easier to meet, because part of the total is measured. The error for the jobs not run is therefore always reported as well. The result of the independent validation did not change.

### 18. Estimate the input with a free rehearsal
**2026-12-25**

- **Decision:** Before any paid run, run every job on both versions against a simulated provider, and use the change in request size in the simple estimate.
- **Context:** In one real change, a single job of 100 caused almost all of the growth in input. A sample of 50 jobs misses it about half of the time.
- **Alternative:** Keep the simple estimate based only on the original's records.
- **Consequence:** Changes in what an application sends are found at no cost. Changes in the length of answers are not. Rehearsal is of little use for agents, whose later requests depend on real answers.

### 19. Keep version 2 instead of shrinkage
**2026-12-26**

- **Context:** In experiment 5, version 2 was less accurate than the simple estimate for PR-Agent. *Shrinkage* moves a prediction toward the simple estimate when the sample gives little evidence against it.
- **Decision:** Do not adopt [version 3](../predictor/v3/method.md), which uses shrinkage. Version 2 remains the predictor.
- **Evidence:** On 39 known comparisons, the average error was the same (9.1% with 30 jobs). Version 3 was clearly worse in 7 comparisons, and too low when a few jobs became much more expensive. It missed two of three conditions fixed in advance ([comparison](../predictor/v3/comparison.md)).
- **Alternative:** PPI++, a published method, was compared as well and was no better.
- **Consequence:** Further work should bring in more information, not another formula.

### 20. Do not learn from numerical job features
**2026-12-26**

- **Context:** A predictor could learn from the sample which kinds of jobs become more expensive.
- **Decision:** Do not build it with the features that every record contains: input part, number of requests and size of the first request.
- **Evidence:** In a [check with a rule fixed in advance](../predictor/v4/feature-check.md), these features raised the expected error by 8% with 30 jobs. A reduction of 7% was needed. A more flexible fit missed the limit as well.
- **Alternative:** Categories based on the content of a job, assigned by a model. This was not tested. It costs money, needs access to the content of customers' jobs, and leaves few measured jobs in each category.
- **Consequence:** Version 2 remains the predictor.

### 21. Do not use AI judgments to choose the sample
**2026-12-26**

- **Decision:** Version 2 keeps choosing its sample by job size only. [AI-guided sampling](../predictor/v5/method.md) is not adopted.
- **Context:** An AI read a code change and judged which jobs it affects. The sample was balanced accordingly. In [experiment 6](../experiments/06-ai-guided-sampling/results.md), the judgments were better than chance on one comparison, but the error fell only from 3.6% to 3.4%.
- **Reason:** A simulation showed that even a correct AI helps little unless some jobs become at least twice as expensive.
- **Alternative:** Measure likely affected jobs more often. This helps with a correct AI and large effects, but does harm if the AI is wrong.
- **Consequence:** $1.50 of planned runs was not spent. An AI may still be useful for *explaining* a prediction, which has not been tested.

### 22. Use AI code analysis for explanations, not for predictions
**2026-12-26**

- **Decision:** Version 2 keeps predicting all jobs. [Version 6](../predictor/v6/method.md), which leaves the jobs that a change does not affect at their recorded cost, is not adopted. Its AI analysis may be shown to the user as an explanation.
- **Context:** In [experiment 7](../experiments/07-code-impact/results.md), the AI identified the affected commands almost perfectly for about $0.02 per pull request, and the error fell by about 40%. The 90% range was right in only 69% of the repetitions in one comparison, below the required 85%.
- **Reason:** The rule was fixed before the results. A prediction that looks more certain than it is would mislead the user.
- **Alternative:** Adopt version 6 because its average error is lower. This would have changed a criterion after seeing the result.
- **Consequence:** A better estimate of the variation between two identical runs could make version 6 usable. It needs new data and a new test.

### 23. Prefer free replays and rehearsals over AI analysis to detect changed requests
**2026-12-26**

- **Decision:** To find out whether a pull request changes requests, use the replay of recorded answers. If there are none, use rehearsals whose simulated AI calls the agent's tools in several orders. The AI analysis remains a second opinion and an explanation.
- **Context:** In [experiment 8](../experiments/08-agent-code-impact/results.md), the AI found all 5 changes in PaperQA that a basic rehearsal missed. The basic rehearsal had stopped at the first step. With simulated tool calls, it found 3 to 5 of them at no cost, depending on the order of the calls.
- **Alternative:** Rely on the AI alone. It was right in every case, but it judges code instead of observing requests, and the evidence covers only 19 pull requests.
- **Consequence:** Each application needs a suitable simulated answer or recorded answers. Neither the replay nor the new rehearsal is part of the `predict` command yet.

---

## Evaluation

### 10. Fix criteria before grading
**2026-12-23**

- **Decision:** Methods and pass criteria are fixed in writing before any prediction is graded. Results are based on 1,000 random samples with a fixed seed. Data reserved for a final test is locked by the program and graded once.
- **Reason:** This prevents the rules from being adjusted to fit the results.
- **Consequence:** Failed tests are reported as failures, including the independent validation.

### 11. Judge improvement on average
**2026-12-23**

- **Context:** The first experiment originally required Foresight to have a smaller error than the simple estimate for every version. When the simple estimate is already accurate, a small sample adds more error than it removes. In simulations, a correctly working predictor then won only about 13% of the time.
- **Decision:** Require a smaller average error over all versions, and an error at most 2 percentage points larger in any single version.
- **Consequences:** This criterion is easier than the original one. It was changed after five jobs had been run in live checks, but before any prediction was graded. Under the original rule, the experiment would not have passed. The [report](../experiments/01-internal-apps/results.md) states this.

### 12. Validate on independent records
**2026-12-24**

- **Context:** The first experiment used applications and changes designed for the project, and sampled 40% of the jobs.
- **Decision:** Test the predictor on public records made by others: Exgentic Agent LLM Traces v2, tau2-bench and mini-SWE-agent on SWE-bench Verified.
- **Consequences:** The tests cost nothing and cover applications that Foresight was not designed for. All of them are agents. No suitable public data was found for retrieval systems, document pipelines or applications that combine models.

### 13. Use only measured token counts
**2026-12-24**

- **Context:** Checks before grading found two problems. Some BrowseCompPlus records contained estimated tokens instead of the usage reported by the provider. Some mini-SWE-agent requests had no token counts, because the agent had rejected the answer.
- **Decision:** Compare only versions with measured usage, and leave out requests without token counts. Both decisions were made before any cost was seen.
- **Consequences:** Four comparisons in the independent validation were replaced, without changing the criteria. In the long-list test, recorded costs are too low by the cost of the rejected answers. Their share is reported for each version.

### 17. Test three external applications together
**2026-12-25**

- **Decision:** Test PR-Agent, gptme and PaperQA in one experiment, with the pass criteria approved for PR-Agent applied to each application.
- **Context:** One application that sends a single request for each job would say little about agents, whose number of requests changes from run to run.
- **Alternatives:** PR-Agent alone, or DocETL as the third application. No recent change to DocETL that clearly alters its requests was found.
- **Consequence:** The gateway must support prompt caching, which agents rely on. Agents run commands written by the model, so they are confined to the folder of the job.

---

## Operations

### 14. Enforce a fixed spending limit
**2026-12-23**

- **Decision:** The project may not spend more than **$75** in total. The spending guard reserves the highest possible cost of each request and blocks any request that could exceed the limit.
- **Context:** The first limit was $20. The pilot showed that the full experiment would cost about $32, so the limit was raised to $35 instead of reducing the number of jobs. It was raised to $50, and then to $75, on 2026-12-25 for the tests on real applications.
- **Alternative:** Batch processing, at half the price. It was not used because the experiment could have taken more than a day. The unfinished code is not part of the main branch.
- **Consequence:** The first four evaluations cost $33.41, the three-application experiment $34.22, experiment 6 $0.06, experiment 7 $5.15 and experiment 8 $0.25. $1.92 remains.
- **Raised on 2026-12-25:** For the joint test of [three external applications](#17-test-three-external-applications-together), the owner raised the limit from $50 to $75 and approved the paid runs of this experiment in advance, on condition that money is not wasted.

### 15. Keep the technology small
**2026-12-23**

- **Decision:** Use Python 3.12, uv, NumPy, SQLite, pytest and the Anthropic library. pyarrow is optional and only reads public datasets.
- **Alternative:** An existing AI evaluation platform, or a larger set of libraries.
- **Consequence:** The project has slightly more code of its own, but few dependencies. Live runs support only Claude, while recorded data from any provider can be analyzed.

---

## Product

### 25. Deliver the first product as a GitHub Action
**2026-12-26**

- **Decision:** Foresight runs as a GitHub Action in the customer's own repository and writes one comment on each pull request. It replaces decision 16, which planned a GitHub App.
- **Context:** The first version needs feedback from users, not central management. An Action needs no server, and code, records and API keys stay in the customer's GitHub environment.
- **Alternative:** A GitHub App. It is installed with one click and can manage history across pull requests, but it needs a hosted service.
- **Consequence:** Users add a workflow file and an API key themselves. An App can follow if there is demand. Pull requests from forks must not receive the key, because they contain code written by others.

### 26. Use a quick check of 30 jobs by default
**2026-12-26**

- **Decision:** For each pull request, the report runs 30 jobs. It reports a large change, and calls a small one "no clear change". The precise mode, with at least 100 jobs, is used only on request.
- **Context:** The first product should find pull requests that raise the cost a lot. In a [simulation with saved costs](../predictor/v2/quick-mode.md#evidence), 30 jobs pointed to an increase of 50% as clear or possible in 97% of samples, and to one of 20% in 78%. Without any change, a "clear increase" was reported in at most 5%.
- **Alternative:** Always run at least 100 jobs. This is more precise, but costs about three times as much: about $2.50 to $9 instead of $0.75 to $2.60 for a code change in the applications of experiment 5. A change to a more expensive model costs more to check: $1.40 to $6.10 for 30 jobs.
- **Consequence:** Small changes are not measured, and an increase of 20% can be missed in applications with uneven costs. The report must say so.

### 27. Record the original's costs once, and again only when they are out of date
**2026-12-30**

- **Decision:** The customer records the cost of the whole job list once. Each pull request reuses this record as long as the free check finds that the code it starts from still sends the same to the model. Otherwise the comment says that the record is out of date and what the last recording cost, and predicts nothing. A person must start the new recording.
- **Context:** A pull request must be compared with the code it starts from. An old record would blame it for changes that others have merged since.
- **Alternatives:** Measure both versions for every pull request, which is always current but doubles the cost and needs another, untested estimator. Or never refresh the record, which is the cheapest but becomes wrong over time.
- **Consequence:** A pull request normally costs one sample. Before anything is paid, the free check tests every job of the paid sample and the most expensive other jobs. It can miss a change in the remaining ones, which then makes the current cost out of date, but not the measured difference. The design is in [GitHub Action](../architecture/github-action.md#recorded-costs).

### 28. Record costs with a second action, and keep one database on GitHub
**2026-12-31**

- **Decision:** A separate action, started by hand, records the costs. Its dollar limit counts for one configuration file and one commit, earlier starts included. It saves the database on GitHub, and each recording continues the one before it. The pull request action always compares with this record; its `original` input is removed.
- **Context:** [Decision 27](#27-record-the-originals-costs-once-and-again-only-when-they-are-out-of-date) needs a place to keep the record between workflow runs, and a clear approval to pay.
- **Alternatives:** A mode of the pull request action, in which one wrong setting could start paid recordings. A limit for each start, which would let repeated starts add up without a bound. Keeping `original` as a second way to compare, which is more to explain and test.
- **Consequence:** A repository has one recording workflow file. All recordings together count against the $75 limit of one database, until the record expires after 90 days. The command line can still compare with a fixed version. The design is in [GitHub Action](../architecture/github-action.md#recorded-costs).

### 29. Publish the source code
**2026-12-31**

- **Decision:** The repository will be made public, so that other teams can install the GitHub Action. It becomes public only after a check for private data, with an installation guide and a license, and after a final approval by the owner.
- **Context:** GitHub does not let other teams use an action from a private repository. The action also receives the customer's API key.
- **Alternative:** Show the results to three to five teams first and keep the code private. They could then not try it on their own application.
- **Consequence:** Anyone can read and reuse the code, within the license. Publishing cannot be fully undone. Paid features can still be offered separately later.

### 30. License the code under Apache 2.0
**2026-12-31**

- **Decision:** The code is published under the Apache License 2.0.
- **Context:** Early use and feedback matter more now than preventing copies.
- **Alternatives:** MIT is similar and shorter, but says nothing about patents. AGPL would make it harder to sell a modified copy as a service, but many companies do not allow it.
- **Consequence:** Companies can use the code without a special agreement. A competitor may also use and sell it. Later versions could have another license, but published ones keep this one.

### 31. Let a customer set the total spending limit
**2026-12-31**

- **Decision:** Both actions have an input `total-dollars`, the limit of everything in the customer's database. It is $75 if not given. The limit of Foresight's own project stays $75.
- **Context:** The $75 limit was approved for this project. A [customer](#29-publish-the-source-code) pays with their own key, and one recording of a large job list can need more.
- **Alternatives:** No total limit, so that repeated recordings could add up without a bound. Keeping $75 for everyone, which would stop larger applications.
- **Consequence:** A customer who raises it must do so in both workflows, because it is not saved in the database. The command line accepts it only in GitHub Actions, and no value switches the check off.

---

## Superseded decisions

| Earlier decision | Replaced by | Reason |
|---|---|---|
| Test only changes of model, with the price ratio as the baseline | [2](#2-measure-the-changed-application), [7](#7-correct-a-simple-estimate-with-a-sample) | Success with model changes would not show that prompt and code changes can be predicted |
| Require a smaller error than the simple estimate in every version | [11](#11-judge-improvement-on-average) | One version could decide the result by chance |
| Spending limit of $20, with batch processing | [14](#14-enforce-a-fixed-spending-limit) | The full experiment needed about $32 at standard prices |
| Spending limit of $35 | [14](#14-enforce-a-fixed-spending-limit) | A test on a real application needs paid runs |
| Deliver Foresight as a GitHub App, with replays in the customer's GitHub Actions environment | [25](#25-deliver-the-first-product-as-a-github-action) | An App needs a hosted service, which is not justified before there are users |
| Always run a fixed number of jobs | [8](#8-choose-the-sample-size-by-measuring) | No fixed number suited every application |
| Apply the 10% target to the jobs not run, and never run more than half of a list | [9](#9-apply-the-target-to-the-whole-list) | More jobs could make the target harder to reach, and the half-list rule increased the error for the whole list |
