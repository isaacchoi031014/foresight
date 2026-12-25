# Experiment 7, code impact analysis: results

**Not passed.** The AI recognized correctly which commands a pull request affects, and predictions became clearly more accurate. However, the 90% range was too narrow in one of two comparisons, so [version 6](../../predictor/v6/method.md) does not replace version 2.

| | |
|---|---|
| **Date** | 2026-12-26 |
| **Cost** | $5.15: $0.45 for the AI analysis of 20 pull requests and $4.69 for 180 application runs |
| **Failures** | None. All 180 runs and all AI answers were complete and usable |
| **Commands** | `uv run python -m validation.impact_benchmark --grade` and `uv run python -m validation.impact_costs --grade` |

## Criteria

| Criterion | Result | |
|---|---|---|
| **1. Safe:** at least 95% of the affected commands found | 13 of 13 | **Met** |
| **2. Useful:** at least 60% of the unaffected commands released, and 20 points more than static analysis | 98%, against 45% | **Met** |
| **3. More accurate:** error at most 0.80 times that of version 2 | 0.42 in I, 0.58 over I and R | **Met** |
| **4. Not harmful:** error at most 0.5 points higher, range right in at least 85% | Errors lower. Range right in 90.6% in I, but only **68.9% in R** | **Not met** |

The [decision table](protocol.md#decision) then says: *the AI's answer is shown to the user, but does not change the prediction.*

## Part 1: which commands does a pull request affect?

19 pull requests with three commands each:

| Method | Affected commands found | Unaffected commands released |
|---|---|---|
| **AI analysis** | 13 of 13 (95% range 77% to 100%) | 43 of 44 (88% to 100%) |
| Static analysis only | 13 of 13 | 20 of 44 (32% to 60%) |
| Every command, as in version 2 | 13 of 13 | 0 of 44 |

- **Without the four older pull requests added later,** the AI found 5 of 5 affected commands and released 39 of 40 unaffected ones. Static analysis released 16 of 40.
- **Less code to read.** Static analysis reduced 49,000 to 74,000 lines to between 1 and 799, with a median of 42. The AI analysis cost about $0.02 for each pull request.
- **The only false alarm is debatable.** For #4607, the AI wrote that a second request becomes longer if the model gives a certain kind of suggestion. That is plausible, but the simulated answers of the rehearsal contain no such suggestion.
- **Few pull requests affect the cost.** Of 282 that change executed code or settings, 277 change no request in the rehearsal. PR-Agent usually adds features that are switched off at first.

## Part 2: predicting real costs

30 diffs with three commands, 90 jobs, 30 places, 10,000 repetitions with seed 0. Seeds 1 and 2 agree.

| Comparison | Method | Average error | Range right | Jobs run | Cost of the sample |
|---|---|---|---|---|---|
| **I:** `/improve` runs `/review` | Version 2 | 4.7% | 91.8% | 30 | $0.69 |
| | **Version 6** | **2.0%** | 90.6% | 30 | $0.72 |
| | Simple estimate | 8.9% | | | |
| **R:** `/review` offers a fix | Version 2 | 6.1% | 90.2% | 30 | $0.78 |
| | **Version 6** | **4.2%** | **68.9%** | 30 | $0.77 |
| | Simple estimate | 4.0% | | | |
| N: no change | Version 2 | 5.9% | 89.1% | 30 | $0.78 |
| | Version 6 | 4.3% | 57.7% | 11 | $0.28 |
| | Simple estimate | 3.6% | | | |

- **Fewer jobs are enough.** With 18 places, version 6 was more accurate than version 2 with 30, in I and in R. The range remains unreliable.
- **The AI did not make predictions more accurate than the free rehearsal.** *Rehearsal only* gave identical results, because both named the same commands. For PR-Agent this was expected. The AI's benefit is a second opinion and an explanation.
- **Only I shows an advantage over the simple estimate.** In R and N, where costs hardly changed, the simple estimate was slightly better than both versions.
- **Wrong labels are dangerous.** With the affected command declared unaffected, the error in I was 11.1% and the range was right in 25%. The check jobs noticed this in only 4% of the repetitions.
- **Without the random exchange of runs,** the error of version 6 was 1.8% in I and 5.4% in R, and its range was right in 92% and 60%.

## Why the range was too narrow

*This was examined after grading and does not affect the outcome.*

Version 6 predicts an unaffected job at its recorded cost. Its uncertainty is therefore the variation between two runs with identical requests, which it estimates from 10 check jobs.

| Command | Typical difference between two runs | Average cost of a job |
|---|---|---|
| `describe` | 2% | $0.019 |
| `review` | 2% | $0.026 |
| `improve` | 9%, but a few jobs doubled or tripled | $0.031 |

- **Three of the 90 jobs caused about 85% of the variation.** Each is an `improve` job on a large diff. For example, one cost $0.04 in the first run and $0.12 in the second. In two of the three, a second request was sent in only one of the runs.
- **10 check jobs usually contain none of them.** The range then looks precise and is wrong.
- In I, `improve` is the affected command, so its jobs are measured and the problem does not appear. In R and N, it is unaffected.

This is the known weakness for [rare, expensive jobs](../README.md#conclusions), in another place. A possible remedy is to estimate the variation from earlier repeated runs of each command instead of a few checks. It needs new data, because this data has now been seen.

## Limits

- Criterion 1 rests on 13 commands. The true share could be as low as 77%.
- I and R were chosen because they affect one command. They show what is possible when the method applies, not the average benefit.
- R is not new evidence. Its reviews had been graded in experiment 5.
- One application. In agents, a rehearsal shows less, and the AI's task is harder.
- 12 of the 25 older prompt changes could not be tested. Their versions of PR-Agent send a setting (`temperature`) that Sonnet 5.5 does not accept. This was found after grading.
- Some of these old versions then turned to their fallback model at OpenAI, with PR-Agent's own placeholder key. The provider rejected these requests, so they cost nothing. They could contain only the public diffs. Rehearsals should block other providers in future.
- If a function mentions two changed names, the code shown to the AI contains only the place of the first. No affected command was missed because of this.
