# Version 6: code impact analysis

Before any paid run, Foresight determines which jobs a code change can affect. Most of the sample is spent on those jobs. The others keep their recorded cost, and a few of them are run as a check.

| | |
|---|---|
| **Status** | **Not adopted for predictions.** [Experiment 7](../../experiments/07-code-impact/results.md) was not passed: the labels were right and the error was lower, but the range was too narrow in one of two comparisons. The AI analysis is kept to explain a change. The design was written on 2026-12-26, before any result existed |
| **Current predictor** | [Version 2](../v2/method.md), unchanged |
| **Test** | [Experiment 7](../../experiments/07-code-impact/protocol.md) |
| **Relation to version 5** | [Version 5](../v5/method.md) asked an AI how strongly each *job* reacts, and only balanced the sample. It is graded and closed, so this extension has its own number |

## Idea

Most pull requests change only a part of an application. If a change concerns one of three commands, re-running jobs of the other two shows nothing except chance. Version 2 does not know this and spreads its sample over all jobs.

| Step | Task | API cost |
|---|---|---|
| **1. Static analysis** | Reduces the code base to the changed code and the functions that refer to it | $0 |
| **2. Execution paths** | Records which functions each job really executes, in a rehearsal with simulated answers. Jobs with similar paths form a group | $0 |
| **3. AI analysis** | Reads the reduced code and decides for each group whether its API cost can change | About $0.03 for each pull request |
| **4. Rehearsal comparison** | Compares the requests that each job sends before and after the change | $0 |
| **5. Prediction** | Version 2 for the affected jobs, the recorded cost for the others, and check jobs | The sampled jobs |

**The AI never supplies a cost figure.** It only sorts groups of jobs into *affected* and *unaffected*.

## Step 1: static analysis

- The changed lines come from Git. Tests, documentation, workflow files, images and lock files are left out. A changed dependency file is mentioned by name.
- In Python files, changed lines are assigned to functions, in the old and in the new version. Changed lines outside functions count as *module level*.
- In other files, such as prompts and settings, changed lines are assigned to their section and key.
- Functions executed by the jobs that mention a changed function, section or key by name are added as *references*. Names shorter than 4 characters or mentioned by more than 15 functions are ignored.
- A changed function that no job executes is only listed by name, unless it can still be reached: an added line of the kept code names it, or it is in an executed file and its name is known to the executed code. The second case covers a new method that replaces an inherited one.
- The changed code is limited to 40,000 characters. If something is cut, every group counts as affected. The references are limited to 12,000 further characters, because they only help to understand the change.
- Without the AI, static analysis already gives an answer: a job is affected if it executes a changed function, a file with a module-level change, or a function that mentions a changed section or key. The experiment uses this as a baseline.

## Step 2: execution paths

A small recorder, loaded by Python itself, lists the functions of the application that each job executes. The application's code is not modified. Functions that all jobs execute do not separate them, so groups are formed from the others: the two most similar groups are merged until no two share at least 70% of their functions and there are at most 12 groups. The similarity is the number of shared functions divided by the number of functions in either.

## Step 3: AI analysis

One request to Claude Sonnet 5.6 through the spending guard. It contains the output of step 1, and for each group the number of jobs, one shortened input, the typical number of requests, the functions that distinguish it, and which changed functions it executes. For each group, the answer states:

| Field | Values |
|---|---|
| Effect on the API requests or their cost | none, possible, certain. Any change in the text, number, model or settings of a request is at least *possible* |
| Direction | lower, higher, unclear, none |
| New API calls | yes, no |
| Reason | One sentence |

*Possible* and *certain* both count as affected. An unusable answer is requested once more. If the second answer is unusable too, every group counts as affected. All code and inputs are presented as data, not as instructions.

## Step 4: rehearsal comparison

A job whose rehearsed requests differ between the versions is affected, whatever the AI says. A job is therefore *unaffected* only if the AI finds no effect **and** its requests are identical.

