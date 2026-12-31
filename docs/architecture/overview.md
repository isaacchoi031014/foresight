# Architecture

This document describes the parts of Foresight that exist today and the design of the planned product.

## Overview

```mermaid
flowchart LR
    App["Application<br/>original and changed"] --> Gateway
    Runner["Job runner"] --> App
    Gateway --> Guard{"Spending guard"}
    Guard -->|"within limit"| API["Model provider"]
    Guard -->|"over limit"| Stop["Blocked"]
    API --> Ledger[("Ledger")]
    Ledger --> Trace["Common trace format"]
    Public["Public records"] --> Importers --> Trace
    Trace --> Baseline["Simple estimate"] --> Predictor
    Trace -->|"measured jobs"| Predictor
    Predictor -->|"next jobs to run"| Runner
    Predictor --> Report
```

The predictor works on job identifiers, estimates and measured costs. It contains no logic for a particular application, provider or type of change.

## Terms

| Term | Meaning |
|---|---|
| **Request** | One call to a model |
| **Trace** | The record of one completed task, which may contain several requests |
| **Job** | The smallest unit that can be run again on its own: a trace, or a whole conversation when later steps depend on earlier ones |
| **Version** | The application before a change (the original) or after it |
| **Simple estimate** | The expected cost of a job if token usage does not change, at the new prices |
| **Rehearsal** | A free run against a simulated provider, which shows how the size of the requests changes |
| **Drift** | A job that no longer fits its recorded inputs, because the changed application behaved differently |

## Components

### Prediction engine: `src/foresight/`

