# Prediction method: version 2

Version 2 is the current predictor. It runs jobs in steps and stops when its prediction is precise enough.

| | |
|---|---|
| **Status** | Current predictor |
| **Fixed on** | 2026-12-24, Git tag `predictor-v2` |
| **Code** | [predictor_v2.py](../../../src/foresight/predictor_v2.py). The program checks that this file is unchanged. Its description therefore still names the former location of this document, `docs/predictor-v2.md` |
| **Used in** | Experiments [3](../../experiments/03-holdout/results.md) (passed), [4](../../experiments/04-swe-bench/results.md) (passed narrowly) and [5](../../experiments/05-pr-agent-paperqa-gptme/results.md) (not passed) |
| **Design evidence** | [evidence.md](evidence.md) |

## Differences from version 1

| | Version 1 | Version 2 |
|---|---|---|
| **Number of jobs** | Fixed in advance | Decided while measuring |
| **Correction** | One ratio | A line through the measured jobs |
| **90% range** | Bootstrapping | Formula based on the differences in each size group |
| **Target not reached** | Not reported | Reported as "not reliable yet" |

With the same jobs, both versions were about equally accurate on the development data and in experiment 4. In experiment 3, version 2 was better by 0.9 points, and by 2.0 points with 30 jobs. **Most of the improvement comes from running more jobs, not from the formula.**

## Method

1. **Estimate.** Calculate the simple estimate of every job from its record.
2. **Run 30 jobs,** chosen at random within three size groups: the cheapest 60%, the next 25% and the most expensive 15%.
3. **Predict.** Fit a line between the simple estimates and the measured costs. If its answer is extreme (less than half of the lowest, or more than twice the highest, of two simpler predictions), use a single ratio instead.
4. **Calculate the 90% range** from the distance between the measured jobs and the line. The range includes the uncertainty of small groups and of the line itself.
5. **Stop or continue.** Continue to 50, 75, 100, 150, 200, 300, 400 and 500 jobs, always leaving some jobs to predict. Stop with success when both conditions are met:
   - neither end of the range is further from the prediction than 10% of the total cost of the **whole list** (measured and predicted);
   - at least 100 jobs have been run, or half of the list if it has fewer than 200 jobs.
6. **Stop at a limit.** The default is 500 jobs, and the user may set a limit in money. If the target has not been reached, report "not reliable yet", with the range and the reason.
7. **State the hidden risk.** A kind of job that was never seen may still exist. After `n` of `N` jobs, it could make up to about `q = 3 * N / (n * (N - n))` of the jobs left to predict, with 95% confidence. For a list of 1,000 jobs, `q` is 3.3% after 100 jobs and 1.2% after 500. The report also gives the effect if such jobs cost 10 times as much as predicted.

No step depends on the type of application. Each prediction concerns one application.

## Calculation

Notation: `s` is a job's simple estimate and `y` its measured cost. Size group `g` has `M` jobs, of which `n` were run and `m = M - n` were not. `N` and `S` are the number and total simple estimate of all unseen jobs.

- **Sampling.** Each size group is shuffled once. A step takes the first jobs of each group, in proportion to group size, so a larger sample always contains the smaller one.
- **Weights.** Each measured job has the weight `w = m / n` of its group, the number of unseen jobs it stands for.
- **Line.** With the weighted means `sbar` and `ybar`, `Sxx = sum(w * (s - sbar)^2)` and slope `b = sum(w * (s - sbar) * (y - ybar)) / Sxx`. The slope is 0 if all simple estimates are equal. The prediction is `N * ybar + b * (S - N * sbar)`.
- **Two simpler predictions,** used for the check in step 3: the single ratio, `c * S` with `c = sum(w * y) / sum(w * s)`, and the average, `N * ybar`. If the check fails, the prediction is `c * S`.
- **Residuals.** The signed difference `y - ybar - b * (s - sbar)`, or `y - c * s` when the single ratio is used, divided by `1 - h`. The job's influence is `h = w / sum(w) + w * (s - sbar)^2 / Sxx`, limited to 0.9. The same `h` is used in both cases.
- **Variance.** `V` is the sum over the groups of `u = (m * m / n + m) * var`, where `var` is the variance of the residuals around the group's own mean, divided by `n - 1`. The first part of `u` is the uncertainty of the correction and the second the variation of the unseen jobs. Groups that were run completely are left out.
- **Degrees of freedom.** `V^2 / sum(u^2 / (n - 1))`, and at least 2.5.
- **Range.** With `r = sqrt(V) / prediction`, the ends are the prediction multiplied and divided by `exp(t * sqrt(log(1 + r * r)))`. `t` is the 95% point of Student's t distribution, from the Cornish-Fisher approximation with four terms.

## Special cases

| Case | Behavior |
|---|---|
| Every request is unchanged | No change is predicted and nothing is run, as in version 1 |
| 30 jobs or fewer | All jobs are run, so nothing is left to predict |
| A group with unseen jobs and only one measured job | No range, so "not reliable yet" |
| All measured costs are zero | The prediction is zero with no range, so "not reliable yet" |
| Every measured job matches the line exactly | The range has no width. The hidden risk is still stated |
| A simple estimate of zero or less, or a negative cost | Error |
| A step would exceed the money limit, or is interrupted | The last complete step is used. An incomplete step would favor cheap jobs. Unfinished jobs and all money spent are reported |
| An empty job list | Error |

## Limits

- **Rare, expensive jobs can be missed.** No sampling method can rule this out.
- **A narrow range is not proof.** Samples that miss expensive jobs look both cheap and even, so wrong success reports are mostly too low.
- **Stopping early favors lucky samples.** After a success report, the range can be right clearly less often than 90%.
- **The target needs a long list.** On short lists, much of the total has to be measured instead of predicted.
- The size of the first sample and of the later steps are choices, not measured facts.
