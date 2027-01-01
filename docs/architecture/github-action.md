# GitHub Action

The action runs [`foresight report`](external-apps.md#one-report-for-a-pull-request) in the customer's own workflow and keeps the result as one comment on the pull request ([decision 25](../decisions/decisions.md#25-deliver-the-first-product-as-a-github-action)). Before that, a person records what the application's jobs cost ([recorded costs](#recorded-costs)). Two actions and two example workflows do this:

| Part | Started | Does |
|---|---|---|
| [`record/action.yml`](../../record/action.yml), used by the [recording workflow](../examples/foresight-record-workflow.yml) | By hand | Runs every job once, pays for it and saves the database on GitHub |
| [`action.yml`](../../action.yml), used by the [pull request workflow](../examples/foresight-workflow.yml) | For every pull request | Fetches the database, checks the change, predicts its cost and writes the comment |

The recording is a second action, not a mode of the first one. Its inputs, its permissions and its refusals are different, and no setting of the pull request action can turn it into a recording.

**Status.** Built, and tried on GitHub with a very small application ([results](#tested-on-github)).

## Setup

The [installation guide](../guide/installation.md) explains each step. In short:

1. Add a configuration file for the application ([External applications](external-apps.md)). No `[versions]` table is needed. `repository = "."` means the checked-out repository, if the file is in its root. A private repository works only this way, because Foresight's `git` has no credentials. The configuration's `name` must be unique in the repository, or two applications share one comment.
2. Copy both example workflows to `.github/workflows/`, as `foresight.yml` and `foresight-record.yml`, and check the full commit hashes that they name. Both must use the same version of Foresight. Keep `fetch-depth: 0`: the merge base and the recorded commit are older commits.
3. Add the API key as a repository secret named `ANTHROPIC_API_KEY`.
4. Merge these files into the default branch. Then record the costs: on the Actions tab, start "Foresight recording" with a dollar limit.
5. To allow paid pull request runs, add `max-dollars` and `anthropic-api-key` to the pull request workflow.

**Time limits of the application.** A request can be held for up to 240 seconds while the provider is busy, and this waiting counts towards the job's time.

- The application must wait at least 300 seconds for an answer, and must not send a request again after a timeout. Otherwise both copies can be paid for, and the job's recorded cost is too high.
- `time_limit_seconds` should be at least 300. A job that is stopped while it waits can end without a usable cost.

**Container jobs** are not tested. If the checkout belongs to another user than the job, `git` refuses it ("detected dubious ownership"). Setting `safe.directory` does not help Foresight's own `git` commands, which ignore the user's and the system's `git` settings.

### Inputs of the pull request action

| Input | Default | Meaning |
|---|---|---|
| `config` | required | The configuration file |
| `record-workflow` | `foresight-record.yml` | The file name of the recording workflow |
| `mode` | `quick` | `quick` or `precise` |
| `max-dollars` | none | The most one attempt of a workflow run may pay. Without it, nothing is paid. See [the dollar limit](#the-dollar-limit) |
| `total-dollars` | `75` | The limit of everything in the database, in a paid run. See [the total limit](#the-total-limit) |
| `explain` | `false` | Also ask the AI for a reason, in a paid run only |
| `anthropic-api-key` | none | Without it, nothing is paid |
| `fail-on-no-result` | `false` | Fail the job if there is no result |

### Inputs of the recording action

The example workflow asks the person who starts it for `max-dollars` and `commit`.

| Input | Default | Meaning |
|---|---|---|
| `config` | required | The configuration file |
| `max-dollars` | required | The most that recording this commit may cost, earlier starts included. See [the dollar limit](#the-dollar-limit) |
| `total-dollars` | `75` | The limit of everything in the database, all recordings included. See [the total limit](#the-total-limit) |
| `commit` | newest commit of the default branch | The full hash of the commit to record |
| `anthropic-api-key` | required | The key that pays |
| `allow-public-repository` | `false` | Record also in a public repository |

## One run

1. The database of recorded costs is fetched from GitHub ([Fetching the database](#fetching-the-database)). This happens before any code of the pull request runs.
2. The merge base is computed, and the pull request's head is compared with it: `report --recorded --head COMMIT --merge-base COMMIT`. The [steps](#each-pull-request) are free except the paid sample.
3. The sample's seed is derived from the repository's name and the pull request's number, so that new commits are measured on the same jobs.
4. `comment` creates the comment or updates it. It finds it by a hidden marker with the configuration's `name`, and only among the comments of `github-actions[bot]`, the author of the workflow's own token. The comment names the measured commit. A comment from a later workflow run (a higher `GITHUB_RUN_ID`) on another commit is not overwritten.

A run pays only if it has all three: the API key, `max-dollars` and a fetched database. What a pull request pays is **not saved**: the database on GitHub stays as the recording left it.

**Without a merge base** nothing is checked. The comment says so and asks for `fetch-depth: 0`, and the run counts as "no result". A free check without the merge base would have to use another commit and could blame the pull request for changes that others made.

A report longer than GitHub's limit of 65,536 characters is reduced to its first line, the result, and the warnings directly below it. The full text is in the log. While `report` and `comment` run, the runner ignores workflow commands in the log, because the output can hold text from the pull request.

| Outcome | Job |
|---|---|
| A result, or no result | Passes, unless `fail-on-no-result` is set and there is no result |
| Wrong configuration or options | Fails, and no comment is written |
| The database cannot be fetched (missing permission, GitHub unreachable, unusable file, expired) | Goes on with the free check. The log and the comment give the reason |
| GitHub refuses the comment (token or permission) | Fails |
| GitHub cannot be reached for the comment | Passes with a warning |

Until costs are recorded, every pull request that changes what is sent, or that could not be checked, ends with no result. The comment's headline then states the check's finding first. With `fail-on-no-result`, the job of each such pull request fails, so set it only after the first recording.

## What is compared

The comparison is between the pull request's **merge base** (the commit where it starts) and its head.

- **The configuration is read from the pull request.** It therefore controls the job list, the `install` and `run` commands, the time limit, the name and all settings. A change to the settings in `[env]` is measured, because the merge base runs with its own `[env]`. A change to the other parts is not measured: both versions use the pull request's.
- **Warning for changed files.** The watched files are the configuration file, its `fingerprint_files`, the sandbox profile, files that `install` or `run` name through `{config_dir}`, and the files of the jobs folder that match `jobs.pattern`, each as named and, for a link, as its target. If one differs between the merge base and the head, a warning below the headline names it, and a "no change found" headline says that the change was not compared. A change of only `[env]` or `[versions]` in the configuration file is not named. If a file is outside the repository or not committed, the comment says that this could not be checked. Other files, such as those that a driver script reads, are not watched.
- **Settings of the configuration replace the application's own.** If the configuration sets, for example, `CONFIG__MODEL` and the pull request changes the model in the application's own settings file, both versions send the same model and the result is "no change found". Foresight cannot detect this. The comment therefore lists the names of the settings, never their values.

On the command line, `report --original` still compares with a fixed version of the configuration. The action does not offer this, because a pull request is better compared with the code it starts from. There, the comment warns if the version is not the merge base, because the result can then include changes that are not part of the pull request, and miss changes that are.

## Safety

- **Trigger.** The pull request action refuses every event but `pull_request`. Never use `pull_request_target`. The recording action refuses every event but `workflow_dispatch`, which means a start by hand.
- **Forks.** A pull request from a fork is skipped, and the log says so. Its code is neither installed nor run by Foresight. Running only the free check would still execute code from outside, and the token of such a run could not write the comment. Nothing is recorded in a repository that is itself a fork.
- **Recording.** It is refused, before anything is paid, on any branch but the default branch, for a commit that is not on the default branch, without a key or a limit, and in a public repository unless it is explicitly allowed. A repository whose visibility is not known counts as public.
- **Permissions.** Pull requests: `contents: read`, `pull-requests: write` and `actions: read`. Recording: `contents: read` and `actions: read`. The GitHub token reaches only the steps that fetch the database and write the comment. It is sent only to `GITHUB_API_URL`, without redirects. GitHub answers a download with a redirect to another host: it is followed once, only to an `https` address, and without the token.
- **The fetched database** must be the only file of the artifact, a regular file of at most 1 GB when unpacked, and a readable SQLite database.
- **This is not a security barrier.** The pull request's code, including its install command and the configuration file, runs on the runner as the same user as Foresight. It gets no key in its environment, but code written to attack could read one from another process. It can also read the recorded database. Anyone who can push a branch to the repository must be trusted with the API key.
- **Self-hosted runners** have not been considered.

## Concurrency

One run at a time for each pull request, and a running one is not cancelled: cancelling would throw away answers that were already paid for. GitHub keeps only the newest waiting run, so commits pushed in between are skipped. In the same way, one recording runs at a time and is never cancelled, so that each recording continues the one before it.

## Linux

GitHub's runners use Ubuntu. Confinement of applications that run commands written by a model uses macOS's `sandbox-exec`. On Linux, an application with a `sandbox_profile` is refused, and its jobs never run without confinement.

## Recorded costs

**Status: built and tested with simulated replies and a local stand-in for GitHub.** This follows [decision 27](../decisions/decisions.md#27-record-the-originals-costs-once-and-again-only-when-they-are-out-of-date). Three commits matter:

| Commit | Meaning |
|---|---|
| **R**, recorded | Where the costs of all jobs were measured |
| **M**, merge base | Where the pull request starts |
| **H**, head | The pull request's newest commit |

### Commands

```bash
python -m foresight record --config FILE --commit COMMIT --paid --approved-dollars X --experiment NAME [--new-database] [--summary FILE]
python -m foresight report --config FILE --recorded --head COMMIT --merge-base COMMIT [--record-problem TEXT] [--newer-record-expired]
python -m foresight restore --workflow FILE-NAME --default-branch NAME [--recording]
python -m foresight export --output FILE
```

`record` runs the version `recorded`, a reserved name, with the shared settings (`[env]`), and prints the number of usable jobs, the cost, and whether it stopped early. Its exit code is 0 only if no job was left out and more than 80% have a usable cost. `report --recorded` takes the steps below and takes the usual options of [`report`](external-apps.md#one-report-for-a-pull-request). A missing or unusable record is "no result" (exit code 1), also without a database and with `--paid`. The configuration needs no `[versions]`. `--record-problem` gives the reason why the record could not be fetched, and `--newer-record-expired` adds a note that the fetched record is not the newest. `--recording` changes what `restore` advises.

`restore` and `export` are used by the two actions. `restore` fetches the database from GitHub, never replaces one that is there, and ends with 0 (there), 1 (could not be fetched), 3 (GitHub has none), 4 (expired) or 5 (there, but a newer one has expired). `export` writes a complete copy of the database, or ends with 3 if it holds no request.

`--new-database` starts the main database on a new machine. Only `record` has it, and it is refused if the database exists, so it cannot replace a record of spending. A database that it starts knows of no earlier spending: the total limit counts from there.

### Recording

The recording workflow is started by hand on the default branch with a dollar limit. It runs every job once on one commit: the newest, or one that is given. **Starting it is the approval to pay.**

- The checkout must be the recorded commit, so that the jobs and the configuration are that commit's.
- First the newest earlier database is fetched, so that finished jobs are not paid for again and the record of spending continues. A new database is started only if GitHub answered that there is none, or that it has expired. An artifact of this name from a start by hand under another workflow file name or branch name stops the recording, and the message names that file and branch: after a rename, rename them back. Only if the record may be lost, delete the artifact; what it spent is then forgotten. In a pull request, the comment says instead what to set `record-workflow` to, and never advises deleting. Use **one recording workflow file per repository**, also for several applications. If GitHub cannot be asked, or the download fails, the recording stops and nothing is paid.
- The jobs run in a random order, with a seed derived from the commit. If the limit stops the recording, the finished jobs are then not only those that come first by name.
- **The dollar limit is for one commit and one configuration file, not for one start.** To continue a stopped recording, start the workflow again with the same commit (the summary of the run shows it) and a limit for the total. For example, after a stop at a limit of $2, a limit of $3 allows $1 more. Only jobs that are not finished are run.
- The database is saved as a workflow artifact named `foresight-database`, also after an early stop, a failed step or a cancelled run, unless it holds no request. It is copied with SQLite's backup function, so that the copy is complete. GitHub deletes it after at most 90 days. A failed upload is tried once more, and the job fails if both fail.
- **A busy or failing provider** is met as in the experiments: a rate limit (429) is tried again after 10, 30 and 60 seconds; after a server error or an overload (529), all requests wait 60 seconds and one is tried first; and paying stops after 5 failed trials in a row, or when 3 jobs in a row fail. Starting again then runs the unfinished jobs.
- **Some jobs cannot be run again.** A job that failed temporarily twice, or failed in another way that would repeat, is finished without a usable cost. The summary counts these jobs. If they are 20% of the list or more, starting again cannot make the recording usable: fix what the log says, or wait for the provider to recover, and record a newer commit of the default branch, which runs and pays for every job again.
- **Cancelling** a run, or reaching its time limit, can lose the answers that are still on their way. Those requests are paid for again at the next start, and their full reserved price stays counted against the limits.
- The summary of the run shows the number of usable jobs, the cost and whether it stopped early.
- The recording and the runs of a pull request set `PYTHONHASHSEED=0`, as the free check does, so that sets are listed in the same order in the recorded and in the replayed requests. Other commands are unchanged.
- The recording also stores the list of jobs that it set out to run. An added or changed job can thereby be told from a job that did not finish.

### The dollar limit

The spending guard reserves the **highest possible** price of each request before it is sent, and jobs run up to 4 at once. A small limit can therefore stop a run long before it is spent. The limit is not exceeded by this; less gets done.

If the limit stops a recording, the log and the summary say so, and show how much of the limit is used (spending and open reservations). They also say whether starting again with the same limit can go on, because the refused request now fits, or how high the limit must be at least. If that cannot be told, they say so. If the total limit of the whole database stopped it, a higher `max-dollars` does not help, and the log and the summary name `total-dollars` instead. In a pull request, the comment says that the limit stopped the run; its payments are not saved, so a new run starts from nothing.

### The total limit

`total-dollars` limits everything in one database: all recordings, and in a pull request run also what that run pays. It is $75 if not given.

- **It is not saved.** Each paid run takes it from its workflow. A pull request starts from the recorded database. Its `total-dollars` must be at least that of the recording workflow, and above what is already used plus its `max-dollars`. Otherwise the total limit may stop it, although the recording was allowed.
- **If the recorded database already used the total,** a pull request run pays nothing, and its comment says so.
- **A value below what is already used** is allowed and blocks every new request.
- **It must be a number of dollars above zero.** No value switches the limit off.
- **It is meant for the two actions only.** The command line option behind it, `--total-limit`, is refused outside GitHub Actions. This is a guard against mistakes only: setting `GITHUB_ACTIONS` by hand passes it, and any step of a workflow can call the command.
- **The free rehearsals are not limited by it.** They count simulated dollars in their own database, with a simulated provider, and cost nothing.

### Fetching the database

Both actions fetch the same way. An artifact is used only if GitHub says all of this about it:

- Its name is `foresight-database`, and it has not expired.
- The recording workflow file made it, in a run that was started by hand (`workflow_dispatch`).
- The run was on the default branch of this repository, not of a fork.

An artifact of a pull request is therefore never used, also if it has the same name. Among the accepted ones the newest wins. Because every recording continues the one before it, the newest holds all earlier recordings, also of other commits and other applications.

If a newer artifact has expired before an older one, for example after the repository's retention period was shortened, the older one is used. The recording warns that spending is missing from it, and the pull request comment notes that an older record was used. If only expired records are left, the comment says that a person must start a new recording.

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
- **A model without a listed price** that the pull request sets in `[env]` is named as the reason if the free check was refused for it, and nothing is paid. A value that only looks like a model's name, such as a file name, is no reason. Other values of settings are not shown.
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

The database holds the requests and answers of all jobs, and everything that was spent. In a public repository, anyone signed in to GitHub can download artifacts, so recording is refused there unless it is explicitly allowed. Anyone who can read a private repository can download them too.

### Limits

- `max-dollars` of a pull request applies to one attempt of one workflow run. A new commit or a rerun gets the full amount again, so many commits on one pull request add up.
- **The total limit counts per database.** All recordings continue one database, so together they can spend at most `total-dollars`, until the record expires and a new database starts. A pull request run counts the recorded spending too, but its own payments are not saved, so the limit does not add up over pull requests.
- **Spending can be forgotten.** If the upload of a database fails, a job is stopped by GitHub before the upload, or the artifact is deleted or expires, the next recording does not know what was spent, and pays again for the lost jobs.
- **A tag with the default branch's name** may look like the default branch to the check of the artifact. Creating one needs push access, and those people must be trusted anyway.
- **The recording job stops after 330 minutes,** so that time is left to save the database.
- **No recording for 90 days** means that the record expires.
- **The errors of pull requests come in groups.** If a recording is low by chance, every pull request compared with it looks too expensive.
- **A merged change in an untested job is not seen.** The percentage stays right for the sampled jobs, but the current cost in the table can be out of date.
- **`PYTHONHASHSEED=0` removes noise,** but a pull request that fixes a random order does not show the saving.
- **Driver files that are not in `fingerprint_files`** are not part of the record's settings.
- Age alone does not make a record invalid. The comment shows it, and GitHub's 90 days set a limit.

## Tested on GitHub

On 2026-12-31, both actions ran in a private repository with a very small application: 10 customer questions, each answered with one request to Sonnet 5.6.

| Case | Result | Paid |
|---|---|---|
| Recording without an API key | Refused before anything was installed | $0 |
| Pull request before any recording | Free check only; the comment says that no costs have been recorded | $0 |
| Recording with a limit of $0.025 | Stopped after 2 of 10 jobs, and the database was saved | $0.0022 |
| The same commit again, limit $0.15 | Restored the database and ran the 8 missing jobs only | $0.0090 |
| Pull request 1: detailed instead of short answers | Existing comment updated: +557%, while the input grew by 10.7% | $0.0740 |
| Pull request 2: documentation only | "No change found" | $0 |
| Pull request 3: Opus 5.6 instead of Sonnet 5.6 in `[env]` | +103%; the price per token is twice as high | $0.0229 |

A pull request run took 1.5 to 3.5 minutes. **This shows that the parts work together, not how accurate the prediction is:** with 10 jobs, all of them were run and nothing was estimated.

## Not tested

- On GitHub: a list that is longer than the sample, a record that is out of date after a merge, a cancelled recording, a failed upload with its second attempt, a pull request from a fork, and a public repository.
- An application that others wrote, on GitHub.
- The test suite on Linux, and GitHub Enterprise.

The pull request action uses no third-party action. The recording action uses GitHub's `actions/upload-artifact`, fixed to one commit. Both install uv with `pipx`, which GitHub's Ubuntu images provide.
