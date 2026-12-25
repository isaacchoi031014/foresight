# Architecture

This document describes the parts of Foresight that exist today and the design of the planned product.

## Overview

```mermaid
flowchart LR
    Apps["Application<br/>original and changed"] --> Recorder
    Recorder --> Guard{"Spending guard"}
    Guard -->|"within limit"| API["Model provider"]
    Guard -->|"over limit"| Stop["Blocked"]
    API --> Ledger[("Ledger")]
    Ledger --> Trace["Common trace format"]
    Public["Public records<br/>OpenTelemetry"] --> Importers --> Trace
    Trace --> Baseline["Simple estimate"] --> Predictor
    Trace -->|"sampled jobs"| Predictor
    Predictor --> Grader
    Trace -->|"actual costs"| Grader
```

The predictor works on job identifiers, estimates and measured costs. It contains no logic for a particular application, provider or type of change.

## Terms

| Term | Meaning |
|---|---|
| **Request** | One call to a model |
| **Trace** | The record of one completed task, which may contain several requests |
| **Session** | Related traces, such as one conversation |
| **Job** | The smallest unit that can be replayed on its own: a trace, or a session when later steps depend on earlier ones |
| **Version** | The application before a change (the original) or after it |
| **Simple estimate** | The expected cost of a job if answers keep their recorded length, at the new prices |
| **Drift** | A replayed job that no longer fits its recorded inputs because the changed application behaved differently |

## Components

### Prediction engine: `src/foresight/`

| Module | Responsibility |
|---|---|
| [`recorder.py`](../src/foresight/recorder.py) | Sends requests and saves every answer. Identical requests reuse the saved answer unless a new run is requested |
| [`ledger.py`](../src/foresight/ledger.py) | Stores requests, answers and costs, and enforces the spending limit |
| [`trace.py`](../src/foresight/trace.py) | Defines the common format for jobs and requests |
| [`importers/`](../src/foresight/importers/) | Read the project's ledger, OpenTelemetry data and public datasets into the common format |
| [`baseline.py`](../src/foresight/baseline.py) | Calculates the simple estimate from recorded tokens |
| [`predictor_v2.py`](../src/foresight/predictor_v2.py) | Current predictor. Chooses the sample, decides when to stop, and calculates the prediction and range |
| [`predictor.py`](../src/foresight/predictor.py) | Version 1, kept unchanged for comparison |
| [`evaluate.py`](../src/foresight/evaluate.py), [`grader.py`](../src/foresight/grader.py) | Compare predictions with actual costs over repeated random samples |
| [`locked.py`](../src/foresight/locked.py) | Prevents reserved test data from being read by accident |

### Sample applications: `src/test_app/`

Four small applications cover the main ways in which LLM costs arise:

| Type | Task | Source of uncertainty |
|---|---|---|
| **Single-turn** | Answer a question about a document | Length of the answer |
| **Pipeline** | Take notes, extract facts, write a report | Output of one step becomes input of the next |
| **Chatbot** | Handle a support conversation | Each message includes the conversation so far |
| **Agent** | Manage orders in a simulated shop | The model decides how many steps to take |

### Test commands: `src/validation/`

These commands grade the predictor on public records. Each checks the data, the code version and the job counts before any cost is shown.

## Spending control

1. Paid requests are disabled by default and need an approved amount.
2. Before each request, the guard reserves its highest possible cost.
3. If the reservation could exceed the limit, the request is blocked and progress is saved.
4. After the reply, the reservation is replaced by the actual cost.

Amounts are stored as whole billionths of a dollar, which avoids rounding errors. The limit is based on the history in `data/foresight.db`.

## Planned product

*This section describes a design. It has not been built.*

```mermaid
flowchart TB
    PR["Pull request"] --> Detect
    subgraph Customer["Customer's GitHub Actions environment"]
        Detect["Find affected AI calls"] --> Sampler["Choose jobs"]
        Logs[("Recorded jobs")] --> Sampler
        Sampler --> Replay["Replay with simulated tools"]
        Replay --> Predict["Predictor"]
    end
    Predict -->|"numbers only"| App["Foresight GitHub App"]
    App --> Comment["Comment on the pull request"]
```

A pull request would receive a comment like this one. The figures are invented:

> **Foresight: this change is expected to raise monthly API cost by about 54%**
>
> | | Current | Predicted | 90% range |
> |---|---|---|---|
> | Monthly cost | $2,000 | $3,080 | $2,900 to $3,260 |

**Privacy.** Replays are designed to run in the customer's own environment. Code, records and API keys stay there, and only numerical results leave it.

**Learning from use.** A later version could compare its predictions with actual costs after release. It could then choose better samples, set better ranges and recognize unfamiliar changes. Three principles apply:
- A learned method replaces the current one only if it is more accurate on changes it has not seen.
- With little history, predictions rely on the sample.
- Each customer's history is used only for that customer.

## Open problems

- **Safe replay** of agents whose tools act on real systems
- **Automatic detection** of the AI calls affected by a code change
- **Connection** of predictor version 2 to live replay. It has so far been used only with recorded data
