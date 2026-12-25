# Project plan

| | |
|---|---|
| **Status** | Approved. The prediction engine and four evaluations are complete. Integration with a real application is being designed |
| **Last updated** | 2026-12-25 |
| **Next step** | Review the [integration design](docs/integration.md), then build it with a simulated provider at no cost. Work on the prediction formula is paused |

## Objective

> When an application is changed, can Foresight predict its new API cost more accurately than a simple estimate?

The change may affect the model, the prompt, the code or all three. Foresight runs the changed application on a sample of jobs and predicts the cost of the full workload. See [Architecture](docs/architecture.md) for the design and terms.

## Progress

| Stage | Goal | Status |
|---|---|---|
| **1. Prove the method** | Predict cost changes on four purpose-built applications | Complete: [passed](docs/experiments.md#full-experiment) |
| **2. Validate independently** | Test the unchanged predictor on public records | Complete: [not passed](docs/validation-results.md) |
| **3. Improve the predictor** | Choose the number of jobs by measuring | Complete: [passed](docs/holdout-results.md) on lists of about 100 jobs, and [narrowly](docs/long-list-results.md) on about 500 |
| **4. Test real applications** | Predict actual prompt and code changes, without code specific to the application | In design: see [Integration](docs/integration.md) |
| **5. Build the GitHub App** | Detect affected calls, replay safely and comment on pull requests | Not started |
| **6. Learn from use** | Improve samples and ranges from past predictions | Not started |
| **7. Predict cost per user** | Estimate average cost per end user from cost records | Not started |

Each stage depends on the results of the earlier ones.

## Open questions

1. **Demand:** do teams with significant LLM costs want this prediction, and will they accept the cost of running a sample?
2. **Prompt and code changes:** is the method accurate for ordinary pull requests in real applications?
3. **Replay:** how can agents connected to real systems be run safely?
4. **Rare, expensive jobs:** how should the product present a risk that a sample cannot measure?

## Scope

**Included**
- Cost of a known change to the model, prompt, code or agent structure
- Single-turn applications, pipelines, chatbots and agents
- Live runs with Python applications and Claude models
- Analysis of recorded data from any provider

**Postponed**
- Automatic detection of the AI calls affected by a code change
- Importing customers' records. An importer for OpenTelemetry, a common standard for application records, exists
- The GitHub App
- Average cost per end user. A machine learning method must first be more accurate than a simple average

**Not planned for this version**
- Cost of new features without recorded jobs
- Changes in the number of users or how they use the application
- Live runs with applications in other languages
- A dashboard or browser extension

## Budget

| | Amount |
|---|---|
| **Hard limit** | **$50.00** |
| Spent | $33.41 |
| Remaining | $16.59 |

Every paid step needs the project owner's approval, and every paid request passes through the [spending guard](docs/architecture.md#spending-control). The remaining amount is reserved for stage 4.

## Tools

| Tool | Purpose |
|---|---|
| Python 3.12 | Programming language |
| uv | Installs Python and manages libraries |
| Anthropic Python library | Calls Claude and reports token usage |
| SQLite | Stores requests, answers and costs |
| NumPy | Performs the statistical calculations |
| pytest | Runs automated tests with simulated replies |
| pyarrow (optional) | Reads the Exgentic dataset |

## Working process

1. The method and pass criteria are written and reviewed before implementation.
2. Each step is tested and reviewed before the next begins. The predictor, graders and spending guard also receive a statistical or safety review.
3. Paid runs, results and failures are recorded in the [evaluation documents](docs/evaluation.md).
