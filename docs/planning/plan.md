# Project plan

| | |
|---|---|
| **Status** | Approved. The prediction engine, the integration with external applications and eight evaluations are complete |
| **Last updated** | 2026-12-26 |
| **Next step** | Decide with the project owner whether to correct the range of [version 6](../experiments/07-code-impact/results.md), build a first pull request comment or examine demand. Version 6 halved the error in one comparison but its range was too narrow in another. A new formula ([version 3](../predictor/v3/comparison.md)), [numerical job features](../predictor/v4/feature-check.md) and [AI-guided sampling](../experiments/06-ai-guided-sampling/results.md) gave no clear improvement |

## Objective

> When an application is changed, can Foresight predict its new API cost more accurately than a simple estimate?

The change may affect the model, the prompt, the code or all three. Foresight runs the changed application on a sample of jobs and predicts the cost of the full workload. See [Architecture](../architecture/overview.md) for the design and terms.

## Progress

| Stage | Goal | Status |
|---|---|---|
| **1. Prove the method** | Predict cost changes on four purpose-built applications | Complete: [passed](../experiments/01-internal-apps/results.md) |
| **2. Validate independently** | Test the unchanged predictor on public records | Complete: [not passed](../experiments/02-exgentic-tau2/results.md) |
| **3. Improve the predictor** | Choose the number of jobs by measuring | Complete: [passed](../experiments/03-holdout/results.md) on lists of about 100 jobs, and [narrowly](../experiments/04-swe-bench/results.md) on about 500. Four further ideas were tested and not adopted: [shrinkage](../predictor/v3/comparison.md), [job features](../predictor/v4/feature-check.md), [AI-guided sampling](../experiments/06-ai-guided-sampling/results.md) and [code impact analysis](../experiments/07-code-impact/results.md) |
| **4. Test real applications** | Predict actual prompt and code changes, without code specific to the application | Tested on three applications: [not passed](../experiments/05-pr-agent-paperqa-gptme/results.md). Connection worked for all three; PaperQA met every criterion, PR-Agent and gptme each missed one |
| **5. Build the GitHub App** | Detect affected calls, replay safely and comment on pull requests | Not started |
| **6. Learn from use** | Improve samples and ranges from past predictions | Not started |
| **7. Predict cost per user** | Estimate average cost per end user from cost records | Not started |

Each stage depends on the results of the earlier ones.

## Open questions

1. **Demand:** do teams with significant LLM costs want this prediction, and will they accept the cost of running a sample?
2. **Prompt and code changes:** is the method accurate for ordinary pull requests in real applications, and better than a simple estimate? The first test, with half of the jobs measured, met the 10% target but showed no consistent advantage
3. **Replay:** how can agents connected to real systems be run safely?
4. **Rare, expensive jobs:** how should the product present a risk that a sample cannot measure?

## Scope

**Included**
- Cost of a known change to the model, prompt, code or agent structure
- Single-turn applications, pipelines, chatbots and agents
- Live runs with Python applications and Claude models
- Analysis of recorded data from any provider

**Postponed**
- Automatic detection of the AI calls affected by a code change. Prototypes were accurate in [experiment 7](../experiments/07-code-impact/results.md) and [experiment 8](../experiments/08-agent-code-impact/results.md), but are not part of the product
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
| **Hard limit** | **$75.00** |
| Spent | $73.08 |
| Remaining | $1.92 |

Every paid step needs the project owner's approval, and every paid request passes through the [spending guard](../architecture/overview.md#spending-control).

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
3. Paid runs, results and failures are recorded in the [experiment documents](../experiments/README.md).
