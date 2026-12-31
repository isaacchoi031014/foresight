# Foresight

**Predict how a pull request will change your LLM API bill, before you merge it.**

Foresight runs the changed application on a small, balanced sample of real jobs, measures what they cost, and predicts the cost of the full workload with a 90% range. It does not need to know what was changed, and contains no rules for a specific application.

> **Status: first version.** The [GitHub Action](docs/guide/installation.md) works and has been [tried on GitHub](docs/architecture/github-action.md#tested-on-github) with a very small application. The prediction engine was evaluated on three external open-source applications, but not on a live production system.

## What you get

One comment on each pull request. This is the result of a real one, shortened. It only changed "answer in one or two short sentences" to "answer in detail" in a prompt:

> **Clear increase: about +557%.** The measured jobs clearly point to a higher cost. How much higher is uncertain.
>
> | Current cost | New cost | Change |
> |---|---|---|
> | $0.0113 | $0.0740 | +$0.0627 (+557%) |

The text sent to the model grew by only 10.7%. The answers became much longer, which only running the application can show.

- **A free check first.** If a pull request does not change what is sent to the model, the comment says so and nothing is paid.
- **A small paid sample otherwise.** Up to 30 jobs are run, within a dollar limit that you set.
- **Few or no code changes.** The application must accept another address for Anthropic's API and run one job from a file.

**To set it up, follow the [installation guide](docs/guide/installation.md).** It takes about 30 minutes.

## Highlights

- **Accurate from a small sample.** On 11 model changes to a coding agent, running 100 of about 500 jobs predicted the total cost with an average error of **5.8%**. Assuming unchanged token usage gave an error of 44.8%.
- **Runs external applications.** All 540 jobs of PR-Agent, PaperQA and gptme were run and their costs recorded. With half of the jobs measured, the average error was 2.8%, but a simple estimate was nearly as accurate (3.1%).
- **Independent of the change.** New models, prompts, code or agent structures are all handled by the same method.
- **States its uncertainty.** Each prediction has a 90% range. In experiment 4 it contained the actual cost in 87% to 91% of repetitions.
- **Controls spending.** Every paid request must pass a guard that enforces a fixed limit.
- **Tested openly.** Pass criteria were fixed before each result was known, and failed tests are published.

## The problem

LLM providers charge for each token a model reads and writes. A small code change can have a large effect on cost that a code review does not reveal:

| Change | Why the cost is hard to foresee |
|---|---|
| Ask for more thorough answers | The new answer length is unknown |
| Add a verification step | Some applications double their requests, others add only one |
| Switch to another model at the same price | Models differ in how much they write and how many steps they take |
| Extend an agent's instructions | The instructions are paid for again at every step |

Code analysis shows *what* changed, not how the model will respond. Foresight measures the response.

## How it works

```mermaid
flowchart LR
    A["Recorded jobs"] --> B["Simple estimate<br/>old tokens, new prices"]
    B --> C["Choose a balanced<br/>random sample"]
    C --> D["Run the changed<br/>application"]
    D --> E{"Accurate<br/>enough?"}
    E -->|"no"| C
    E -->|"yes, or limit reached"| F["Predicted cost<br/>and 90% range"]
```

1. **Estimate.** Calculate a starting estimate for every recorded job, at no cost.
2. **Sample.** Run the changed application on 30 random jobs, balanced across small, medium and large jobs.
3. **Correct.** Use the difference between measured and estimated costs to predict the remaining jobs.
4. **Continue or stop.** Run more jobs until the 90% range is within 10% of the total cost, or a limit is reached.
5. **Report.** Give the prediction, the range, and the risk of rare, expensive jobs that the sample may have missed.

The full method is described in [Prediction method, version 2](docs/predictor/v2/method.md).

## Results

| Experiment | Data | Jobs run | Average error | Outcome |
|---|---|---|---|---|
| [**1. Internal applications**](docs/experiments/01-internal-apps/results.md) | 4 purpose-built applications, 6 changes | 40 of 100 | 1.4% (jobs not run) | Passed |
| [**2. Exgentic and tau2-bench**](docs/experiments/02-exgentic-tau2/results.md) | 4 public agent applications, 14 changes | 30 of 50 to 114 | 15.4% (jobs not run) | **Not passed** |
| [**3. Holdout**](docs/experiments/03-holdout/results.md) | 2 further applications, 8 changes | 53 to 75 of about 100 | 3.9% (whole list) | Passed |
| [**4. SWE-bench Verified**](docs/experiments/04-swe-bench/results.md) | 1 coding agent, 11 model changes | 100 of about 500 | 5.8% (whole list) | Passed narrowly |
| [**5. PR-Agent, PaperQA, gptme**](docs/experiments/05-pr-agent-paperqa-gptme/results.md) | PR-Agent, PaperQA and gptme, 6 changes | 30 of 60 | 2.8% (whole list) | **Not passed** (PaperQA passed) |

The first two experiments used version 1 of the predictor, and the others used version 2, which was developed after experiment 2 failed. Whole-list errors include the measured cost of the jobs that were run, so they are lower than errors for the jobs not run. For version 2, the errors for the jobs not run were 13.1%, 7.3% and 5.5%.

**Main finding.** Accuracy comes from running a balanced sample, not from the formula. In experiments 3 and 4, multiplying the average cost of the sampled jobs by the number of remaining jobs was as accurate as version 2.

A third version, which trusts the simple estimate more when the evidence is weak, was [not more accurate](docs/predictor/v3/comparison.md) and was not adopted. Learning from the number of requests and the input size of each job [did not help either](docs/predictor/v4/feature-check.md). Letting an AI judge which jobs a change affects was better than chance, but [reduced the error only from 3.6% to 3.4%](docs/experiments/06-ai-guided-sampling/results.md).

**Code impact analysis** is the most promising extension. An AI reads a pull request, reduced from about 60,000 lines to a few dozen, and decides which commands it affects. It found 13 of 13 affected commands and cleared 43 of 44 others for about $0.02 per pull request. The prediction error fell from 4.7% to 2.0% and from 6.1% to 4.2%, but the 90% range was too narrow in the second case, so the extension [did not pass](docs/experiments/07-code-impact/results.md) and is not used for predictions. In [a further test with agents](docs/experiments/08-agent-code-impact/results.md), the AI judged all 19 pull requests correctly, but free rehearsals that use the agent's tools found most or all of the same changes.

See [Experiments](docs/experiments/README.md) for the full summary, with links to each protocol and result.

## Limitations

- **Supported so far:** Python applications that call Claude Sonnet or Opus 5.5 and 5.6 without streaming.
- **Rare, expensive jobs can be missed.** If 1% of jobs become 30 times more expensive, a sample may contain none of them. Foresight reports this risk but cannot remove it.
- **Predictions cost money.** The sample must be run on the changed application.
- **Evidence is limited.** The tests on public data cover agents. Real code changes were tested on three applications, with one such change each.
- **Caching discounts are ignored for public records.** Live runs include them.
- **Agents that act on real systems** need a safe way to replay jobs, which has not been solved.
- **Outside the scope:** growth in the number of users, and new features without recorded jobs.

## Development

To use Foresight on pull requests, see the [installation guide](docs/guide/installation.md). To work on Foresight itself, you need [uv](https://docs.astral.sh/uv/), which installs Python 3.12 and the libraries.

```bash
uv sync                      # Install
uv run pytest                # Run the tests, with simulated replies and no API cost
uv run python -m foresight   # Show API spending so far
```

**Run one job.** This sends paid requests and needs access to the Anthropic API:

```bash
uv run python -m test_app --app single_turn --version original --jobs single-01 \
    --experiment my-test --paid --approved-dollars 0.10
```

| Option | Purpose |
|---|---|
| `--app` | `single_turn`, `pipeline`, `chatbot` or `agent` |
| `--paid` | Allows paid requests. Without it, only saved answers are used |
| `--approved-dollars` | The most that this experiment (`--experiment`) may spend in total, including earlier runs |
| `--fresh` | Requests new answers for a job that is already saved |
| `--run-number` | Reads or continues an earlier run |

Spending and paid answers are stored in `data/foresight.db`. The spending limit depends on this file, so it must not be deleted. Experiment data is not part of the repository.

## Project structure

```
src/foresight/     Prediction engine, spending guard, graders and record importers
src/test_app/      Four sample applications used in the first experiment
src/validation/    Commands for experiments 2 to 8
action.yml         The GitHub Action for pull requests; record/ holds the one for recordings
apps/              Configuration and job lists of the external applications
tests/             Automated tests
docs/              Design, method and evaluation
```

## Documentation

```
docs/
├── guide/           Installation guide for the GitHub Action
├── architecture/    How the system is built, and how external applications are connected
├── predictor/       The prediction method: v1, v2 (current), v3 to v6 (not adopted)
├── experiments/     Protocol and results of each of the eight experiments
├── decisions/       Main decisions, alternatives and consequences
└── planning/        Status, scope, budget and next steps
```

| To learn about | Read |
|---|---|
| Setting it up | [Installation guide](docs/guide/installation.md) |
| The results | [Experiments](docs/experiments/README.md) |
| How a prediction is made | [Prediction method, version 2](docs/predictor/v2/method.md) |
| The components | [Architecture](docs/architecture/overview.md) |
| Connecting an application | [External applications](docs/architecture/external-apps.md) |
| The reasons behind the design | [Design decisions](docs/decisions/decisions.md) |
| What comes next | [Project plan](docs/planning/plan.md) |

## License

[Apache License 2.0](LICENSE). The federal documents in `src/test_app/documents/` are from the U.S. Federal Register and are in the public domain.
