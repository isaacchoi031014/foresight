# Foresight

Foresight predicts how a code change will affect the cost of an application that uses large language models (LLMs), before the change is merged.

LLM providers charge by the amount of text a model reads and writes. A small change, such as switching models, can therefore raise or lower the bill in ways that are hard to see in a code review. Foresight estimates the new cost by running only a small sample of real jobs.

## Status

**The recorder, the spending guard and all four test applications are built.** Each has been checked with the real API on one or two jobs. The predictor and grader are built and tested on artificial data, and the full experiment is complete. Foresight met both pass criteria: its average error was 1.4%, compared with 11.1% for the simple estimate. These results come from applications designed for the experiment, so they do not prove accuracy on real ones. See the [results](docs/experiments.md#full-experiment).

The first version is an experiment, not a product. It tests whether Foresight can predict the cost of a change to the model, prompt or code more accurately than a simple estimate.

## How it works

1. **Record.** Run a set of jobs on the current application and save every request and its cost.
2. **Replay.** Run the same jobs on the changed application.
3. **Predict.** Estimate the new total cost from a small sample of the replayed jobs.
4. **Grade.** Compare the prediction with the actual replayed cost.

## Running the project

Install [uv](https://docs.astral.sh/uv/), then run these commands from the project folder:

```bash
uv sync                    # Install Python and the project libraries
uv run pytest              # Run the tests (no API cost)
uv run python -m foresight # Show API spending so far
```

To run a test application again and get new answers from Claude, add `--fresh` to the `test_app` command. This costs money, so it also needs `--paid` and an approved amount. Without `--fresh`, saved answers are used where they exist. Each fresh run prints its run number. To read that run again, or to continue it if it stopped, replace `--fresh` with `--run-number` and that number.

API spending is recorded in `data/foresight.db`. **Do not delete this file.** The spending limit depends on it.

## Documents

| Document | Contents |
|---|---|
| [PLAN.md](PLAN.md) | Scope, design, budget and build order |
| [docs/decisions.md](docs/decisions.md) | Each major decision, the options considered and the reasons |
| [docs/experiments.md](docs/experiments.md) | Experiment method, pass criteria and results |
| [CLAUDE.md](CLAUDE.md) | Working instructions for AI coding agents |

Source code is in `src/` and automated tests are in `tests/`.
