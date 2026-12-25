# Prediction method: version 3

Version 3 changes one thing in [version 2](predictor-v2.md): the simple estimate is corrected only as far as the sample gives evidence for it. This technique is called *shrinkage*.

| | |
|---|---|
| **Status** | Design. Written on 2026-12-26, before version 3 was calculated on any recorded data |
| **Current predictor** | Version 2 stays the default until version 3 has passed a test on new data |

## Why

Version 2 always moves its prediction all the way to what the sample suggests. If the simple estimate was already right, this replaces a good number with one that contains the luck of the sample. In the [three-application test](three-apps-results.md), this happened with PR-Agent: the average error was 3.3%, against 1.7% for the simple estimate.

## Method

Sampling, the number of jobs, the fitted line and the 90% range are those of version 2. After version 2 has predicted the cost of the jobs not run:

1. **Difference.** `D = P - S`, where `P` is the prediction of version 2 and `S` the total simple estimate of the jobs not run.
2. **Uncertainty of the correction.** `Vc` is the part of version 2's variance that comes from having measured only some jobs: the sum over the size groups of `m * m / n * var`. The variation of the unseen jobs themselves is not included, because it affects both predictions.
3. **Weight.** `k = max(0, 1 - Vc / D^2)`.
4. **Prediction.** `S + k * D`.

| Evidence | `D^2 / Vc` | Weight `k` | Prediction |
|---|---|---|---|
| The difference is no larger than chance would give | 1 or less | 0 | The simple estimate |
| Some evidence | 4 | 0.75 | Three quarters of the way to version 2 |
| Strong evidence | 25 | 0.96 | Almost version 2 |

**Origin of the formula.** If `B` is the true error of the simple estimate, the weight with the smallest expected squared error is `B^2 / (B^2 + Vc)`. `B` is unknown, but `D^2 - Vc` is an unbiased estimate of `B^2`. Using it gives the formula above. It contains no number that was chosen from Foresight's results.

### The range

The 90% range of version 2 is reported **unchanged**, around version 2's prediction. The prediction of version 3 is usually not in its middle.

- A narrower range would claim that the simple estimate is right whenever the sample does not show otherwise. That is not known.
- The prediction of version 3 is at most `sqrt(Vc)` from that of version 2, and the range reaches further than that on both sides. It therefore contains the prediction, except possibly for rounding in extreme cases, which a test checks.
- How often the range contains the actual cost is the same as in version 2, by construction. **Version 3 does not solve the range that was too narrow for gptme.**

### Stopping

The decision to run more jobs uses version 2's prediction and range, so both versions run exactly the same jobs. "Target reached" then means that the range is at most 10% wide on each side of version 2's prediction. The report must not say that the range is within 10% of version 3's prediction.

### Special cases

| Case | Behavior |
|---|---|
| No range is known, or version 2's prediction is not positive | Version 2's prediction (`k = 1`), because the evidence cannot be judged |
| Every measured job matches the line exactly (`Vc = 0`) | `k = 1`. If `D` is also 0, both predictions are equal |
| All jobs run, or nothing changed | As in version 2 |

## What theory predicts

Before any recorded data was used, the error was simulated with artificial jobs. The table shows the error of version 3 divided by that of version 2. "True error" is the error of the simple estimate for the jobs not run, in units of `sqrt(Vc)`.

| True error of the simple estimate | 30 of 60 jobs | 100 of 500 jobs |
|---|---|---|
| 0 | 0.82 | 0.69 |
| 1 | 0.97 | 0.95 |
| 2 | 1.11 | 1.16 |
| 2.5 | 1.12 | 1.18 |
| 4 | 1.06 | 1.09 |
| 6 | 1.02 | 1.04 |

**This is a trade, not a free improvement.** Version 3 is better when the simple estimate is right or nearly right, up to 18% worse when it is moderately wrong, and nearly equal when it is very wrong. No formula of this kind can be better everywhere.

A smoother weight, `D^2 / (D^2 + Vc)`, gains less when the simple estimate is right (0.86 and 0.76) and loses less otherwise (at most 1.06 and 1.09). The formula above was chosen because the purpose of version 3 is to stay close to a correct simple estimate. The smoother weight is reported for comparison and is not a candidate for replacing it after the results are seen.

## Comparison on recorded data

This comparison costs nothing. **It is a check during development, not evidence that version 3 works,** because the results of versions 1 and 2 on this data are known and led to the design.

**Data.** All recorded comparisons with more than 30 jobs:

| Source | Comparisons | Jobs run |
|---|---|---|
| Open data of the [independent validation](phase2.md) | 14 | 30 |
| [Holdout test](holdout.md) | 8 | 30, and as version 2 decides with a limit of 75 |
| [Long-list test](long-list.md) | 11 | 30, and as version 2 decides with a limit of 100 |
| [Three applications](three-apps-results.md) | 6 | 10, 20 and 30 |

The [first experiment](experiments.md) is left out: its lists have 25 jobs for each application, and version 2 runs all jobs of a list that short.

**Methods,** all with the same samples: version 2, version 3, the simple estimate, the smoother weight, and PPI++. PPI++ (*prediction-powered inference*) is a published method that also combines cheap predictions with a few measurements. It is included to check the expectation that it is nearly the same as version 2.

**Settings.** 1,000 repetitions with seed 0, and the same sampling order as in the earlier tests. The error concerns the whole list, including measured jobs. The error for the jobs not run is also reported.

**Decision rule, fixed before the results.** Version 3 goes forward to a test on new data if, with the largest number of jobs of each source:

1. its average error over all 39 comparisons is not larger than that of version 2;
2. in no comparison is its average error more than 1 percentage point larger than that of version 2;
3. for PR-Agent, its average error over the two changes is smaller than that of version 2.

If a condition is missed, version 3 is not adopted, and the result is recorded. The formula is not adjusted until it passes.

**After that.** Version 3 becomes the default only after a test on changes that were not used here, with criteria fixed in advance. That test needs paid requests and the owner's approval.

## Limits

- Shrinkage uses the same measurements as version 2. It cannot find rare, expensive jobs that the sample missed. In that case it may also trust a wrong simple estimate more, because the sample shows no difference.
- `D` and `Vc` come from the same sample. With few jobs, both are uncertain, and so is the weight.
- It never gives a large advantage over both methods. At best it is close to the better of the two.
