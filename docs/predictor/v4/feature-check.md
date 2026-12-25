# Version 4, step 1: can job features explain cost changes?

Version 2 predicts how a job's cost changes from one property: its simple estimate, a measure of its size. This check asks whether other properties of a job, called *features*, contain useful information. If they do not, a correction that learns from these features with 30 jobs is not worth building.

| | |
|---|---|
| **Status** | Plan, written on 2026-12-26 before any result was calculated |
| **Cost** | $0 (saved data only) |
| **Current predictor** | [Version 2](../v2/method.md) |

## Who chooses the features

- **People choose the candidates in advance,** from what can be known before the changed application is run. Choosing them after seeing results would select those that fit by chance.
- **The data decides how much each one counts.** A feature without information receives a weight near zero.
- **The features describe numbers, not topics.** Categories such as "document analysis" differ between applications. The features below exist in every record of model requests.

## Candidates

All are taken from the original's record of the job.

| Feature | What it describes |
|---|---|
| Simple estimate (already used by version 2) | The size of the job |
| **Input part of the simple estimate** | Whether the cost comes from reading or from writing |
| **Number of requests** | How many steps the job needed |
| **Input tokens of the first request** | How much material the job started with |

Only three features are added, because 30 measured jobs cannot support many. Tool calls, topics and the text of a job are left out, because not every record contains them.

## Method

1. The 39 comparisons of the [version 3 check](../v3/comparison.md) are used, with **all** jobs measured. This is approximately the best case for a sample of 30 jobs.
2. For each comparison, the changed cost is fitted twice by least squares: with the simple estimate only, and with the three added features.
3. Each job is predicted by a fit that did not include it (*leave-one-out*), so a feature that fits only by chance does not help. Features are centered and scaled on the other jobs, constant ones are dropped, and the minimum-norm solution is used if features duplicate each other (relative cutoff `1e-6`).
4. The remaining variance is measured within the three size groups, because version 2 already balances its sample across them. For `M` jobs, the expected error of the whole list with 30 jobs run is

   `E = sqrt((M - 30) / 30 * sum(M_g * var_g)) / actual total cost`

5. With the features, `E` is multiplied by `sqrt(1.12 * (M - 5) / (M - 2))`. This is the additional cost of learning three more numbers from 30 jobs instead of `M`.
6. If jobs have several recorded runs, `E` is calculated for each pair of one original and one changed run and then averaged. Costs and features are never averaged over runs.
7. Both `E` are averaged within each application, and then over the 10 applications. The **error ratio** is the average with features divided by the average without. Below 1, the features help.

**Also reported,** without influence on the decision: the ratio of each application and comparison, the ratio with each application left out, each feature alone, and a flexible fit with squares, logarithms and products of the features. The last shows whether more complex machine learning could find more.

## Decision rule

**Continue only if the error ratio is at most 0.934.**

An improvement is called clear in this project if it is at least 0.5 percentage points. With 30 jobs, the average error of version 2 is 7.59% if each application counts equally, so `1 - 0.5 / 7.59 = 0.934`.

If the ratio is higher, the feature-based predictor is not built, and the features are not exchanged until the rule is met. With only 10 applications, a result within a few hundredths of the limit is not clear in either direction.

**Changed after a statistical review, before any result was calculated:** the first plan averaged the ratios of single comparisons and required 0.89. A comparison with a tiny error would then have counted as much as one with a large error.

## Limits

- The data has been used before. A good result would justify building the method, not prove that it works.
- Costs are very uneven, so learning from 30 jobs is probably harder than step 5 assumes.
- Only a linear use of three features within one application is tested. A failure says nothing about categories based on the content of a job, or about learning from many applications.
- The features describe the original. They cannot show which jobs will change for a reason that lies in the new version.
