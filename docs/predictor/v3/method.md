# Prediction method: version 3

Version 3 changes one thing in [version 2](../v2/method.md): the simple estimate is corrected only as far as the sample gives evidence for it. This technique is called *shrinkage*.

| | |
|---|---|
| **Status** | **Not adopted.** Two of three conditions were missed. See the [comparison](comparison.md) |
| **Fixed on** | 2026-12-26, after two statistical reviews and before version 3 was calculated on any recorded data |
| **Current predictor** | [Version 2](../v2/method.md) |
| **Code** | [predictor_v3.py](../../../src/foresight/predictor_v3.py) |

The text below was written before the result was known. Only this table was changed afterward.

## Why

Version 2 always moves its prediction all the way to what the sample suggests. If the simple estimate was already right, this replaces a good number with one that contains the luck of the sample. In [experiment 5](../../experiments/05-pr-agent-paperqa-gptme/results.md), this happened with PR-Agent: the average error was 3.3%, against 1.7% for the simple estimate.

## Method

Sampling, the number of jobs and the fitted line are those of version 2. After version 2 has predicted the cost of the jobs not run:

1. **Difference.** `D = P - S`, where `P` is the prediction of version 2 and `S` the total simple estimate of the jobs not run.
2. **Uncertainty of the correction.** `Vc` is the part of version 2's variance that comes from having measured only some jobs: the sum over the size groups of `m * m / n * var`. The variation of the unseen jobs themselves is not included. If version 2 used its single ratio `c`, `Vc` is multiplied by `(S / sum(w * s))^2`, because the uncertainty of `c` applies to the total `S`.
3. **Weight.** `k = D^2 / (D^2 + Vc)`, and 0 if `D` is 0.
4. **Prediction.** `S + k * D`.

| Evidence | `D^2 / Vc` | Weight `k` | Prediction |
|---|---|---|---|
| No difference | 0 | 0 | The simple estimate |
| A difference as large as chance would give | 1 | 0.5 | Halfway to version 2 |
| Clear evidence | 4 | 0.8 | Four fifths of the way |
| Strong evidence | 25 | 0.96 | Almost version 2 |

**Origin of the formula.** If the average error of the simple estimate were known to be `B`, the weight with the smallest expected squared error would be `B^2 / (B^2 + Vc)`. `B` is unknown, so the observed `D` takes its place. The formula contains no number chosen from Foresight's results.