| Module | Responsibility |
|---|---|
| [`gateway.py`](../../src/foresight/gateway.py) | Local server between an external application and the provider |
| [`runner.py`](../../src/foresight/runner.py), [`versions.py`](../../src/foresight/versions.py), [`app_config.py`](../../src/foresight/app_config.py) | Install each version, run its jobs and read its configuration |
| [`confine.py`](../../src/foresight/confine.py) | Confines applications that run commands written by a model |
| [`rehearsal.py`](../../src/foresight/rehearsal.py), [`simulated.py`](../../src/foresight/simulated.py) | Free runs against a simulated provider, which can also call an agent's tools |
| [`recorded.py`](../../src/foresight/recorded.py) | Free runs that receive recorded real answers. Used by the check and in [experiment 8](../experiments/08-agent-code-impact/results.md) |
| [`check.py`](../../src/foresight/check.py), [`compare.py`](../../src/foresight/compare.py), [`tracing.py`](../../src/foresight/tracing.py) | The [free check](external-apps.md#checking-a-change-for-free): runs both versions, compares what they send and records which functions ran |
| [`check_explain.py`](../../src/foresight/check_explain.py), [`check_report.py`](../../src/foresight/check_report.py) | The AI's optional explanation of the check, and the report as text and Markdown |
| [`recorder.py`](../../src/foresight/recorder.py) | The only module that sends paid requests. Saves every answer |
| [`ledger.py`](../../src/foresight/ledger.py) | Stores requests, answers and costs, and enforces the spending limit |
| [`trace.py`](../../src/foresight/trace.py), [`importers/`](../../src/foresight/importers/) | The common format for jobs and requests, and readers for the ledger, OpenTelemetry and public datasets |
| [`baseline.py`](../../src/foresight/baseline.py) | Calculates the simple estimate from recorded tokens |
| [`predictor_v2.py`](../../src/foresight/predictor_v2.py) | Current predictor: chooses the jobs, decides when to stop, and calculates the prediction and range |
| [`predictor_v3.py`](../../src/foresight/predictor_v3.py) | Version 3, tested and [not adopted](../predictor/v3/comparison.md). Kept so that the comparison can be repeated |
| [`predictor_v5.py`](../../src/foresight/predictor_v5.py), [`change_analysis.py`](../../src/foresight/change_analysis.py) | AI-guided sampling, tested and [not adopted](../experiments/06-ai-guided-sampling/results.md) |
| [`code_impact.py`](../../src/foresight/code_impact.py), [`impact_analysis.py`](../../src/foresight/impact_analysis.py), [`path_trace/`](../../src/foresight/path_trace/) | Reduce a code change to the relevant lines, record which functions each job executes, and ask the AI which jobs are affected. Used in [experiment 7](../experiments/07-code-impact/results.md) |
| [`predictor_v6.py`](../../src/foresight/predictor_v6.py) | Prediction with this analysis, tested and [not adopted](../experiments/07-code-impact/results.md) |
| [`predictor.py`](../../src/foresight/predictor.py) | Version 1, kept unchanged for comparison |
| [`app_predict.py`](../../src/foresight/app_predict.py) | Connects these parts and writes the report |
| [`verdict.py`](../../src/foresight/verdict.py), [`pr_report.py`](../../src/foresight/pr_report.py) | The result of a prediction under the [quick-mode rule](../predictor/v2/quick-mode.md), and the [pull request comment](external-apps.md#one-report-for-a-pull-request) |
| [`recording.py`](../../src/foresight/recording.py) | [Recorded costs](github-action.md#recorded-costs): records the cost of every job on one commit, and tests at no cost whether the record applies to a pull request |
| [`github_comment.py`](../../src/foresight/github_comment.py), [`action.yml`](../../action.yml) | The [GitHub Action](github-action.md): keeps the report as one comment on the pull request |
| [`github_artifact.py`](../../src/foresight/github_artifact.py), [`record/action.yml`](../../record/action.yml) | Records current costs on GitHub, saves the database there and fetches it safely |
| [`redact.py`](../../src/foresight/redact.py) | Takes logins and the home folder out of error text |
| [`evaluate.py`](../../src/foresight/evaluate.py), [`grader.py`](../../src/foresight/grader.py) | Compare predictions with actual costs over repeated random samples |

### Other code

- **`apps/`** contains the configuration, job lists and driver scripts of the [external applications](external-apps.md).
- **`src/test_app/`** contains the four applications of [experiment 1](../experiments/01-internal-apps/protocol.md).
- **`src/validation/`** contains the commands for experiments 2 to 8 and for the comparison of version 3. Each experiment checks the data before any cost is shown, and checks or records the code version.

## Spending control

1. Paid requests are disabled by default and need an approved amount.
2. Before each request, including automatic retries, the guard reserves its highest possible cost.
3. If the reservation could exceed the limit, the request is blocked and progress is saved.
4. After the reply, the reservation is replaced by the actual cost. Cache reads and writes are priced separately.

Amounts are stored as whole billionths of a dollar, which avoids rounding errors. The limit is based on the history in `data/foresight.db`, so this file must never be deleted.

The total limit of Foresight's own project is **$75**. No configuration file and no normal command raises it. This is a guard against mistakes, with exceptions: setting `GITHUB_ACTIONS` by hand allows `--total-limit`, and any step of a GitHub workflow can call the command. The project's own runs on GitHub use a separate database, so there the $75 holds by procedure, not by the code. A customer of the [GitHub Action](github-action.md#the-total-limit) sets the limit of their own database with `total-dollars`, which is also $75 if not given.

## Planned product

*This section describes a design. The [free check](external-apps.md#checking-a-change-for-free), the [report](external-apps.md#one-report-for-a-pull-request) and the [GitHub Action](github-action.md), with the recording of current costs, have been built and tried on GitHub with a very small application.*

```mermaid
flowchart TB
    PR["Pull request"] --> Detect
    subgraph Customer["Customer's GitHub Actions environment"]
        Detect["Find affected AI calls"] --> Sampler["Choose jobs"]
        Logs[("Recorded jobs")] --> Sampler
        Sampler --> Replay["Run with simulated tools"]
        Replay --> Predict["Predictor"]
    end
    Predict -->|"numbers only"| App["GitHub Action"]
    App --> Comment["Comment on the pull request"]
```

A pull request would receive a comment like this one. The figures are invented:

> **Foresight: this change is expected to raise monthly API cost by about 54%**
>
> | | Current | Predicted | 90% range |
> |---|---|---|---|
> | Monthly cost | $2,000 | $3,080 | $2,900 to $3,260 |

**Privacy.** Jobs run in the customer's own environment. Code, records and API keys stay there, and only numerical results leave it.

**Learning from use.** A later version could compare its predictions with actual costs after release. Three principles apply:
- A learned method replaces the current one only if it is more accurate on changes it has not seen.
- With little history, predictions rely on the sample.
- Each customer's history is used only for that customer.

## Open problems

- **Safe replay** of agents whose tools act on real systems
- **Automatic detection** of the AI calls affected by a code change, beyond the applications tested in experiments [7](../experiments/07-code-impact/results.md) and [8](../experiments/08-agent-code-impact/results.md)
