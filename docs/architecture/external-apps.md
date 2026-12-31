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

## Checking a change for free

```bash
uv run python -m foresight check --config apps/pr-agent.toml --original original --changed prompt-change
uv run python -m foresight check --config apps/paper-qa.toml --base <commit> --head <commit>
```

`check` says whether a change alters what is sent to the model. It runs a few jobs twice on each version, with recorded answers if every chosen job has one, and with a simulated provider otherwise. A job that seems changed runs twice more. The result is printed and written as JSON and Markdown (`--json`, `--markdown`).

| Verdict | Meaning | Exit code |
|---|---|---|
| `changed` | At least one job sends something else | 0 |
| `no change found` | Every tested job sends the same | 0 |
| `partly checked` | No job changed, at least one is the same, and at least one could not be compared | 1 |
| `could not be checked` | No job could be compared | 1 |

Exit code 2 means that the command was used wrongly, and nothing was checked.

**Limits.** Only the tested jobs are covered. A job that behaves randomly cannot be compared, and an application that hides its own errors looks like one that ran normally. The check does not predict a cost.

`--explain` also asks the AI for a reason. It sends at most two paid requests, the second only if the first answer cannot be used, and needs `--paid`, `--approved-dollars` and `--experiment`. Without them, only a saved answer is used.

Set `simulated_tools = true` only for an application whose tools are safe to call with meaningless arguments. The rehearsal then calls its tools in three orders. Never set it for tools that run commands or change data.

## One report for a pull request

```bash
uv run python -m foresight report --config apps/pr-agent.toml --original original --changed prompt-change
```

`report --recorded` compares the pull request with [recorded costs](github-action.md#recorded-costs) instead of a version of the configuration, and `record` measures them.

`report` joins the check and the prediction into one Markdown comment (`--json`, `--markdown`). The original is a version named in the configuration. The changed one is another (`--changed NAME`), or a commit with the original's settings (`--head COMMIT`, a full hash). With `--head`, `--merge-base COMMIT` names the pull request's merge base; the comment then warns about [what the comparison leaves out](github-action.md#what-is-compared). The command does not post the comment; the [GitHub Action](github-action.md) does.

1. It runs the check. If every tested job sends the same, no sample runs, unless the AI (`--explain`) expects a change. Neither runs if every tested job fails on the changed version only and the answer cannot be the cause: it sent no request at all, or real recorded answers were replayed and it sent no request that the original had not sent.
2. Otherwise it predicts the cost. The default [quick mode](../predictor/v2/quick-mode.md) runs 30 jobs; `--mode precise` follows the normal rules of version 2.
3. The comment states one result: a clear or possible increase or decrease, no clear change, or no result. The wording is fixed in the [design](../predictor/v2/quick-mode.md#wording-of-the-result).

The exit code is 0 if there is a result, including "no change found", 1 if there is none, and 2 if the command was used wrongly. Without `--paid`, only saved answers are used, so a missing run ends as "no result". `--paid`, `--approved-dollars` and `--experiment` work as in `predict` and also cover `--explain`. The comment and the JSON always state what the command newly spent, also when it ends early. With `--paid`, it is refused before anything runs if no job has a recorded original run.

The sampled jobs depend on the changed version unless `--seed` is given. The [GitHub Action](github-action.md) uses `--recorded` and passes a seed fixed for the pull request, so that new commits are measured on the same jobs. With `--allow-missing-database`, and without `--paid`, a missing main database is not an error: the check runs, and no cost is predicted.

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
- An application that runs commands written by a model is confined by macOS to the folder of its job, without internet access. It cannot run on Linux.
- Only applications that read input and return output are supported, not those that send messages or change databases.
- Failed and incomplete jobs keep their actual cost and are reported.

## Current restrictions

Python applications and Anthropic models only. Streamed answers are refused.