**Choice between two weights.** The first draft used `max(0, 1 - Vc / D^2)`. The review showed that this weight is 0 whenever a single measured job is far more expensive than expected and the others match, *however* expensive it is. A missed increase is the most harmful error for this product. The weight above keeps about half of such a correction, and less if the job already had a large estimate. It also loses about half as much as the first draft at a true error of about 2 (defined [below](#what-theory-predicts)). It was chosen before any result was seen. The first draft is reported for comparison only.

### The range

Version 2's 90% range is kept, although the prediction of version 3 is usually not in its middle. A narrower range would claim that the simple estimate is right whenever the sample does not show otherwise.

The prediction is at most half of `sqrt(Vc)` from that of version 2, so it is normally inside the range. If the costs vary extremely, it can fall below the lower end. The range is then extended to include it. The range therefore contains the actual cost at least as often as in version 2. **Version 3 does not solve the range that was too narrow for gptme.**

### Stopping

The decision to run more jobs is version 2's, so both versions run exactly the same jobs. The result also gives the distance from version 3's prediction to the further end of the range, as a share of the cost of the whole list. Version 3 reports "within the target" only if version 2 stopped for that reason and this distance is at most 10%.

### Special cases

| Case | Behavior |
|---|---|
| No range is known, or version 2's prediction is not positive | Version 2's prediction (`k = 1`), because the evidence cannot be judged |
| Every measured job matches the line exactly (`Vc = 0`) and `D` is not 0 | `k = 1` |
| All jobs run, or nothing changed | As in version 2 |

## What theory predicts

Artificial jobs only. The table shows the average error of version 3 divided by that of version 2, when one fixed list is sampled repeatedly, as in the comparison below. A value below 1 means that version 3 is better. The first draft's weight is in brackets.

The **true error** is the average error of the simple estimate, divided by the uncertainty of the correction, `sqrt(Vc)`. At 0 the simple estimate is right on average. At 6 it is wrong by far more than chance can explain.

| True error | 30 of 60 jobs | 100 of 500 jobs | 30 of 500 jobs |
|---|---|---|---|
| 0 | 0.77 (0.65) | 0.71 (0.59) | 0.70 (0.59) |
| 0.5 | 0.83 (0.77) | 0.77 (0.72) | 0.76 (0.71) |
| 1 | 0.96 (0.99) | 0.91 (0.95) | 0.89 (0.93) |
| 1.25 | 1.01 (1.07) | 0.98 (1.05) | 0.96 (1.03) |
| 1.5 | 1.04 (1.13) | 1.03 (1.13) | 1.02 (1.12) |
| 2 | 1.08 (1.17) | 1.09 (1.21) | 1.09 (1.21) |
| 2.5 | 1.08 (1.14) | 1.11 (1.20) | 1.12 (1.22) |
| 3 | 1.06 (1.10) | 1.11 (1.17) | 1.12 (1.19) |
| 4 | 1.04 (1.05) | 1.07 (1.10) | 1.09 (1.12) |
| 6 | 1.02 (1.02) | 1.04 (1.04) | 1.05 (1.05) |

To reproduce it: `uv run python -m validation.compare_v3 --theory`.

**This is a trade, not a free improvement.** Version 3 is better when the simple estimate is right or nearly right, up to about 12% worse when it is moderately wrong, and nearly equal when it is very wrong. No formula of this kind can be better everywhere. The break-even point is a true error of about 1.25 to 1.4.

## Comparison on recorded data

This comparison costs nothing. **It is a check during development, not evidence that version 3 works,** because the results of versions 1 and 2 on this data are known and led to the design.

| Source | Comparisons | Jobs run |
|---|---|---|
| Open data of the [experiment 2](../../experiments/02-exgentic-tau2/protocol.md) | 14 | 30 |
| [Experiment 3](../../experiments/03-holdout/protocol.md), holdout | 8 | 30, and as version 2 decides with a limit of 75 |
| [Experiment 4](../../experiments/04-swe-bench/protocol.md), long lists | 11 | 30, and as version 2 decides with a limit of 100 |
| [Experiment 5](../../experiments/05-pr-agent-paperqa-gptme/results.md) | 6 | 20 and 30 |

For the open data and experiment 5, the largest number of jobs is also 30. These 20 of the 39 comparisons are therefore the same at both sizes in the decision rule.

[Experiment 1](../../experiments/01-internal-apps/protocol.md) is left out: its lists have 25 jobs for each application, and version 2 runs all jobs of a list that short.

**Methods,** all with the same samples: version 2, version 3, the simple estimate, the first draft's weight, and PPI++. PPI++ (*prediction-powered inference*) is a published method that also combines cheap predictions with a few measurements. Here its weight is fitted on all measured jobs together: `cov(y, s) / var(s)`, the best value for predicting the jobs not run. The published formula has a further factor, because it estimates a different quantity. It is included to check the expectation that it is nearly the same as version 2.

**Settings.** 1,000 repetitions with seed 0, and the sampling order of the earlier tests. The error concerns the whole list, unless stated otherwise. The error for the jobs not run, the average signed error, the average with each application counted equally, and the frequency of special cases are also reported.

**Rare, expensive jobs.** In lists of 1,000 jobs drawn from the open data, 1% of jobs are made 10 or 30 times as expensive, and 100 jobs are run. The average signed error is reported separately for two situations: the changes of the 14 comparisons, and an application in which nothing else changed.

**Decision rule, fixed before the results.** Version 3 goes forward to a test on new data if:

1. its average error over all 39 comparisons is not larger than that of version 2, both with 30 jobs and with the largest number of jobs of each source;
2. in no comparison, at either size, is its average error more than 1 percentage point larger for the whole list, or more than 15% larger in relative terms for the jobs not run;
3. for PR-Agent, its average error over the two changes is smaller than that of version 2. This is almost certain by construction, and only checks that the program works.

An average difference of less than 0.5 points is called "no clear difference". The 39 comparisons come from about 10 applications, so they are not 39 independent tests. If a condition is missed, version 3 is not adopted, and the formula is not adjusted until it passes. Meeting all of them means only that version 3 is worth testing on new data.

**After that.** Version 3 becomes the default only after a test on changes that were not used here, with criteria fixed in advance. That test needs paid requests and the owner's approval.

## Limits

- Shrinkage uses the same measurements as version 2. It cannot find rare, expensive jobs that the sample missed.
- **It makes predictions too low when only one expensive job was found.** Version 2 counts such a job in full, and version 3 only about half. The report therefore also shows what the sample alone suggests.
- `D` and `Vc` come from the same sample. With few jobs, both are uncertain, and so is the weight.
- It never gives a large advantage over both methods. At best it is close to the better of the two.
