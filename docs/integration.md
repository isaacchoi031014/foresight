# Integration with real applications

**Status:** Proposed on 2026-12-25. Nothing in this document has been built.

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
- **Prompt caching.** Real applications use it, so cache reads and writes must be recorded and priced. The present guard rejects caching.
- **Streaming.** Answers sent in small pieces must be supported and their final token counts recorded.
- **Side effects.** Only applications that read input and return output are supported. Applications that send messages or change databases are outside the scope of this version.
- **Untrusted code.** An external application runs code written by others. Each version is pinned to a commit and runs with a temporary home folder and without the user's credentials. This limits accidents, but is not a full security barrier.
- **Failures.** Failed and incomplete jobs keep their actual cost and are reported.

## First application: PR-Agent

[PR-Agent](https://github.com/The-PR-Agent/pr-agent) is a widely used open-source tool that reviews pull requests with an LLM.

| Requirement | PR-Agent |
|---|---|
| Written in Python, with a permissive license | Yes, MIT |
| Can run one job without side effects | Yes. Its plain-diff mode reads a file and writes a file, without access to a code host |
| Works with another API address | Its code lists `ANTHROPIC_BASE_URL`; to be confirmed by running it |
| Has real changes to prompts and logic | Yes. Many prompt changes are recorded in 2026 |
| Realistic jobs are available | Yes. Any public code change can be reviewed |

**Alternatives considered**
- **paper-qa** (Apache-2.0) answers questions about scientific papers. It would test retrieval, but its prompt file has changed only once since June 2026.
- **DocETL** (MIT) runs document pipelines. The pipelines are written by its users, so changes to its code are less typical of an LLM application. It is a good second application.
- **mini-SWE-agent** (MIT) was already used in the long-list test.

**Limits of this choice.** PR-Agent sends only a few requests for each job. It does not test long agent sessions or conversations. One application cannot show that Foresight works for others.

## Test plan

### Changes

The changes come from PR-Agent's own history or settings, so that they are not designed to suit Foresight:

| Kind | Source |
|---|---|
| **No change** | The same version twice, to measure normal variation |
| **Model** | The same commit with another supported Claude model |
| **Prompt** | A commit that changes the review prompt, such as `cc014f5f`, which asks for a fix with each finding |
| **Logic** | A commit that changes how the request is prepared |

A written rule for selecting commits, the jobs and the pass criteria will be fixed before any cost is measured.

### Stages

| Stage | Work | API cost |
|---|---|---|
| **A. Build** | Gateway, version manager, runner and report, tested with a simulated provider | $0 |
| **B. Dry run** | Run the real PR-Agent versions against the simulated provider, to confirm the connection and count requests | $0 |
| **C. Cost check** | Run about 5 jobs with the real model | To be approved |
| **D. Main test** | Run all jobs on all versions, then grade the predictions | To be approved, after stage C |

Grading needs the actual cost of every job on every version. This makes the test much more expensive than normal use, in which only a sample is run. The remaining budget is **$16.59**. If a job costs about $0.03, 100 jobs on four versions would cost about $12. This figure is an assumption, and stage C will replace it. The number of jobs or changes will be reduced if necessary.

## Outside the scope of the first version

- Providers other than Anthropic, and languages other than Python
- Automatic selection of affected jobs from the code change
- Sessions with several users, and cost per user
- The GitHub App
- A learning engine

## Open points

1. Commit `cc014f5f` lists Claude Sonnet 5.5 and Opus 5.5 as supported, but not Sonnet 5.6. Do the other selected versions support the same models?
2. How much does an identical job vary in cost? If it varies widely, more jobs or repeated runs are needed.
3. Which public code changes should be used as jobs, and are their licenses suitable?
