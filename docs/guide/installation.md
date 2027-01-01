# Installation guide

This guide sets up Foresight for a repository on GitHub. Afterwards, each pull request gets one comment that says whether it changes what is sent to the model, and what that does to the API cost.

**What you need:** about 30 minutes, permission to change the repository's settings, and an Anthropic API key.

## 1. Check that it fits

| Requirement | Why |
|---|---|
| The application calls Claude Sonnet or Opus, version 5.5 or 5.6, directly through Anthropic's API | Other providers and models have no listed price yet |
| It takes the API's address from `ANTHROPIC_BASE_URL` | Foresight receives each request at its own local address. Anthropic's SDKs do this by default |
| It does not stream its answers | Streamed requests are refused |
| It does not use Anthropic's built-in tools, such as web search, or beta features | Their price can differ |
| It asks for at most 16,000 output tokens (`max_tokens`) in one request | Longer answers need streaming. `max_output_tokens` in the configuration can lower the value |
| It runs one job from a file and then ends | Foresight starts it once for each job |
| Running it has no effect outside its own folder | Each job runs many times during the free check. **Never use an application that sends messages, places orders or changes a shared database** |
| It is installed and started by commands that work on Ubuntu | The jobs run on GitHub's computers. Only Python applications have been tested |

## 2. Collect jobs

A job is one typical task of the application, saved as a file: a question, a document or a conversation. Put the files in one folder, for example `cost-jobs/`.

- **Use 30 to 200 jobs that resemble real use,** including long and expensive ones. The prediction is about this list.
- **Do not use personal or confidential data.** The jobs are stored in the repository, and their requests and answers are stored on GitHub.

If the application has no command that runs one job, add a small script:

```python
# run_job.py: python run_job.py JOB_FILE OUTPUT_FOLDER
import sys
from pathlib import Path

from my_app import answer  # Your application's own function.

job, output = Path(sys.argv[1]), Path(sys.argv[2])
(output / "answer.txt").write_text(answer(job.read_text()))
```

It must end with an error if the job failed, so do not catch errors in it.

## 3. Describe the application

Create `foresight.toml` in the top folder of the repository:

```toml
name = "my-app"
repository = "."
install = ["uv", "sync", "--frozen", "--no-dev"]
run = ["{source}/.venv/bin/python", "{source}/run_job.py", "{input}", "{output_dir}"]
time_limit_seconds = 600

[jobs]
folder = "cost-jobs"
pattern = "*.txt"

[env]
MODEL = "claude-sonnet-5-6"
```

| Setting | Meaning |
|---|---|
| `install` | Installs one version of the application in its own folder |
| `run` | Runs one job. `{source}` is the application's folder, `{input}` the job's file and `{output_dir}` a folder for its results |
| `time_limit_seconds` | Longest time for one job. Use at least 300 |
| `[env]` | Settings that the application reads from environment variables. **Leave the table out if it needs none,** because these values replace the application's own defaults |

**Set the application's request timeout to at least 300 seconds, without retries.** While Anthropic is busy, Foresight can hold a request for up to 240 seconds. An application that gives up earlier and sends it again can cause a double payment. With Anthropic's Python SDK: `Anthropic(timeout=600, max_retries=0)`.

All settings are described in [External applications](../architecture/external-apps.md).

## 4. Add the workflows

1. Copy [`foresight-workflow.yml`](../examples/foresight-workflow.yml) to `.github/workflows/foresight.yml`.
2. Copy [`foresight-record-workflow.yml`](../examples/foresight-record-workflow.yml) to `.github/workflows/foresight-record.yml`.
3. Check the version. Both files name Foresight by the full commit hash of version 0.1.0. For a newer [release](https://github.com/isaacchoi031014/foresight/releases), use its commit hash in both files.
4. On GitHub, open **Settings → Secrets and variables → Actions**, and add the API key as a secret named `ANTHROPIC_API_KEY`.
5. Merge these files into the default branch.

Pull requests now get the **free check**. It never pays anything.

## 5. Record the current cost

The cost of a pull request is compared with a recording of the current application.

1. Open **Actions → Foresight recording → Run workflow**.
2. Enter a dollar limit. **Starting the workflow is the approval to pay.**
3. When it ends, its summary shows the number of usable jobs and the cost.

**Choosing the limit.** The recording costs as much as running every job once. Add a reserve, because each request first reserves its highest possible price, and four jobs run at once:

> limit = expected cost of all jobs + 4 × (`max_tokens` × output price)

For example, 100 jobs of about $0.01 with `max_tokens = 4000` on Sonnet 5.6 ($10 per million output tokens): $1.00 + 4 × $0.04 = $1.16. If the limit is too low, the finished jobs are kept. Start the workflow again with the same commit and a higher limit.

**The total limit.** All recordings together can spend at most $75. To allow more, add `total-dollars` to the recording workflow, and the same or a higher value to the pull request workflow ([details](../architecture/github-action.md#the-total-limit)).

In a **public repository**, anyone signed in to GitHub can download the recorded requests and answers. Recording is therefore refused there unless `allow-public-repository` is set.

## 6. Allow predictions

In `.github/workflows/foresight.yml`, remove the `#` before these two lines and merge the change:

```yaml
          max-dollars: "1.00"
          anthropic-api-key: ${{ secrets.ANTHROPIC_API_KEY }}
```

Each new commit of a pull request that changes what is sent to the model now runs up to 30 jobs and pays at most `max-dollars`. A pull request that changes nothing of this costs nothing.

Anyone who can push a branch to the repository can use the API key, so give it a spending limit in the Claude Console. Pull requests from forks are skipped.

## 7. Read the comment

| First line | Meaning |
|---|---|
| **Clear increase** or **Clear decrease** | The measured jobs clearly point in this direction |
| **Possible increase** or **Possible decrease** | They point in this direction, but it may be chance |
| **No clear change** | No direction can be told |
| **No change found** | The tested jobs send the same as before. Nothing was paid |
| **The cost was not predicted, because …** | The reason, and what to do next |

The likely range matters more than the single percentage: with 30 jobs, the result shows the direction and the rough size.

**When to record again.** The comment says when the recording no longer fits, usually after a merged change to prompts, models or code. GitHub also deletes a recording after 90 days.

## If something goes wrong

| Message | What to do |
|---|---|
| "Streaming is not supported yet" | Turn streaming off for these jobs, for example with a setting |
| "Settings not allowed" | A request may only use `model`, `max_tokens`, `messages`, `system`, `tools`, `output_config` and `thinking`. Others, such as `tool_choice`, are not supported yet |
| "No price is listed for model" | Use one of the models above |
| "No API key was given" | Check the name of the secret in step 4 |
| "The merge base could not be computed" | Keep `fetch-depth: 0` in the checkout step |
| The recording stopped early | Its summary says whether to start again or to raise the limit |
| The settings differ from those of the recording | Record again after the change is merged |

The exact rules are in [GitHub Action](../architecture/github-action.md).
