# GitHub Action

The action runs [`foresight report`](external-apps.md#one-report-for-a-pull-request) in the customer's own workflow and keeps the result as one comment on the pull request ([decision 25](../decisions/decisions.md#25-deliver-the-first-product-as-a-github-action)). It consists of [`action.yml`](../../action.yml) and an [example workflow](../examples/foresight-workflow.yml).

**Status.** Built and tested with a local stand-in for GitHub and simulated AI replies. It has not run on GitHub. The commands for [recorded costs](#recorded-costs) are built, but the action does not use them yet, so it answers with the free check only and pays nothing.

## Setup

1. Add a configuration file for the application ([External applications](external-apps.md)). A version named in it, `original` by default, is what each pull request is compared with. `repository = "."` means the checked-out repository, if the file is in its root. A private repository works only this way, because Foresight's `git` has no credentials. The configuration's `name` must be unique in the repository, or two applications share one comment.
2. Copy the example workflow to `.github/workflows/` and replace every placeholder with a full commit hash that you have checked. Keep `fetch-depth: 0`: the original version and the merge base are older commits.

**Container jobs** are not tested. If the checkout belongs to another user than the job, `git` refuses it ("detected dubious ownership"). Setting `safe.directory` does not help Foresight's own `git` commands, which ignore the user's and the system's `git` settings.

| Input | Default | Meaning |
|---|---|---|
| `config` | required | The configuration file |
| `original` | `original` | The version to compare with |
| `mode` | `quick` | `quick` or `precise` |
| `max-dollars` | none | The most one attempt of a workflow run may pay. Without it, nothing is paid |
| `explain` | `false` | Also ask the AI for a reason, in a paid run only |
| `anthropic-api-key` | none | Without it, nothing is paid |
| `fail-on-no-result` | `false` | Fail the job if there is no result |

## One run

1. The pull request's head commit is measured, with the settings of the original version: `report --head COMMIT --merge-base COMMIT`. See [What is compared](#what-is-compared).
2. The sample's seed is derived from the repository's name and the pull request's number, so that new commits are measured on the same jobs.
3. `comment` creates the comment or updates it. It finds it by a hidden marker with the configuration's `name`, and only among the comments of `github-actions[bot]`, the author of the workflow's own token. The comment names the measured commit. A comment from a later workflow run (a higher `GITHUB_RUN_ID`) on another commit is not overwritten.

A report longer than GitHub's limit of 65,536 characters is reduced to its first line, the result, and the warnings directly below it. The full text is in the log. While `report` and `comment` run, the runner ignores workflow commands in the log, because the output can hold text from the pull request.

| Outcome | Job |
|---|---|
| A result, or no result | Passes, unless `fail-on-no-result` is set and there is no result |
| Wrong configuration or options | Fails, and no comment is written |
| GitHub refuses the comment (token or permission) | Fails |
| GitHub cannot be reached | Passes with a warning |

Without recorded runs, every pull request that changes what is sent, or that could not be checked, ends with no result. The comment's headline then states the check's finding first. With `fail-on-no-result`, the job of each such pull request fails, so do not set it until recorded runs are kept.

## What is compared

The comparison is always between the fixed commit of the original version (`[versions.original]`) and the pull request's head. The comment shows the original's short commit.

- **It is not the pull request's own difference.** If the original is not the merge base of the base branch and the head, the result can include changes that are not part of the pull request, and can miss changes that are. For example, if the base branch made a prompt longer after the original, and the pull request removes the addition again, the result is "no change found". The comment then has a warning. It has one too if the merge base cannot be computed.
- **The configuration is read from the pull request.** The pull request therefore controls the job list, the `install` and `run` commands, the time limit, the name, all settings and the original's commit. Both versions use these, so a change to them is not measured. For example, a new model in `[env]` can end as "no change found".
- **Warning for changed files.** The watched files are the configuration file, its `fingerprint_files`, the sandbox profile, files that `install` or `run` name through `{config_dir}`, and the files of the jobs folder that match `jobs.pattern`, each as named and, for a link, as its target. If one differs between the merge base and the head, a warning below the headline names it, and a "no change found" headline says that the change was not compared. If one is outside the repository or not committed, or the merge base is not known, the comment says that this could not be checked. Other files, such as those that a driver script reads, are not watched.
- **Settings of the configuration replace the application's own.** If the configuration sets, for example, `CONFIG__MODEL` and the pull request changes the model in the application's own settings file, both versions send the same model and the result is "no change found". Foresight cannot detect this. The comment therefore lists the names of the settings, never their values.

## Safety

- **Trigger.** The action refuses every event but `pull_request`. Never use `pull_request_target`.
- **Forks.** A pull request from a fork is skipped, and the log says so. Its code is neither installed nor run by Foresight. Running only the free check would still execute code from outside, and the token of such a run could not write the comment.
- **Permissions.** `contents: read` and `pull-requests: write`. The GitHub token reaches the comment step only, and is sent only to `GITHUB_API_URL`, without redirects.
- **This is not a security barrier.** The pull request's code, including its install command and the configuration file, runs on the runner as the same user as Foresight. It gets no key in its environment, but code written to attack could read one from another process. Anyone who can push a branch to the repository must be trusted with the API key.
- **Self-hosted runners** have not been considered.

## Concurrency

One run at a time for each pull request, and a running one is not cancelled: cancelling would throw away answers that were already paid for. GitHub keeps only the newest waiting run, so commits pushed in between are skipped.

## Linux

GitHub's runners use Ubuntu. Confinement of applications that run commands written by a model uses macOS's `sandbox-exec`. On Linux, an application with a `sandbox_profile` is refused, and its jobs never run without confinement.

## Recorded costs

**Status: the commands are built and tested with simulated replies. The workflow files and the keeping of the record as an artifact are not.** This follows [decision 27](../decisions/decisions.md#27-record-the-originals-costs-once-and-again-only-when-they-are-out-of-date). Three commits matter:

| Commit | Meaning |
|---|---|
| **R**, recorded | Where the costs of all jobs were measured |
| **M**, merge base | Where the pull request starts |
| **H**, head | The pull request's newest commit |

### Commands

```bash
python -m foresight record --config FILE --commit COMMIT --paid --approved-dollars X --experiment NAME [--new-database]
python -m foresight report --config FILE --recorded --head COMMIT --merge-base COMMIT
```

`record` runs the version `recorded`, a reserved name, with the shared settings (`[env]`), and prints the number of usable jobs, the cost, and whether it stopped early. Its exit code is 0 only if no job was left out and more than 80% have a usable cost. `report --recorded` takes the steps below and takes the usual options of [`report`](external-apps.md#one-report-for-a-pull-request). A missing or unusable record is "no result" (exit code 1), also without a database and with `--paid`. The configuration needs no `[versions]`.

`--new-database` starts the main database on a new machine. Only `record` has it, and it is refused if the database exists, so it cannot replace a record of spending. A database that it starts knows of no earlier spending: the $75 limit counts from there.

### Recording

A second workflow, started by hand on the default branch with a dollar limit, runs every job once on one commit: the newest, or one that is given. Starting it is the approval to pay.

- The jobs run in a random order, with a seed derived from the commit. If the limit stops the recording, the finished jobs are then not only those that come first by name.
- The database is always kept, also after an early stop. Starting the workflow again for the same commit runs only the missing jobs. The amount approved covers everything recorded under one `--experiment` name, earlier starts included.
- The recording and the runs of a pull request set `PYTHONHASHSEED=0`, as the free check does, so that sets are listed in the same order in the recorded and in the replayed requests. Other commands are unchanged.
- The recording also stores the list of jobs that it set out to run. An added or changed job can thereby be told from a job that did not finish.
- It is a workflow artifact, which GitHub deletes after at most 90 days.

### Each pull request

Every step is free except the last. The first one that fails ends the report with the check's finding and the reason why no cost is predicted.

| Step | Condition to go on | Otherwise |
|---|---|---|
| **1. Check M to H** | Something changes, or could not be compared | "No change found" |
| **2. Find the record** | There is one | How to record |
| **3. Settings** | It was made with M's `[env]` and the pull request's commands and fingerprint files | A new recording helps only after the pull request is merged, if the pull request made that change |
| **4. Coverage** | More than 80% of the current jobs have a usable recorded cost | Record again, or finish the recording |
| **5. Check R to M** | R is M, or the record is confirmed (below) | Out of date, or cannot be confirmed |
| **6. Paid sample on H** | | |

If several records exist, the newest that passes steps 3 and 4 is used. If none passes, the reason given is that of the newest one made with these, or else of the newest one.

A reason names a cause only if it is known:

- **The pull request** is named for changed settings only if its commands or fingerprint files differ from M's, and for a changed list only if a new recording on the default branch could not help: the jobs that it added or changed leave 80% or less, or more than 80% of the others are covered. A moved `[jobs]` table leaves this unknown.
- **A model without a listed price** that the pull request sets in `[env]` is named as the reason, and nothing is paid. Other values of settings are not shown.
- **Other merged changes** are named, and a new recording asked for, only if R lies before M.
- **If R does not lie before M**, for example because it was recorded after the pull request's branch was started, the comment says that bringing the branch up to date may help.
- **If either cannot be told,** the comment states only the difference.

The comment differs from the table above in two further cases:

- **The missing jobs cannot be completed,** because they ended without a cost and are not run again. The comment asks for a new recording instead.
- **No price is listed for a model of the record.** The comment says so.

With `--explain`, the AI is asked only if a cost can be predicted, so that nothing is paid in a refusal.

**Confirming the record.** A pull request is blamed for earlier changes only through the jobs that are paid for. Exactly those must therefore be tested, before anything is paid:

- Tested are all jobs of the paid sample, which is known in advance, and the 10 most expensive other recorded jobs. A list of up to 40 jobs, and any list in precise mode, is tested completely.
- One changed job makes the record out of date. A job is never replaced, and the seed never changed, to avoid this.
- A job that varies by itself counts as the same if one run of R and one of M sent exactly the same.
- A job that ends with the same error on both versions and in the recording, after the same requests, counts as the same.
- If the jobs still undecided hold more than 10% of the recorded cost of all tested jobs, or those of the paid sample hold more than 10% of the sample's recorded cost, the record cannot be confirmed. Otherwise they are named.
- If R is M, there is nothing to confirm. R is replayed only for the warning about changed packages, and no job leads to a refusal.

**Settings that the pull request changes are measured.** M runs with the `[env]` of the configuration file as it was at M, read with `git`, and H with its own. The record must fit M's `[env]`, so a pull request that changes, for example, the model is compared like any other change, and the changed file is not named if only `[env]` or `[versions]` differs. Commands, jobs, fingerprint files and limits are those of the pull request for all versions. If the file cannot be read at M, M runs with H's `[env]`.

**The prediction does not change.** Version 2 compares runs of H with the recorded runs of R. R stands for M in the tested jobs, which include every job that is paid for. If the configuration asks for rehearsals, the simple estimate uses M's in place of R's.

**What the comment adds to a prediction:** the commit and date of the recording, how many jobs were tested against M, that the other jobs were not tested, that one recording serves all pull requests, and that a change at the provider since then is counted as if the pull request had caused it. From 80% to 90% coverage, the headline names the number of jobs. Both sides use current prices.

**A warning for changed packages.** The check runs R again with today's packages. If R no longer sends what was stored when it was recorded, the comment warns that part of the difference may not come from the pull request.

### Access to the record

The database holds the requests and answers of all jobs. In a public repository, anyone signed in to GitHub can download artifacts, so recording is refused there unless it is explicitly allowed. A pull request uses only an artifact from the recording workflow on the default branch of the same repository, never one that a pull request or a fork has uploaded.

### Limits

- `max-dollars` applies to one attempt of one workflow run. A new commit or a rerun gets the full amount again, so many commits on one pull request add up.
- **The errors of pull requests come in groups.** If a recording is low by chance, every pull request compared with it looks too expensive.
- **A merged change in an untested job is not seen.** The percentage stays right for the sampled jobs, but the current cost in the table can be out of date.
- **The $75 limit counts per database.** Each pull request starts from the recorded database and its own payments are not carried on, so the limit does not add up over pull requests.
- **`PYTHONHASHSEED=0` removes noise,** but a pull request that fixes a random order does not show the saving.
- **Driver files that are not in `fingerprint_files`** are not part of the record's settings.
- Age alone does not make a record invalid. The comment shows it, and GitHub's 90 days set a limit.

## Not tested

A real run on GitHub, the real GitHub API, the test suite on Linux, GitHub Enterprise, and a paid run. The action installs uv with `pipx`, which GitHub's Ubuntu images provide, and uses no third-party action.