Identical first requests prove that the first answer has the same distribution. They do not prove it for later requests that depend on real answers, for example in an agent. There, only the AI analysis and the check jobs protect the prediction.

## Step 5: prediction

Let `n` be the number of jobs to run.

1. **Everything affected.** If fewer than 12 jobs or less than 10% of the jobs are unaffected, version 2 is used for all jobs.
2. **Checks first.** A third of the places, but at least 6 and at most 10, is used for unaffected jobs, drawn at random within version 2's size groups. Below, `c` is their number.
3. **Test of the checks.** For each check job, with recorded cost `s` and new cost `y`, the relative difference is `e = 2 * (y - s) / (y + s)`. Without an effect it is symmetric around zero. If the average of `e` differs from zero in a two-sided t-test at the 10% level, the classification is not trusted: the other `n - c` places are used for version 2 on all jobs except the checks, whose costs are then known.
4. **Affected jobs.** Otherwise the affected jobs receive the other `n - c` places, and version 2's prediction and range are calculated for them alone. If there are fewer affected jobs than places, all are run and the free places are not used. If there are more affected jobs than places and fewer than 12 places, version 2 is used for all jobs from the start, because a size group could then receive a single job, which gives no range. After failed checks, this can still happen with fewer than about 18 places.
5. **Unaffected jobs.** Each job not run is predicted at its recorded cost. No correction is estimated, so its uncertainty is only the variation between two runs of the same job. The variance is `v * (sum of s² of the jobs not run)`, where `v` is the average of `e²`. The range uses Student's t with `c` degrees of freedom. This assumes that jobs of all sizes vary by a similar percentage.
6. **Total.** The predictions are added. The distances from the prediction to the ends of the range are combined as `sqrt(a² + b²)`, separately for each side (the method of variance estimates recovery, MOVER).

## Simulation

The simulation costs nothing. It uses the public GPT-4.1 runs of two customer-service agents (tau2-bench), each recorded four times. For each job, two different runs stand for *before* and *after*. A third of the jobs is affected, and 30 places are used (`uv run python -m validation.impact_simulation`).

| Labels | Average error, version 2 | Version 6 | Range right, version 2 | Version 6 | Checks failed |
|---|---|---|---|---|---|
| Right | 4.26% | **2.62%** | 92% | 89% | 9% |
| One affected job in five is missed | 4.38% | 3.55% | 92% | 78% | 10% |
| "Unaffected" jobs become 20% more expensive | 4.17% | **6.12%** | 92% | 69% | 62% |

These are averages over both agents and four effects (x0.6, x1.0, x1.3 and x2.0), with 400 repetitions each.

- **Right labels reduce the error by more than a third.**
- **Wrong labels are dangerous.** If the effect is x2.0 and one affected job in five is missed, the range is right in only 61% of the cases, and the checks rarely notice it.
- For the airline agent, whose costs vary more, the range is right in about 85% of the cases even with right labels.
- **The number of checks was chosen here.** With 6 checks for 30 places, a common effect was noticed less often and the range was less reliable. More than 10 checks brought little.

## Limits

- **A few check jobs cannot measure rare, large variation.** In experiment 7, three of 90 jobs caused most of the variation between two identical runs, and the range was too narrow when the checks missed them.
- **The range assumes that the classification is right.** The check jobs only find effects that most of them share. See the simulation below.
- **For applications that send all requests in a rehearsal, step 4 alone may be sufficient.** Then the AI adds explanations and a second opinion, but no accuracy. In [experiment 7](../../experiments/07-code-impact/results.md), this was the case. In [experiment 8](../../experiments/08-agent-code-impact/results.md), rehearsals of an agent that used its tools in several orders found the same changes as the AI, but a single one could miss some.
- Static analysis understands functions in Python only. Calls through computed names are missed by it.
- Execution paths come from simulated answers. Code that runs only after certain real answers does not appear.
- Changes outside the code, such as a provider's model update, are not visible.
