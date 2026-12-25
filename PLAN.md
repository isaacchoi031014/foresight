# Project plan

| | |
|---|---|
| **Status** | Approved on 2026-12-23. The first experiment passed. The independent validation is complete and did **not** pass: 3 of 14 comparisons met the first criterion, and 12 were required. See [docs/validation-results.md](docs/validation-results.md). Predictor v2 **passed** its holdout test, on lists of about 100 jobs and with a target for the whole list. See [docs/holdout-results.md](docs/holdout-results.md). It also **passed narrowly** on lists of 500 jobs, running 100 of them. See [docs/long-list-results.md](docs/long-list-results.md) |
| **Last updated** | 2026-12-25 |
| **Next step** | The owner decides how to continue. The main open questions are changes to prompts and code in real applications, and whether potential users need the product |

## Objective

The first version of Foresight answers one question:

> When an application is changed, can Foresight predict the new cost more accurately than a simple estimate?

The change may affect the model, the prompt or the code. Foresight does not need to understand the change itself. It runs the same jobs on the complete application before and after a pull request, however many changes the pull request contains, and compares the costs.

Reading the code can show what changed, but not how long the new answers will be or how one step will affect the next. For this reason, Foresight **runs the changed application** on a sample of jobs and measures the actual cost. Saved answers are used only when a request is exactly the same as an earlier one.

The **simple estimate** counts the new input for free, applies the current prices and assumes that answers keep their original length. For a model switch, this is close to multiplying by the price ratio. Foresight must perform better to be useful.

## Terms

| Term | Meaning |
|---|---|
| **Request** | One call to an AI model |
| **Trace** | The full record of completing one task, which may include several requests |
| **Session** | A group of related traces, such as a conversation |
| **Run** | One actual execution of a job |
| **Version** | The application before a change (the original) or after one or more changes |
| **Job** | The smallest unit that can be replayed on its own: usually a trace, or a full session when later steps depend on earlier ones |
| **Token** | A small piece of text, used by providers to measure and charge for usage |
| **Drift** | A replayed job no longer matching its recorded inputs because the changed application behaved differently |

## Scope

