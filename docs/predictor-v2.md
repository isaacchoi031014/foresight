# Prediction method: version 2

This document describes the current predictor, its formulas and the evidence used to design it. The implementation is [predictor_v2.py](../src/foresight/predictor_v2.py).

**Reading the evidence.** The design first applied the 10% target to the jobs not run, and never ran more than half of a list. The target now concerns the whole list, and the half-list rule has been removed ([decision 9](decisions.md#9-apply-the-target-to-the-whole-list)). Unless stated otherwise, the tables under [Evidence](#evidence) were made with the earlier rules. The final tests are described in the [evaluation summary](evaluation.md).

## Summary

- **Error falls mainly by running more jobs, not by using a cleverer formula.** With the same number of jobs, version 2 is about as accurate as version 1.
- **Version 2 decides how many jobs to run,** gives a narrower range, and says when the target of 10% has not been reached.
- **The target needs a long job list.** On simulated lists of 1,000 jobs, the average error was 4.6%. On the real lists of 50 to 114 jobs it was 13.8%. These figures concern only the jobs not run.
- **One weakness remains.** A few jobs that become 30 or 100 times more expensive can still be missed. No sampling method can rule this out, so the report must say so.

## Method

1. **Estimate.** Calculate the simple estimate of every job from its record, as now.
2. **Run 30 jobs,** chosen at random within the three size groups, as now.
3. **Predict.** Fit a line between the simple estimates and the measured costs. If the line gives an extreme answer (less than half of the lowest, or more than twice the highest, of two simpler predictions), use the current single ratio.
4. **Calculate a 90% range** from how far the measured jobs are from the line in each size group. It includes the uncertainty of small groups and of the line itself.
5. **Stop or continue.** Continue to 50, 75, 100, 150, 200, 300, 400 and 500 jobs, always leaving some jobs to predict. Jobs already run are kept. The target concerns the **whole list**: the measured cost of the jobs run plus the predicted cost of the others. Stop and report "within the target range" when both statements are true:
   - neither end of the range is further from the prediction than 10% of that total;
   - at least 100 jobs have been run, or half of the list if it has fewer than 200 jobs.
6. **Stop at a limit.** The default limit is 500 jobs, and the user may set a limit in money. If the target has not been reached, report "not reliable yet", with the range and the reason for stopping. The reason is "end of the list" if no further step would leave a job to predict.
7. **Always state the hidden risk** separately: "We ran {n} of {N} jobs. A kind of job that we never saw could still make up to about {q}% of the jobs left to predict. If that many jobs of average size cost 10 times as much as predicted, the remaining cost would be about {9q}% higher." Here `q` is `3 * N / (n * (N - n))`, and at most 100%. It follows from the usual rule that a kind of job never seen in `n` random jobs makes up at most about `3 / n` of the list, with 95% confidence. For a list of 1,000, `q` is 3.3% after 100 jobs and 1.2% after 500.

No step depends on the type of application. Each prediction concerns one application, and only the jobs that were not run.

### Calculation

Notation: `s` is a job's simple estimate and `y` its measured cost. Size group `g` has `M` jobs, of which `n` were run and `m = M - n` were not. `N` and `S` are the number and total simple estimate of all unseen jobs.

- **Sampling.** Each size group is shuffled once. A step takes the first jobs of each group, in proportion to group size, so a larger sample always contains the smaller one.
- **Weights.** Each measured job has the weight `w = m / n` of its group, the number of unseen jobs it stands for.
- **Line.** With the weighted means `sbar` and `ybar`, `Sxx = sum(w * (s - sbar)^2)` and slope `b = sum(w * (s - sbar) * (y - ybar)) / Sxx`. The slope is 0 if all simple estimates are equal. The prediction is `N * ybar + b * (S - N * sbar)`.
- **Two simpler predictions,** used for the check in step 3: the single ratio, `c * S` with `c = sum(w * y) / sum(w * s)`, and the average, `N * ybar`. If the check fails, the prediction is `c * S`.
- **Residuals.** The signed difference `y - ybar - b * (s - sbar)`, or `y - c * s` when the single ratio is used, divided by `1 - h`. The job's influence is `h = w / sum(w) + w * (s - sbar)^2 / Sxx`, limited to 0.9. The same `h` is used in both cases.
- **Variance.** `V` is the sum over the groups of `u = (m * m / n + m) * var`, where `var` is the variance of the residuals around the group's own mean, divided by `n - 1`. The first part of `u` is the uncertainty of the correction and the second the variation of the unseen jobs. Groups that were run completely are left out.
- **Degrees of freedom.** `V^2 / sum(u^2 / (n - 1))`, and at least 2.5.
- **Range.** With `r = sqrt(V) / prediction`, the ends are the prediction multiplied and divided by `exp(t * sqrt(log(1 + r * r)))`. `t` is the 95% point of Student's t distribution, from the Cornish-Fisher approximation with four terms.

### Special cases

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

## Evidence

Everything below uses the four open applications (14 comparisons) and recorded data, at no cost. The locked data was not used. "Wrongly reported" means that version 2 said the target was reached, although the error was larger than stated.

### By length of the job list

| Job list | Jobs run | Average error | Within 10% | In 90% range (lowest comparison) | Target reached | Within 10%, when reached |
|---|---|---|---|---|---|---|
| Real, 50 to 114 jobs | 46 | 13.8% | 51% | 91% (88%) | 0% | not applicable |
| Simulated, 200 | 100 | 8.9% | 68% | 90% (88%) | 19% | 95% |
| Simulated, 300 | 138 | 7.2% | 76% | 90% (89%) | 26% | 96% |
| Simulated, 1,000 | 271 | 4.6% | 91% | 90% (88%) | 71% | 96% |
| Simulated, 3,000 | 249 | 4.1% | 94% | 90% (88%) | 82% | 95% |

Simulated lists are drawn with repeats from the recorded jobs, so they show the effect of length, not of greater variety. When the target was reached on lists of 1,000, the range held the actual cost in 90% of cases (88% in the lowest comparison).

### By application, with 1,000 simulated jobs

| Application | Average jobs run | Target reached | Average error | Cost of the sample |
|---|---|---|---|---|
| Retail | 100 | 100% | 2.9% | $3 to $33 |
| Airline | 129 to 161 | 100% | 3.8% to 4.2% | $3 to $51 |
| AppWorld, model changes | 218 to 497 | 3% to 100% | 4.4% to 5.4% | $317 to $453 |
| AppWorld, `openai_solo` | 331 | 100% | 4.6% | about $7,500 |
| BrowseCompPlus, `claude_code` | 152 | 100% | 4.2% | $43 |
| BrowseCompPlus, other changes | 500 | 0% | 5.8% to 8.3% | $42 to $190 |

A target of 20% used 93 jobs on average, about a third as many. That test had a limit of 300 jobs and did not include the half-list rule or the minimum of 100 jobs. A limit in money is necessary for expensive applications.

### Rare expensive jobs

Share of all cases in which version 2 wrongly reported that the target was reached, with 1,000 simulated jobs.

| Situation | Nothing else changed: error over 10% (over 20%) | In the 14 comparisons: error over 10% (over 20%) |
|---|---|---|
| No rare jobs | not applicable | 3% (0%) |
| 1% of jobs cost 3 times as much | 0% (0%) | 3% (0%) |
| 1% of jobs cost 10 times as much | 11% (0%) | 10% (0%) |
| 1% of jobs cost 30 times as much | **44% (34%)** | **16% (14%)** |
| 1% of jobs cost 100 times as much | **36% (36%)** | **15% (15%)** |

This is the main remaining danger, and the reason for step 7. When every measured job matches its estimate, the range becomes very narrow, although rare jobs may exist. The report must not present such a range as proof.

### Artificial jobs that differ more

With 1,000 different artificial jobs whose costs change unevenly, version 2 reached the target in 84% of cases when the unevenness was moderate. Its range then held the actual cost 83% of the time. With larger unevenness it never reported success with 500 jobs.

### Rules added after the statistics review

| Rule | Effect |
|---|---|
| **Never more than half of the list** (since removed) | On the real lists, 46 jobs instead of 67, and an average error of 13.8% instead of 16.3% for the jobs not run. For the whole list, however, the error is larger with this rule (see the next section) |
| **No success before 100 jobs** | About 5% more jobs on lists of 1,000. When nothing else changed and 1% of jobs cost 30 times as much, wrong reports fell from 75% to 44% |

### Error for the same whole job list

The figures above concern only the jobs that were not run. This group shrinks as more jobs are run, so it is not a fixed basis for comparing methods. The table below compares every method on the same total: the cost of the whole list, with measured costs for the jobs that were run and predictions for the others.

| Job list | Version 1, 30 jobs | Version 2, 30 jobs | Version 2 | Version 2 without the half-list rule |
|---|---|---|---|---|
| Real, 50 to 114 jobs | 9.8% | 9.4% | 6.6% (46 jobs) | 4.1% (71 jobs) |
| Simulated, 200 | 10.9% | 10.6% | 4.4% (100 jobs) | 2.7% (140 jobs) |
| Simulated, 300 | 11.4% | 11.1% | 3.7% (138 jobs) | 2.9% (175 jobs) |
| Simulated, 1,000 | 11.5% | 11.2% | 3.2% (271 jobs) | 3.2% (271 jobs) |
| Simulated, 3,000 | 11.8% | 11.4% | 3.8% (249 jobs) | 3.8% (249 jobs) |

- The error for the whole list falls clearly, but because more jobs are run. With 30 jobs each, the two versions are almost equal.
- Part of the improvement on short lists comes from measuring instead of predicting. On the real lists, the jobs run make up 51% of the total cost.
- For the whole list, running more jobs always helped. The half-list rule only helps the prediction of the remaining jobs.

## Ideas that were rejected

| Idea | Why |
|---|---|
| **An allowance for hidden expensive jobs** (raising the range as if one more job had cost 10 times as much) | It needed 388 jobs instead of 271 and reached the target less often (57% instead of 71%). It reduced wrong reports in the 14 comparisons, but when nothing else changed it was hardly better than the minimum of 100 jobs |
| **Sampling more of the expensive jobs** | The error was slightly smaller, but the sample cost about 25% more. The money buys about the same accuracy as running more ordinary jobs |
| **Limiting extreme jobs** | The error changed little, and predictions became too low with small samples |
| **An 80% range for stopping** | In a test without the minimum of 100 jobs, it needed fewer jobs (192 instead of 258), but fewer predictions were within 10% (84% instead of 89%) |

Averaging several past runs of each job gave a small gain where it could be tested. It may be added when customers' records contain repeated jobs.

## Limits

- **The figures are optimistic.** The same data was used to choose the method and to measure it, and many variants were tried.
- **Simulated lists contain no job more extreme than those recorded.** Real applications may differ more.
- **Stopping when the range looks narrow favors lucky samples.** The range can then be right clearly less often than 90%: 83% in one test. Samples that miss expensive jobs look both cheap and even, so wrong reports are mostly too low.
- **The 14 comparisons share four applications,** so they are not 14 independent tests.
- The size of the first sample and the later steps are choices, not measured facts.

## Final test

The locked data (SWE-bench and telecom) was graded once, as described in [holdout.md](holdout.md). Version 2 passed, but the test did not support its stopping rule, and a plain average was equally accurate. See [holdout-results.md](holdout-results.md). It can test accuracy, the range and success reports on lists of about 100 jobs. It cannot test lists of 1,000 jobs, or jobs rarer than about 1%. Version 2 was later tested on lists of about 500 jobs and passed narrowly. See [long-list-results.md](long-list-results.md).
