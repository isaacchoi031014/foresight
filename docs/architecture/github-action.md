# GitHub Action

The action runs [`foresight report`](external-apps.md#one-report-for-a-pull-request) in the customer's own workflow and keeps the result as one comment on the pull request ([decision 25](../decisions/decisions.md#25-deliver-the-first-product-as-a-github-action)). It consists of [`action.yml`](../../action.yml) and an [example workflow](../examples/foresight-workflow.yml).

**Status.** Built and tested with a local stand-in for GitHub and simulated AI replies. It has not run on GitHub. Until it is decided how recorded runs are kept, it answers with the free check only and pays nothing.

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

## Not decided

- **Where recorded runs are kept** between workflow runs. A new runner has no database, so no run can be paid (the [spending guard](overview.md#spending-control) refuses a missing one) and no cost is predicted. The pull request still learns whether what is sent to the model changes.
- **How the original's runs are made or refreshed,** also when the base branch is newer than the recorded version. A paid run without a saved run of the original ends with an error today, which would fail the job.
- **The limit for a pull request.** `max-dollars` limits one attempt of one workflow run: a new run, and also a rerun, records its spending under another name and gets the full amount again.

## Not tested

A real run on GitHub, the real GitHub API, the test suite on Linux, GitHub Enterprise, and a paid run. The action installs uv with `pipx`, which GitHub's Ubuntu images provide, and uses no third-party action.
