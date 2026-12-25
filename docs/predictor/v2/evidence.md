# Version 2: design evidence

This document contains the measurements that led to the design of [version 2](method.md). They show why its rules were chosen, not how well it works on new data. For that, see [experiments 3 to 5](../../experiments/README.md).

**Reading the tables.** They were made with two earlier rules, unless stated otherwise: the 10% target applied to the jobs not run, and never more than half of a list was run. Both were later changed ([decision 9](../../decisions/decisions.md#9-apply-the-target-to-the-whole-list)).

Everything below uses the four open applications (14 comparisons) and recorded data, at no cost. The locked data was not used. "Wrongly reported" means that version 2 said the target was reached, although the error was larger than stated.

## By length of the job list

| Job list | Jobs run | Average error | Within 10% | In 90% range (lowest comparison) | Target reached | Within 10%, when reached |
|---|---|---|---|---|---|---|
| Real, 50 to 114 jobs | 46 | 13.8% | 51% | 91% (88%) | 0% | not applicable |
| Simulated, 200 | 100 | 8.9% | 68% | 90% (88%) | 19% | 95% |
| Simulated, 300 | 138 | 7.2% | 76% | 90% (89%) | 26% | 96% |
| Simulated, 1,000 | 271 | 4.6% | 91% | 90% (88%) | 71% | 96% |
| Simulated, 3,000 | 249 | 4.1% | 94% | 90% (88%) | 82% | 95% |

Simulated lists are drawn with repeats from the recorded jobs, so they show the effect of length, not of greater variety. When the target was reached on lists of 1,000, the range held the actual cost in 90% of cases (88% in the lowest comparison).

## By application, with 1,000 simulated jobs

| Application | Average jobs run | Target reached | Average error | Cost of the sample |
|---|---|---|---|---|
| Retail | 100 | 100% | 2.9% | $3 to $33 |
| Airline | 129 to 161 | 100% | 3.8% to 4.2% | $3 to $51 |
| AppWorld, model changes | 218 to 497 | 3% to 100% | 4.4% to 5.4% | $317 to $453 |
| AppWorld, `openai_solo` | 331 | 100% | 4.6% | about $7,500 |
| BrowseCompPlus, `claude_code` | 152 | 100% | 4.2% | $43 |
| BrowseCompPlus, other changes | 500 | 0% | 5.8% to 8.3% | $42 to $190 |

A target of 20% used 93 jobs on average, about a third as many. That test had a limit of 300 jobs and did not include the half-list rule or the minimum of 100 jobs. A limit in money is necessary for expensive applications.

## Rare expensive jobs

Share of all cases in which version 2 wrongly reported that the target was reached, with 1,000 simulated jobs.

| Situation | Nothing else changed: error over 10% (over 20%) | In the 14 comparisons: error over 10% (over 20%) |
|---|---|---|
| No rare jobs | not applicable | 3% (0%) |
| 1% of jobs cost 3 times as much | 0% (0%) | 3% (0%) |
| 1% of jobs cost 10 times as much | 11% (0%) | 10% (0%) |
| 1% of jobs cost 30 times as much | **44% (34%)** | **16% (14%)** |
| 1% of jobs cost 100 times as much | **36% (36%)** | **15% (15%)** |

This is the main remaining danger, and the reason for step 7. When every measured job matches its estimate, the range becomes very narrow, although rare jobs may exist. The report must not present such a range as proof.

## Artificial jobs that differ more

With 1,000 different artificial jobs whose costs change unevenly, version 2 reached the target in 84% of cases when the unevenness was moderate. Its range then held the actual cost 83% of the time. With larger unevenness it never reported success with 500 jobs.

## Rules added after the statistical review

| Rule | Effect |
|---|---|
| **Never more than half of the list** (since removed) | On the real lists, 46 jobs instead of 67, and an average error of 13.8% instead of 16.3% for the jobs not run. For the whole list, however, the error is larger with this rule (see the next section) |
| **No success before 100 jobs** | About 5% more jobs on lists of 1,000. When nothing else changed and 1% of jobs cost 30 times as much, wrong reports fell from 75% to 44% |

## Error for the same whole job list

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

## Limits of this evidence

- **The figures are optimistic.** The same data was used to choose the method and to measure it, and many variants were tried.
- **Simulated lists contain no job more extreme than those recorded.** Real applications may differ more.
- **Stopping when the range looks narrow favors lucky samples.** The range can then be right clearly less often than 90%: 83% in one test. Samples that miss expensive jobs look both cheap and even, so wrong reports are mostly too low.
- **The 14 comparisons share four applications,** so they are not 14 independent tests.
