# External applications

This document describes how Foresight runs an application written by others, without changes to its code. It was tested with PR-Agent, PaperQA and gptme in [experiment 5](../experiments/05-pr-agent-paperqa-gptme/results.md).

## Usage

One command takes an application, a list of jobs and two versions, and produces a cost report:

```bash
uv run python -m foresight predict --config apps/pr-agent.toml --original original --changed prompt-change
```

1. Each version is installed from its Git commit into a separate folder and environment.
2. The original's cost of every job is read from saved runs. The original must be run first if there are none.
3. The simple estimate is calculated for every job, with a rehearsal if the configuration asks for one.
4. The predictor chooses jobs, which are run on the changed version until the prediction is close enough or a limit is reached.
5. The report gives the predicted change, the 90% range, the cost of the analysis, failed jobs, and the risk of rare, expensive jobs.

## Design choices

**Connection through a gateway.** The application is connected by changing one setting, the address of the API (`ANTHROPIC_BASE_URL`).

| Option | Advantage | Disadvantage |
|---|---|---|
| **Gateway (chosen)** | No change to the code, works with any framework that allows another address, and every request passes the spending guard | Must support each provider's format |
| SDK or wrapper | Can record details inside the application | Needs code changes, and a version for each language |
| OpenTelemetry records | Uses an existing standard | Cannot limit spending or run jobs again |

**A separate address for each job,** such as `http://127.0.0.1:8700/run/<id>`. The gateway therefore knows which job a request belongs to, even when jobs run at the same time.

**Credentials stay in the gateway.** The application receives a placeholder key, so its model requests cannot bypass the spending guard.

## Safety

- Each version is fixed to a commit, and runs with a temporary home folder and without the user's credentials. This limits accidents, but is not a full security barrier.
- An application that runs commands written by a model is confined by macOS to the folder of its job, without internet access.
- Only applications that read input and return output are supported, not those that send messages or change databases.
- Failed and incomplete jobs keep their actual cost and are reported.

## Current restrictions

Python applications and Anthropic models only. Streamed answers are refused.
