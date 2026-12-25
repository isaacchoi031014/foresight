# Foresight

**Know what a pull request will do to your AI bill before you merge it.**

Foresight predicts how a change to an application that uses large language models (LLMs) will affect its API cost. It runs the changed application on a small sample of real jobs, measures what they cost, and uses the result to predict the cost of the rest.

> **Project status: working research prototype.** The prediction method passed its first experiment, on applications made for that purpose, but **did not pass** a stricter test on independent data. With 30 sampled jobs it was accurate enough in 3 of 14 comparisons, all in one application. See the [validation results](docs/validation-results.md). The GitHub App and the learning system described below are **planned, not built**. Version 2 of the predictor, which decides how many jobs to run, **passed** a separate [holdout test](docs/holdout-results.md) on lists of about 100 jobs. Its average error was 3.9% for the whole list, two thirds of which was measured, and 13.1% for the jobs that were not run. A plain average of the jobs run was equally accurate. On lists of about 500 jobs, with only 100 of them run, it **passed narrowly**, with an average error of 5.8%. A plain average was again equally accurate. See the [long-list results](docs/long-list-results.md).

**Contents:** [The problem](#the-problem) · [How it works](#how-it-works) · [Results](#results-so-far) · [Architecture](#architecture) · [Improving with use](#improving-with-use) · [Limitations](#limitations) · [Roadmap](#roadmap) · [Getting started](#getting-started)

## The problem

LLM providers charge for every piece of text a model reads and writes, measured in **tokens**. A small code change can therefore have a large effect on the bill, and the effect is hard to see in a code review:

| Change in a pull request | Why the cost is hard to foresee |
|---|---|
| "Give a more thorough answer" | Nobody knows how much longer the answers will be |
| Add a step that checks the answer | Some applications send twice as many requests, and others only one more |
| Switch to a newer model at the same price | The new model may write more or less than the old one |
| Add instructions to an agent | The instructions are paid for again at every step the agent takes |

Reading the code shows **what** changed. It does not show how the model will respond. Foresight finds out by running the change.

## How it works

Suppose an application handled 1,000 jobs last week, and a pull request changes its prompt.

1. **Record.** Foresight has a record of the original jobs: every request, answer and cost.
2. **Make a simple estimate.** For each job, it counts the new input, applies current prices and assumes that answers keep their old length. This is free, but it misses changes in the model's behavior.
3. **Run a sample.** It runs the *changed* application on a small, random selection of small, medium and large jobs.
4. **Correct the estimate.** If the sampled jobs cost 16% more than estimated, the estimates of the remaining jobs are raised by 16%.
5. **Report.** It gives the predicted cost and a range that shows how certain the prediction is.

Foresight does not need to understand the change. A new model, a new prompt, new code or all three together are handled in the same way, because the complete application is run before and after.

It is designed for four kinds of application:

| Type | Example | What makes the cost hard to predict |
|---|---|---|
| **Single-turn** | Answer a question about a document | The length of the answer |
| **Pipeline** | Take notes, extract facts, then write a report | Each step's output becomes the next step's input |
| **Chatbot** | A customer support conversation | Every message includes the conversation so far |
| **Agent** | Look up and cancel an order using tools | The model decides how many steps to take |

## Results so far

The first full experiment ran 100 jobs on an original application and six changed versions. With 10 of every 25 jobs sampled, Foresight predicted the cost of the others.

| Change | Actual cost compared with the original | Foresight's average error | Simple estimate's average error |
|---|---|---|---|
| Claude Sonnet 5.5 to Sonnet 5.6 | 1.06× | 1.35% | 6.14% |
| Claude Sonnet 5.5 to Opus 5.6 | 2.02× | 1.19% | 1.19% |
| Longer instructions | 1.22× | 1.33% | 6.29% |
| More detailed answers | 1.54× | **2.28%** | **34.73%** |
| Added checking step | 1.68× | 0.78% | 4.70% |
| Model, prompt and code together | 2.11× | **1.70%** | **13.74%** |
| **Average** | | **1.44%** | **11.13%** |

Both pass criteria, set before the results were known, were met. Three points matter when reading this table:

- **The benefit depends on the change.** Foresight helped most when answers became longer. For the switch to Opus, it was no better than the simple estimate.
- **The pass rule had been relaxed** before any prediction was graded. The original rule required Foresight to win on every version, and it would not have passed because of the Opus result.
- **The applications and changes were designed for the experiment.** This shows that the method can work, not how accurate it will be on real applications.

The full method, results and limits are in [docs/experiments.md](docs/experiments.md).

## Architecture

### What exists today

```mermaid
flowchart LR
    Apps["Test applications<br/>original and changed"] --> Recorder
    Recorder --> Guard{"Spending guard"}
    Guard -->|"within limit"| Claude["Claude API"]
    Guard -->|"over limit"| Stop["Blocked"]
    Claude --> Ledger[("Ledger<br/>requests, answers, costs")]
    Ledger -->|"saved answers"| Recorder
    Ledger --> Estimate["Simple estimate"]
    Ledger -->|"sampled jobs"| Predictor
    Estimate --> Predictor
    Predictor --> Grader
    Ledger -->|"actual costs"| Grader
    Grader --> Report["Accuracy report"]
```

| Component | Responsibility | Code |
|---|---|---|
| **Recorder** | Sends requests and saves every answer. An identical request is never paid for twice unless a new run is requested | [recorder.py](src/foresight/recorder.py) |
| **Spending guard and ledger** | Reserves the highest possible cost before each request, and blocks any request that could pass the limit | [ledger.py](src/foresight/ledger.py) |
| **Simple estimate** | Calculates the expected cost without running the change | [estimate.py](src/test_app/estimate.py) |
| **Predictor** | Chooses the sample, corrects the estimate and calculates the range | [predictor.py](src/foresight/predictor.py) |
| **Predictor v2** | Also decides how many jobs to run. Not yet connected to the replayer | [predictor_v2.py](src/foresight/predictor_v2.py) |
| **Grader** | Compares predictions with actual costs over 1,000 random samples | [grader.py](src/foresight/grader.py) |
| **Test applications** | Four small applications and their jobs | [src/test_app/](src/test_app/) |

### The planned product

*Everything in this section is a design goal. It has not been built.*

```mermaid
flowchart TB
    PR["Pull request"] --> Detect
    subgraph Customer["Customer's own GitHub Actions environment"]
        Detect["Change detector<br/>finds affected AI calls"] --> Sampler["Sampler<br/>chooses jobs to run"]
        Logs[("Recorded jobs")] --> Sampler
        Sampler --> Replay["Safe replay<br/>tools are simulated"]
        Replay --> Predict["Predictor"]
        History[("Prediction history")] --> Sampler
        History --> Predict
    end
    Predict -->|"numbers only"| App["Foresight GitHub App"]
    App --> Comment["Cost comment on the pull request"]
    Comment --> Merge["Merge and release"]
    Merge -->|"actual cost"| History
```

A pull request would receive a comment such as this one. The figures are invented for illustration:

> **Foresight: this change is expected to raise monthly API cost by about 54%**
>
> | | Current | Predicted | 90% range |
> |---|---|---|---|
> | Monthly cost | $2,000 | $3,080 | $2,900 to $3,260 |
>
> Main cause: answers are longer in the support chatbot. Based on 50 replayed jobs.

**Privacy is part of the design.** Replays are planned to run in the customer's own environment. Customer code, records and API keys would stay there, and only numerical results would leave it.

## Improving with use

*Planned, not built.*

Today, every prediction starts from nothing. It uses only the jobs sampled for that one change. The planned version would also learn from its own past predictions.

Each merged pull request provides a lesson: what Foresight predicted, and what the change really cost.

```mermaid
flowchart LR
    A["Predict"] --> B["Merge"]
    B --> C["Measure actual cost"]
    C --> D["Learn from the error"]
    D --> A
```

This history could improve the system in four ways:

| What it would learn | Example | Expected benefit |
|---|---|---|
| **Which jobs to run** | Refund requests often trigger extra agent steps, so sample more of them | Rare, expensive jobs are less likely to be missed |
| **What similar changes did before** | In this application, "more detail" has usually raised output by about half | Fewer paid replays for the same accuracy |
| **How certain to be** | Past ranges were too narrow, so widen them | Ranges that can be trusted |
| **When not to predict** | This change is unlike anything seen before | A clear warning instead of a confident mistake |

Three rules would keep this honest:

1. **A learned model must earn its place.** It replaces the current method only if it is more accurate on changes it has never seen.
2. **It starts simple.** With little history, Foresight relies on the sample, as it does today. Past results gain influence only as evidence builds up.
3. **Learning stays private.** Each customer's history is used only for that customer.

A separate planned feature would use a customer's cost records to predict the **average cost per end user**. It must first be shown to be more accurate than a simple average.

## Limitations

- **Real applications have not been tested.** Independent testing is the next priority.
- **Uneven changes are the main known weakness.** If a change makes a few jobs far more expensive, a small sample may miss them. In a simulation where 1% of 1,000 jobs became 10 times more expensive, sampling 50 jobs gave a prediction within 10% only 63% of the time. The 90% range contained the actual cost only 36% of the time, so it can give false confidence.
- **The sample was large.** The experiment ran 40% of the jobs. A real customer would want to run far fewer.
- **Errors are larger for a single application.** They ranged from about 0.5% to 5.4% for individual application types.
- **Some changes are out of scope.** Foresight cannot predict growth in the number of users, or the cost of a new feature with no recorded jobs.
- **Prompt caching was turned off,** and only Claude models and Python applications are supported.
- **Safe replay is unsolved for agents connected to real systems.** The test agent uses a simulated shop.

## Roadmap

| Stage | Goal | Status |
|---|---|---|
| **1. Prove the method** | Predict cost changes on four purpose-built applications | Complete |
| **2. Test independently** | Keep the predictor fixed and test it on public records of outside applications | Complete: did not pass |
| **3. Handle uneven changes** | Run more jobs when costs are uneven, and warn when a prediction is uncertain | Version 2 passed a test on lists of about 100 jobs, and narrowly on lists of about 500 jobs |
| **4. GitHub App** | Detect affected AI calls, import records and comment on pull requests | Planned |
| **5. Learn from use** | Improve sampling, corrections and ranges from past predictions | Planned |
| **6. Cost per user** | Predict average cost per end user from cost records | Planned |

Later stages depend on the results of earlier ones.

## Getting started

Install [uv](https://docs.astral.sh/uv/), then run these commands from the project folder:

```bash
uv sync                    # Install Python and the project libraries
uv run pytest              # Run the tests (simulated answers, no API cost)
uv run python -m foresight # Show API spending so far
```

The saved answers from the experiment are not part of this repository, so its results cannot be graded again from a fresh copy without paying for new answers.

**Run one job.** This contacts Claude and costs money. It needs access to the Anthropic API and an approved amount:

```bash
uv run python -m test_app --app single_turn --version original --jobs single-01 \
    --experiment my-test --paid --approved-dollars 0.10
```

- `--app` can be `single_turn`, `pipeline`, `chatbot` or `agent`.
- Without `--paid`, only saved answers are used and nothing is charged.
- To get new answers for a job that is already saved, add `--fresh`. To read or continue that run later, replace `--fresh` with `--run-number` and the number it printed.

**Grade the predictions.** Once every job has been run on every version, grading is free:

```bash
uv run python -m test_app.grade
```

API spending is recorded in `data/foresight.db`. **Do not delete this file.** The spending limit depends on it, and it holds all paid answers.

## Built with

Python 3.12, the Anthropic Python library, NumPy, SQLite, pytest and uv.

## Documents

| Document | Contents |
|---|---|
| [PLAN.md](PLAN.md) | Scope, design, budget and build order |
| [docs/decisions.md](docs/decisions.md) | Each major decision, the options considered and the reasons |
| [docs/experiments.md](docs/experiments.md) | Experiment method, pass criteria and results |
| [CLAUDE.md](CLAUDE.md) | Working instructions for AI coding agents |
