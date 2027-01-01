# Project plan

| | |
|---|---|
| **Status** | Approved. The prediction engine, the integration with external applications and eight evaluations are complete |
| **Last updated** | 2027-01-01 |
| **Next step** | Step 5 of the [first product](#first-product): feedback from teams that try version 0.1.0. The [GitHub Action](../architecture/github-action.md) [works on GitHub](../architecture/github-action.md#tested-on-github) with a very small application. Research on the prediction method is paused until there is feedback from users |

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
| **5. Build the first product** | Report the cost effect of a pull request as a comment | **In progress:** see [below](#first-product) |
| **6. Learn from use** | Improve samples and ranges from past predictions | Not started |
| **7. Predict cost per user** | Estimate average cost per end user from cost records | Not started |

Each stage depends on the results of the earlier ones.

## First product

For each pull request, Foresight answers three questions in one comment: *does it change what is sent to the model, why, and what will it cost?*

```mermaid
flowchart LR
    PR["Pull request"] --> Free["Static analysis and<br/>free replay or rehearsal"]
    Free --> AI["AI analysis (optional):<br/>second opinion and reason"]
    AI --> Q{"Any change?"}
    Q -->|"no"| Report["Comment on the<br/>pull request"]
    Q -->|"yes"| V2["Version 2 with a<br/>sample of paid runs"] --> Report
```

- **The AI never supplies a cost figure.** It explains the change and warns if it disagrees with the free check. Without it, everything else still works.
- **If neither finds a change, no sample is run.** The comment then says that no change was found in the tested jobs, not that there is none.

| Step | Result | API cost |
|---|---|---|
| **1. Check** (built) | [One command](../architecture/external-apps.md#checking-a-change-for-free) compares two versions with the free methods and gives the AI's reason. The AI's part has been tested with simulated answers only | $0 so far, a few cents for a trial of the AI's part |
| **2. Report** (built) | [One command](../architecture/external-apps.md#one-report-for-a-pull-request) writes the check and version 2's prediction as one Markdown comment. It was run from start to end on the six changes of experiment 5 | $0, with saved runs |
| **3. GitHub Action** (built) | The report appears as [one comment](../architecture/github-action.md) and is updated with each new commit. A second workflow, started by hand, [records the current costs](../architecture/github-action.md#recorded-costs), from which the comment predicts. Tested with simulated replies and a stand-in for GitHub | $0 |
| **4. Demonstration** (done with a small application) | A very small application in a private repository: recording, an early stop, and three pull requests. [Everything worked](../architecture/github-action.md#tested-on-github). It does not show how accurate the prediction is. A pull request of PR-Agent or PaperQA in a private copy can follow | $0.11 of the $0.60 approved |
| **5. Release** (in progress) | The code [is public](../decisions/decisions.md#29-publish-the-source-code) since 2027-01-01, as version 0.1.0. The [installation guide](../guide/installation.md) is written, and the files and their history hold no keys or private data. The license is Apache 2.0. A customer can [set the total spending limit](../decisions/decisions.md#31-let-a-customer-set-the-total-spending-limit). Next: feedback from three to five teams | $0 |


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
- Naming the individual AI calls that a code change affects. The first product says which tested jobs change, not which calls. Prototypes were accurate in [experiment 7](../experiments/07-code-impact/results.md) and [experiment 8](../experiments/08-agent-code-impact/results.md), but are not part of the product
- Importing customers' records. An importer for OpenTelemetry, a common standard for application records, exists
- A hosted GitHub App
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
| Spent | $73.19 |
| Remaining | $1.81 |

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
