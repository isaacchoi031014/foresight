# Quick mode: a small sample and careful wording

Quick mode uses [version 2](method.md) with 30 jobs instead of at least 100. It is meant to find pull requests that raise the cost a lot, not to measure small changes.

| | |
|---|---|
| **Status** | Design reviewed on 2026-12-26. Built on 2026-12-30 |
| **Changes to version 2** | None. The method stops after its first step, and only the wording of the result is new |
| **Decision** | [26](../../decisions/decisions.md#26-use-a-quick-check-of-30-jobs-by-default) |

## Modes

| Mode | Jobs run | Purpose |
|---|---|---|
| **Quick** (default) | 30, or the whole list if it is shorter | Is there a large change? |
| **Precise** | At least 100, or half of a list shorter than 200, and at most 500 | How large is it? The target is an error below 10% |

If the free check finds that every tested job is unchanged, neither mode runs a job, unless the AI was asked with `--explain` and expects a change. The precise mode is recommended only for lists of more than 60 jobs, because it adds little to shorter ones.

## Wording of the result

A change is **large** if the whole list's predicted cost differs by at least 10%, the target of version 2. A large change is **clear** if two conditions are met:

1. The 90% range lies entirely on one side of 0%.
2. The measured jobs show the change too. For each measured job, `d` is the new cost minus the recorded cost. The sum of `d` must have the same sign as the predicted change and be larger than `t * sqrt(n) * sd(d)`, where `n` is the number of measured jobs and `t` the 95% point of Student's t distribution with `n - 1` degrees of freedom.

The second condition is the ordinary paired test. The range covers only the jobs that were not run, so on a short list it says little about chance. If all jobs were run, it has no width at all.

| Predicted change | Result |
|---|---|
| Large and clear | **Clear increase** or **clear decrease** |
| Large, but not clear | **Possible increase** or **possible decrease** |
| Smaller than 10% | **No clear change** |
| No prediction or no range, for example because a job failed | **No result** |

"Clear" means that the direction is clear, not that the change is at least 10%. The predicted change is always shown, and the range whenever jobs were left to predict.

| Result | What the report adds |
|---|---|
| Clear increase | "The measured jobs clearly point to a higher cost. How much higher is uncertain." |
| Clear decrease, whole list run | The same, with "lower" |
| Clear decrease, part of the list run | "A few expensive jobs that were not run could cancel this saving." |
| Possible change, the range includes 0% | "... includes no change. This may be chance." |
| Possible change, only the paired condition fails | "The measured jobs alone do not show this clearly enough." |
| No clear change | "This does not mean that the cost stays the same." Then each end of the range that reaches 10% is named: "The likely range still includes an increase of X%." If neither does: "The likely range stays below 10% in both directions." If every job was run, nothing |

Three cases override the table:

- **The changed version has errors.** If measured jobs had an application problem on the changed version, and not the same kind of problem on the original, the result says so. Anything other than an increase then becomes **no result**, because an application that stops early looks cheap, and a large increase could be hidden.
- **The changed version always fails.** The AI step and the sample are skipped, with no result, only if every tested job fails on the changed version and none on the original, and the answer cannot be the cause: the changed version sends no request at all, or the check replays real recorded answers and no job sends a request that the original had not sent. Otherwise it may fail only because the check's answer did not suit it, as a simulated answer may not even for the same request, so the sample runs.
- **The run stopped early.** A result from the first steps carries a warning directly below the headline.

## Evidence

The rule was tried on saved costs, without new API calls. This is an exploration on data already seen, not an independent test. The second condition was added after the statistical review, for the reason given above.

The command was also run from start to end on the six changes of [experiment 5](../../experiments/05-pr-agent-paperqa-gptme/results.md) with saved runs. The actual change was inside the likely range each time, but this is a test of the command and not evidence of accuracy, because the data had been seen and half of each list was measured.

Each case was repeated 200 times, with 30 jobs from a list of 600 drawn at random from the recorded jobs.

**How often is a change that is not there reported?** The same version was run twice, in four applications.

| Application | Clear increase | Possible increase | No clear change | Decrease (clear or possible) |
|---|---|---|---|---|
| Airline | 3% | 14% | 77% | 7% |
| Retail | 1% | 1% | 98% | 1% |
| Telecom | 2% | 17% | 69% | 13% |
| PR-Agent, three commands | 2% | 9% | 80% | 10% |

On lists of 25 jobs and on the original lists, a false "clear increase" appeared in at most 5% of samples.

With 200 repetitions, a single share is uncertain by about 3 points near 5% and 7 points near 50%. "At most 5%" is what was observed, not a guarantee.

**How often is an increase found?** Costs were scaled so that the average increase was exactly the one shown.

| Increase | Same version, scaled (4 cases): clear | Same version: clear or possible | All 39 recorded changes, scaled: clear | All 39: clear or possible |
|---|---|---|---|---|
| +20% | 69% | 88% | 41% | 78% |
| +30% | 85% | 99% | 57% | 90% |
| +50% | 94% | 100% | 77% | 97% |

The 39 recorded changes include changes of model and of the whole agent, which affect jobs very unevenly. They are harder than most pull requests. With a +20% increase, 3.6% of samples of these changes reported a decrease (clear or possible). With the same version scaled, none did.

The average error was 10% for the 39 changes. The range held the actual cost in 91% of samples on average, and in 82% in the worst case. With 100 jobs, the average error was 5%, and +20% was clear in 69% of samples.

## Limits

- **A possible increase is often chance.** In up to 17% of samples it appeared although nothing had changed.
- **An increase of 20% can be missed.** It was called "no clear change" in 12% to 19% of samples on average.
- **The recorded cost is one run.** It can be high or low by chance, and every pull request is compared with it. The sample should therefore differ between pull requests, and stay the same within one.
- **Rare, expensive jobs can be missed,** as with every sample.
- **The same kind of error on both versions is treated as harmless,** although both costs may then be too low.
- **Results that pass the 10% limit are too high on average,** because chance helped some of them to pass.