**Included**
- Predicting the cost of a known change to the model, prompt or code
- Five individual changes and one combined change, listed in [docs/experiments.md](docs/experiments.md#changes-tested)
- Four application types: single-turn, pipeline, chatbot and agent
- Python applications and Claude models

**Postponed until the experiment succeeds**
- Detecting which AI calls are affected by a code change
- Importing records from customers' systems. Importers for public datasets and OpenTelemetry, a common standard for application records, are built for the independent validation
- The GitHub App
- Predicting the average cost per end user from cost records supplied by a customer. The records would need a user ID, date, model and token counts. Any machine learning method must first be shown to be more accurate than a simple average

**Not planned for this version**
- Predicting the cost of new features that have no recorded jobs
- Predicting changes in the number of users or how they use the application
- Testing on real customer applications
- Applications written in other languages
- Correcting predictions using costs observed after release
- A dashboard or browser extension

## Design

```
Record  ->  Replay  ->  Predict  ->  Grade
  paid        paid        free        free
```

| Component | Responsibility |
|---|---|
| **Test application** | Provides the four application types used in the experiment |
| **Recorder** | Saves every request, response and cost |
| **Replayer** | Runs recorded jobs on a changed version and flags drift |
| **Spending guard** | Blocks any call that could exceed the budget |
| **Predictor** | Corrects the simple estimate using a small sample, and gives a range |
| **Grader** | Compares Foresight and the simple estimate with the actual cost |

When a chatbot job is replayed, the recorded customer messages are reused, while the changed application writes its own replies.

The agent uses simulated tools and a fictional order database that resets before each job, so replaying a job cannot affect a real system.

## Tools

| Tool | Purpose |
|---|---|
| Python 3.12 | Programming language |
| uv | Installs Python and manages project libraries |
| Anthropic Python library | Calls Claude and reports token usage |
| SQLite | Stores requests, responses and costs in a local file |
| NumPy | Performs the statistical calculations |
| pytest | Runs automated tests using simulated AI replies |
| pyarrow (optional) | Reads the Exgentic files, which use the Parquet format. Needed only for the independent validation |

uv and Python 3.12 are installed. Access to the Anthropic API was confirmed on 2026-12-23 using free requests.

## Budget

- **Hard limit:** $35, raised from $20 by the owner
- **Expected cost:** the evaluation is complete. It cost $33.41 in total, including $31.55 for the full experiment

The 25 single-turn jobs contain 282,551 input tokens, measured with free requests. Running them on all seven versions is estimated to cost about $6, assuming typical answer lengths. The first live check suggests that the pipeline costs more, perhaps $12 for 25 jobs on all versions, because it writes more text. The four largest documents account for about half of the single-turn input.

The 25 agent jobs would send about 376,000 input tokens on the original version, measured with free requests and assuming one tool call per request. Running them on all seven versions is roughly estimated to cost $8. In the live check, one of the two jobs used fewer requests than assumed, so the actual cost may be somewhat lower.

Running all 100 jobs once on the original version is estimated to cost $3.60, and on all seven versions about $34. These are rough estimates made before the pilot. Using the pilot results, the estimate for all seven versions is about $32 at standard prices.

The full experiment used the standard service at standard prices. About $1.59 remains below the limit. See [decision 26](docs/decisions.md#26-higher-limit-and-standard-service).

Before each call, the spending guard reserves the highest possible cost of that call. If the call could exceed the limit, the guard blocks it, saves progress and reports the remaining work. Paid calls are disabled by default.

The limit is enforced through the spending history in `data/foresight.db`, which must not be deleted. A spending limit in the Anthropic Console is recommended as a second safeguard.

## Build order

| Step | Work | Expected API cost |
|---|---|---|
| 1 | Set up the project; build the recorder and spending guard | $0 |
| 2 | Complete the single-turn application from start to finish | A few cents |
| 3 | Add the pipeline, chatbot and agent, in that order | A few cents |
| 4 | Build the predictor and grader; test them on artificial data with known answers | $0 |
| 5 | Run the pilot | About $1 |
| **Review** | Examine actual costs and variation; choose the number of jobs | |
| 6 | Run the full experiment | About $31, within the $35 total limit |
| 7 | Grade the results and write the report | $0 |
| **Review** | Decide whether to continue developing Foresight | |
| 8 | If successful, add code-change detection, record imports and the GitHub App | To be decided |

Every paid step requires the owner's approval. Each step is tested and reviewed before the next begins.

## Limitations

- The test application and its traffic are designed by us. Good results would be encouraging, but would not prove accuracy on real applications.
- Predictions are compared with replayed cost, not with the behavior of real users after a change.
- The experiment shows whether Foresight can predict the cost of a known change. It does not show whether Foresight can find the affected parts of an application automatically.
- Success on these six versions would not prove accuracy for every possible change.
- With about 25 jobs per application type, results for each type will be approximate.
- The sample is a large share of a small experiment, so significant savings for larger customers remain an expectation.
- The added checking step reuses original answers where the requests are the same, so its cost is easier to predict than in real use.
- No switch to a cheaper model is tested.
- Prompt caching, a discount for repeated text, is disabled. Applications that use it may see different costs.
- Safe replay of agents connected to real systems remains unsolved.
- Demand has not been tested with potential customers.

## Future product

If the experiment succeeds, Foresight will become a GitHub App that comments on pull requests with the predicted cost. Replays will run in the customer's own GitHub Actions environment and return only numerical results. Customer code, records and API keys will not be sent to Foresight's servers.

A later version may learn from its own past predictions by comparing each one with the actual cost after release. This history could help it choose which jobs to run, use the results of similar changes, set more reliable ranges and warn when a change is unfamiliar. A learned method will replace the current one only if it is more accurate on changes it has not seen. Each customer's history will be used only for that customer.
