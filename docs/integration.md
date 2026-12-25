# Integration with real applications

**Status:** Built on 2026-12-25 and checked with a simulated provider. The first paid test is described in [agent-apps-test.md](agent-apps-test.md).

## Goal

Foresight has so far predicted costs from prepared records. The next step is to connect it to an application written by someone else and to run a real code change:

> One external application, a list of jobs and two Git versions go in. One command produces a cost prediction report.

This first version is deliberately narrow: one Python application, one model provider, and a command that runs one job at a time.

## Overview

```mermaid
flowchart LR
    Config["foresight.toml<br/>command, jobs, versions"] --> Runner["Job runner"]
    Runner --> Old["Original version"]
    Runner --> New["Changed version"]
    Old --> Gateway
    New --> Gateway["Gateway<br/>records and limits spending"]
    Gateway --> API["Model provider"]
    Gateway --> Ledger[("Ledger")]
    Ledger --> Predictor["Predictor v2"]
    Predictor -->|"next jobs to run"| Runner
    Predictor --> Report
```

| Component | Responsibility | Status |
|---|---|---|
| **Gateway** | Passes requests from the application to the provider, records them and enforces the spending limit | New |
| **Version manager** | Prepares a separate copy and environment for each Git version | New |
| **Job runner** | Runs one job of one version in its own process, with a time limit | New |
| **Report** | Shows the predicted change, the range, the cost of the analysis and the risks | New |
| **Ledger, common trace format, predictor** | Store costs, describe runs and predict | Exist; the ledger needs additions |

## Main design choices

### 1. Connect through a gateway

The gateway is a small local server between the application and the provider. The application is connected by changing one setting, the API address (`ANTHROPIC_BASE_URL`), and its code is not modified.

| Option | Advantage | Disadvantage |
|---|---|---|
| **Gateway (recommended)** | No code change, works with any framework that allows another address, and every request passes the spending guard | Must support each provider's request format |
| SDK or wrapper | Can record details inside the application | Requires code changes and a version for each language |
| OpenTelemetry records | Uses an existing standard | Records requests but cannot limit spending or replay jobs |

An SDK can be added later for applications whose address cannot be changed. OpenTelemetry remains useful for importing production records.

### 2. Give each job its own address

The runner starts each job with a unique address, such as `http://127.0.0.1:8700/run/<id>`. The gateway therefore knows which job and version a request belongs to, even when several requests are sent at once. The application does not need to report a job or session number.

### 3. Record inputs as well as costs

Token counts are enough to calculate a cost, but not to run a job again. A job therefore consists of an identifier and everything needed to repeat it, such as an input file and options.

### 4. Keep the API key in the gateway

The application receives a placeholder key. Only the gateway holds the real credentials, so model requests cannot bypass the spending guard.

## Data

The existing [trace format](../src/foresight/trace.py) stays the common structure. The following is recorded for each run:

| Record | Fields |
|---|---|
| **Version** | Git commit, settings, and a fingerprint of the installed libraries |
| **Job** | Identifier, input files, options |
| **Run** | Job, version, start and end time, exit status, whether a time limit was reached |
| **Request** | Run, order, model, input, output and cached tokens, cost, stop reason, status, full request and answer |

These records are also the raw material for a later learning engine. It should be considered only after enough real changes have been collected, and must be more accurate than both version 2 and a plain average on changes it has not seen.

## Process

1. Prepare both versions in separate folders and environments.
2. Obtain the original cost of every job from existing records. If there are none, run the original version once.
3. Calculate the simple estimate for every job.
4. Let predictor version 2 choose jobs. Run them on the changed version until it stops.
5. Write the report: predicted total and change, 90% range, number of jobs run, cost of the analysis, failed jobs and the risk of rare, expensive jobs.

## Spending and safety

- **Spending guard.** Every request reserves its highest possible cost before it is sent, including each automatic retry by the application. Requests that cannot be priced are refused with a clear message.
- **Prompt caching.** Cache reads and writes are recorded and priced separately.
- **Streaming.** Answers sent in small pieces are not supported yet. Such requests are refused.
- **Side effects.** Only applications that read input and return output are supported. Applications that send messages or change databases are outside the scope of this version.
- **Untrusted code.** An external application runs code written by others. Each version is pinned to a commit and runs with a temporary home folder and without the user's credentials. This limits accidents, but is not a full security barrier. An application that runs commands written by a model, such as gptme, is also confined to the folder of its job by macOS.
- **Failures.** Failed and incomplete jobs keep their actual cost and are reported.

## Applications

### PR-Agent

[PR-Agent](https://github.com/The-PR-Agent/pr-agent) is a widely used open-source tool that reviews pull requests with an LLM.

| Requirement | PR-Agent |
|---|---|
| Written in Python, with a permissive license | Yes, MIT |
| Can run one job without side effects | Yes. Its plain-diff mode reads a file and writes a file, without access to a code host |
| Works with another API address | Its code lists `ANTHROPIC_BASE_URL`; to be confirmed by running it |
| Has real changes to prompts and logic | Yes. Many prompt changes are recorded in 2026 |
| Realistic jobs are available | Yes. Any public code change can be reviewed |

**Alternatives considered**
- **DocETL** (MIT) runs document pipelines. The pipelines are written by its users, so changes to its code are less typical of an LLM application. It is a good second application.
- **mini-SWE-agent** (MIT) was already used in the long-list test.

**Limits of this choice.** PR-Agent sends only one request for each job. Two agents were therefore added:
- **gptme** (MIT), a coding agent that edits files and runs tests
- **PaperQA** (Apache-2.0), an agent that searches papers and answers questions

## Test plan

Three applications are tested together: PR-Agent, gptme and PaperQA. The jobs, changes, spending rules and pass criteria were fixed before any cost was measured. They are defined in [agent-apps-test.md](agent-apps-test.md) and [pr-agent-test.md](pr-agent-test.md).

## Outside the scope of the first version

- Providers other than Anthropic, and languages other than Python
- Automatic selection of affected jobs from the code change
- Sessions with several users, and cost per user
- The GitHub App
- A learning engine
