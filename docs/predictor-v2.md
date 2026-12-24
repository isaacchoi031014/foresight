# Design proposal: predictor v2

**Status:** Proposal, written on 2026-12-24. Not approved and not built. The first draft was reviewed by the `statistics-reviewer`, and this version includes its corrections. The current predictor (`predictor-v1`) is unchanged.

## Summary

- **Error falls mainly by running more jobs, not by using a cleverer formula.** With the same number of jobs, version 2 is about as accurate as version 1.
- **Version 2 decides how many jobs to run,** gives a narrower range, and says when the target has not been reached.
- **One weakness remains.** A few jobs that become 30 or 100 times more expensive can still be missed. No sampling method can rule this out, so the report must say so.

## Proposed method

1. **Estimate.** Calculate the simple estimate of every job from its record, as now.
2. **Run 30 jobs,** chosen at random within the three size groups, as now.
3. **Predict.** Fit a line between the simple estimates and the measured costs. If the line gives an extreme answer (less than half of the lowest, or more than twice the highest, of two simpler predictions), use the current single ratio.
4. **Calculate a 90% range** from how far the measured jobs are from the line in each size group. It includes the uncertainty of small groups and of the line itself.
5. **Stop or continue.** If the range is within the target, stop and report "within the target range". Otherwise continue to 50, 75, 100, 150, 200 and 300 jobs.
6. **Stop at a limit** on jobs or money chosen by the user. If the target has not been reached, report "not reliable yet", with the range and the likely cost of continuing.
7. **Always state the hidden risk** separately, for example: "No sampled job became far more expensive. If 1% of all jobs cost 30 times as much, the total would be about 29% higher."

No step depends on the type of application.

## Evidence

Everything below uses the four open applications (14 comparisons) and recorded data, at no cost. The locked data was not used.

### Real lists of 50 to 114 jobs

This is the most realistic evidence, because no job is repeated. Both versions ran 30 jobs.

| Method | Average error | Within 10% | Within 20% | In 90% range (lowest comparison) | Range width, average (median) |
|---|---|---|---|---|---|
| Version 1 | 15.5% | 46% | 72% | 94% (88%) | 228% (81%) |
| Version 2 | 14.8% | 48% | 74% | 92% (89%) | 74% (66%) |

The errors are almost the same. The range is much narrower where version 1's was extreme. Automatic stopping does not help on such short lists: the target of 20% was always reached for retail, but rarely for the other applications. Few jobs remain to be predicted. In one comparison, the range held the actual cost in only 57% of the cases where the target was reached.

### Simulated lists of 1,000 jobs

These are drawn with repeats from the recorded jobs, to represent a larger application.

| Method | Jobs run | Average error | Within 20% | In 90% range (lowest comparison) | Range width, average (median) |
|---|---|---|---|---|---|
| Version 1 | 30 | 11.5% | 82% | 96% (88%) | 183% (65%) |
| Version 1 | 75 | 7.7% | 93% | 96% (90%) | 128% (42%) |
| Version 1 | 150 | 5.7% | 97% | 97% (91%) | 96% (31%) |
| Version 2, fixed | 30 | 11.5% | 83% | 92% (89%) | 56% (48%) |
| Version 2, fixed | 150 | 5.4% | 97% | 90% (88%) | 23% (19%) |
| **Version 2, target 20%** | **93 on average** | **7.3%** | **96%** | **89% (85%)** | **30% (31%)** |

Version 2 reached the target in 96% of cases, and 96% of those predictions were within 20%. In the weakest comparison, 90% were.

### Jobs needed

| Application | Average jobs run for a target of 20% | Target reached |
|---|---|---|
| Retail | 30 to 32 | 100% |
| Airline | 41 to 49 | 100% |
| AppWorld | 63 to 120 | 100% |
| BrowseCompPlus, `claude_code` | 47 | 100% |
| BrowseCompPlus, other agents | 167 to 235 | 98% to 100% |
| BrowseCompPlus, Kimi K2.5 | 282 | 46% |

The sample costs $1 to $16 for airline and retail and $13 to $107 for BrowseCompPlus. For AppWorld it costs $66 to $118 for a change of model, and about $1,800 for `openai_solo`. A limit in money is therefore necessary.

### Rare expensive jobs

These are the shares of cases in which version 2 reported that the target was reached, although the error was more than 20%.

| Situation | Nothing else changed | In the 14 comparisons |
|---|---|---|
| 1% of jobs cost 3 times as much | 0% | 4% |
| 1% of jobs cost 10 times as much | 0% | 6% |
| 1% of jobs cost 30 times as much | **60%** | **39%** |
| 1% of jobs cost 100 times as much | **74%** | **51%** |

This is the main remaining danger, and the reason for step 7.

### Artificial jobs that differ more

With 1,000 different artificial jobs whose costs change much more unevenly, version 2 was cautious but not perfect. In the less extreme of two such cases it reported success in 41% of cases, and the range then held the actual cost only 69% of the time. In the more extreme case it almost never reported success, but its range held the actual cost only 80% of the time.

## Ideas that were rejected

| Idea | Why |
|---|---|
| **An allowance for hidden expensive jobs** (raising the range as if one more job had cost 10 times as much) | It raised the average from 93 to 164 jobs. It helped with jobs at 10 times the cost, but with 1% of jobs at 30 times, wrong reports only fell from 60% to 52% when nothing else changed |
| **Sampling more of the expensive jobs** | The error was slightly smaller, but the sample cost about 25% more. The money buys about the same accuracy as running more ordinary jobs |
| **Limiting extreme jobs** | The error changed little, and predictions became too low with small samples |
| **A target of 10%** | In an earlier version of the test, with the allowance, it was reached in only 47% of cases with up to 300 jobs |

Averaging several past runs of each job gave a small gain where it could be tested. It may be added when customers' records contain repeated jobs.

## Limits

- **The figures are optimistic.** The same data was used to choose the method and to measure it, and many variants were tried.
- **Simulated lists contain no job more extreme than those recorded.** Real applications may differ more.
- **Stopping when the range looks narrow favors lucky samples.** The range is therefore right slightly less often than 90%.
- The size of the first sample and the later steps are choices, not measured facts.

## Final test

The locked data (SWE-bench and telecom) can test only part of this design, because its lists are probably about as short as the open ones.

| Can be tested | Cannot be tested |
|---|---|
| Accuracy and range of versions 1 and 2 with the same number of jobs | Whether the target of 20% is reached on long lists |
| Whether uneven applications are reported as "not reliable yet" | Jobs that are rarer than about 1% |

The criteria will be written and approved before grading. They should mainly concern the range, and must prevent a pass by always answering "not reliable yet". The token counts must be checked first, without calculating costs. Testing the target itself needs data with at least 500 jobs per application, which has not been found yet.

## Decisions for the owner

1. **Whether to build version 2** as described.
2. **Target accuracy:** 20% is recommended.
3. **Default limit** on jobs and money for one prediction.
