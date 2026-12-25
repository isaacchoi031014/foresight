# Experiment 1, internal applications: results

Foresight predicted all six changes within 10%, on applications that were built for this test. See the [protocol](protocol.md) for the method and criteria.

| | |
|---|---|
| **Outcome** | **Passed**, under an improvement criterion that was [relaxed before grading](protocol.md#pass-criteria) |
| **Error** | 1.44%, against 11.13% for the simple estimate |
| **Date and cost** | 2026-12-23, $33.4139 including live checks and pilot |

## Results

All 100 jobs were completed on all seven versions, and none were flagged as failed or incomplete.

| Version | Cost compared with the original | Within 10% | Foresight's error | Simple estimate's error |
|---|---|---|---|---|
| `sonnet-5-6` | 1.06× | 100% | 1.35% | 6.14% |
| `opus-5-6` | 2.02× | 100% | 1.19% | 1.19% |
| `long-instructions` | 1.22× | 100% | 1.33% | 6.29% |
| `detailed-answers` | 1.54× | 100% | 2.28% | 34.73% |
| `answer-check` | 1.68× | 100% | 0.78% | 4.70% |
| `combined-change` | 2.11× | 100% | 1.70% | 13.74% |
| **Average** | | | **1.44%** | **11.13%** |

- **The advantage depends on the change.** Foresight was clearly more useful when answers became longer, which the simple estimate cannot foresee. In four of six versions, the simple estimate was always within 10%.
- **Under the original, stricter rule, the experiment would have failed,** because Foresight was very slightly worse for `opus-5-6`.
- **Single applications are harder to predict.** For one application type, the error was 0.5% to 5.4%, because errors no longer cancel out between types.
- **The range** contained the actual cost in 91% to 99% of samples.
- **Checks.** A version without changes was predicted at exactly $0. Seeds 1 and 2, and removing any single job, gave the same result.

**Variation between identical runs.** In the pilot, ten jobs were run three times. Their cost varied by 2.0% on average and 5.2% at most, so each job was run once.

**Simulation of uneven changes.** With 1,000 artificial jobs, 50 sampled jobs were enough when a change affected all jobs evenly. When 1% of jobs cost 10 times as much, the range contained the actual cost in only 36% of cases. This is the main known weakness of the method.

## Limits

- The applications, jobs and changes were designed for this experiment.
- 40% of the jobs were sampled, more than most customers would want to run.
- **Possible drift in the chatbot.** Recorded customer messages may not fit a new reply. The program warned of this in 1 to 14 of the 25 chatbot jobs of each changed version, most often for `detailed-answers`. These jobs were kept.
- `answer-check` is easier than the others, because its unchanged answers were reused.
- The 1,000 samples reuse the same jobs. They show the effect of the choice of sample, not the accuracy for other applications.
