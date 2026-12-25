# Version 5: AI-guided sampling

A language model reads a code change and judges which jobs it is likely to affect. The judgment is used to balance the sample, and version 2's statistics calculate the prediction. **The model never supplies a cost figure.**

| | |
|---|---|
| **Status** | **Not adopted.** [Experiment 6](../../experiments/06-ai-guided-sampling/results.md) was not passed. The design and its corrections after two reviews were written on 2026-12-26, before any label existed |
| **Current predictor** | [Version 2](../v2/method.md), unchanged |
| **Test** | [Experiment 6](../../experiments/06-ai-guided-sampling/protocol.md) |
| **Continued in** | [Version 6](../v6/method.md), which asks which parts of the application a change affects |

## Idea

Version 2 balances its sample by job size only. If a change makes 20% of the jobs twice as expensive, a random sample can contain too many or too few of them, and the prediction moves accordingly. If the affected jobs are known approximately, this source of error can be reduced.

| Part | Task |
|---|---|
| **AI analysis** | Reads the change and a short excerpt of each job. Gives each job a score from 0 to 3 |
| **Sampling** | Selects jobs at random within cells formed from size and score |
| **Replay** | Runs the selected jobs on the changed version |
| **Prediction** | Version 2's calculation, with each job weighted by its cell |

A wrong judgment does not bias the prediction. Every cell is sampled at random and weighted by its true size, so a wrong judgment only costs accuracy.

## AI analysis

**Input.** Only information that exists before the changed version is run:
- the text of the change,
- for each job, the number of requests, the input and output tokens in the original, and an excerpt of its input.

Jobs are shown in random order with neutral numbers, because a job's name can give away the answer. All text is presented as data, not as instructions.

**Question.** How strongly does the change alter the cost of this job, compared with its present cost? 0: not at all, 1: slightly, 2: clearly, 3: strongly.

**Request.** One request for each change, to Claude Sonnet 5.6 with low effort, through the spending guard. The answer must score every job exactly once. An unusable answer is requested once more, if the spending limit allows it. Otherwise, and if the second answer is unusable too, there is no guidance.

**From scores to two classes.** The jobs are divided between two score levels into *likely affected* and *others*. Of the possible divisions, the one with the largest `p * (1 - p) * d²` is used, where `p` is the share of likely affected jobs and `d` the difference between the average scores of the classes. Each class needs at least 10% of the jobs and at least 4 jobs. Otherwise there is no guidance.

**Without guidance, version 2 applies unchanged.** This is the expected result for a change that affects all jobs, such as a new model.

## Candidates

The simulation below chooses between four ways of using the classes.

| Candidate | Sample | Line |
|---|---|---|
| **Balanced** (default) | Each class in proportion to its size | As in version 2 |
| **Oversampled** | Likely affected jobs twice as often | As in version 2 |
| **Term** | As in version 2 | One added term for likely affected jobs |
| **Balanced with term** | Each class in proportion to its size | One added term |

**Sample.** Each size group receives the same number of places as in version 2. Within a group with `n` places, likely affected jobs receive `n * t * H / (t * H + L)` places, rounded to the nearest whole number with halves up, where `H` and `L` are the numbers of jobs in the two classes and `t` is 1 or 2. Each class receives at least 2 places and at most as many as it has jobs. A group is not divided if either class has fewer than 4 jobs, or if the group has fewer than 4 places.

**Term.** The line `a + b * s` becomes `a + b * s + c * z * s`, where `s` is the simple estimate and `z` is 1 for likely affected jobs and 0 for others. It requires at least 2 measured jobs of each class. Otherwise version 2's line is used.

**Prediction.** As in version 2, with cells in place of size groups: the weight of a measured job is `unseen jobs / measured jobs` of its cell, and the variance is calculated within each cell. If a cell of a divided group has fewer than 4 measured jobs, both cells of that group share one pooled variance, because two jobs say almost nothing about how much jobs differ.

## Simulation

The simulation costs nothing. Its noise comes from recorded data: the 14 comparisons of experiment 2, the prompt change of PR-Agent and three comparisons of the long list (experiment 4: Claude Opus 4.6, GPT-5 mini and Kimi K2.5). The telecom data is not used, because it belongs to the test.

| Setting | Values |
|---|---|
| **Jobs run** | 30; 100 of the long list; for PR-Agent also 20 of 40, as in the test |
| **Affected jobs** | 10%, 30% or 60%, drawn at random |
| **Average increase** | 10%, 20%, 30%, 50%, 100% or 200% of the job's cost |
| **Form of the increase** | The same percentage for every affected job, or varying (exponential distribution) |
| **Repetitions** | 100 for each combination, with seed 0; 1,000 for the layout of the test |
| **AI** | *Right*: affected jobs have score 2 or 3 and others 0 or 1. *Partly right*: 30% of the scores are drawn from the other pair. *Random*: scores unrelated to the effect |

**Rule for the choice.** *Balanced* is used unless another candidate has an average error at least 5% lower over the cases *right* and *partly right*. If several do, the best is used. The average error of the chosen candidate with *random* scores must be at most 5% above version 2. Each application counts equally. If no candidate meets this condition, the method is not continued.

**Also reported:** how often each size group is divided, the coverage of the range, and the error relative to version 2 for the layout of comparison B.

## Result of the simulation

***Balanced* was chosen.** No other candidate had an error at least 5% lower.

| Average error, each application equally | Version 2 | Balanced | Oversampled | Term | Balanced with term |
|---|---|---|---|---|---|
| Right and partly right | 9.04% | **8.94%** | 8.97% | 9.24% | 8.95% |
| Random | 9.04% | 9.14% | 9.53% | 9.49% | 9.23% |
| Right, increase of 50% | 8.54% | 8.52% | 8.45% | 8.69% | 8.49% |
| Right, increase of 100% | 9.77% | 9.40% | 8.94% | 9.52% | 9.24% |
| Right, increase of 200% | 12.34% | 11.26% | 10.50% | 11.38% | 10.95% |

- **The possible gain is small.** Even a correct AI helps only when some jobs become at least twice as expensive.
- **Oversampling is a bet.** It gains most when the AI is right and the effect is large, and loses most when the AI is wrong.
- The range was correct in 90.6% to 90.7% of the cases with *balanced*, and in 90.4% with version 2.

Command: `uv run python -m validation.guided_simulation`

## Limits

- **It helps only if a change affects some jobs much more than others.** A preliminary calculation with the noise of PR-Agent showed no measurable gain for an increase of 20%, and about 0.5 points from an increase of 50%.
- **A rehearsal already finds jobs whose *request* changes,** at no cost. The AI can add information only where the *answers* change.
- **It works with one fixed number of jobs.** Version 2's stepwise stopping is not included. It would be added only if the test is passed.
- **Few strongly affected jobs may be mixed with slightly affected ones.** If less than about 12% of the jobs have a high score, the division can fall between scores 0 and 1. This costs accuracy, but does not bias the result. In the simulation, it made *right* less useful for 10% of affected jobs.
- **The affected jobs are drawn at random in the simulation,** and the errors of a real AI may look different.
- **Text in a job could try to influence the scores.** The worst result is a wrong judgment.
