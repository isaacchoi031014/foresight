# Experiment 7, code impact analysis: protocol

Can Foresight tell which jobs a pull request affects, and does this make its predictions more accurate or cheaper? This experiment tests [version 6](../../predictor/v6/method.md) on real pull requests of PR-Agent.

| | |
|---|---|
| **Status** | Fixed on 2026-12-26, before any AI answer and any paid run of this experiment, and corrected after a statistical review. Completed on the same day: [results](results.md) |
| **Budget** | At most $1.20 for the AI analysis and $5.60 for the application, and in no case more than the remaining project budget ($7.31) |
| **Application** | PR-Agent with Claude Sonnet 5.5 and three commands: `review`, `describe` and `improve` |

## Part 1: classification

**Question.** For each pull request and each command: can the pull request change what the command costs?

**Truth, at no cost.** Each command is rehearsed before and after the pull request on three diffs: small (react-37262), medium (nextjs-103620) and large (django-22485). The command is *affected* if the requests of any diff differ, in number, model, settings or text. Their order does not count, because some are sent in parallel. Dates are normalized first.

**Pull requests**
- Candidates: the 132 pull requests merged between #4730 and #5025, and the 150 before them, that change a file that the jobs execute, or a settings or prompt file. #5025 removed the old code of `improve`. Before #4730, `describe` and `improve` could not write a JSON file, so the older versions are run without that option.
- The older pull requests were added after the truth of the first 130 was known: only #4868 and #4866 change a request there. No AI answer existed.
- A candidate is left out if a rehearsal of either version sends no request. The number is reported.
- Of the pull requests that change requests, the 14 most recent are used. Of those that change none, 12 are drawn at random with seed 0. If there are fewer than 14, all are used.
- **Amendment, before any AI answer.** Only 5 of the 282 candidates change a request, and 3 of them count for part 1. That is too few for criterion 1. The 25 most recent older pull requests that change a prompt of the three commands are therefore rehearsed too. Those that change a request are added, the most recent first, until there are 14. They are easier to recognize than an average pull request, because a prompt is changed. The result is also reported without them. 13 of the 25 could be run, and 4 of these change a request, so part 1 has 19 pull requests: 7 that change a request (13 commands) and 12 that do not. Criterion 1 therefore allows no miss.
- #4868 and #4866 are used in part 2 and therefore not counted in part 1.
- The truth for all candidates was collected before this selection. No AI answer existed.

**Methods**

| Method | A command is affected if |
|---|---|
| **AI analysis** | The answer is *possible* or *certain* for a group that contains one of its jobs. The AI does not see the rehearsal of the new version |
| Static analysis only | One of its jobs executes a changed function, a file with a module-level change, or a function that mentions a changed section or key of a settings or prompt file |
| Every command | Always. This is version 2's assumption |

**Criteria**

1. **Safe.** The AI analysis finds at least 95% of the affected commands.
2. **Useful.** It releases at least 60% of the unaffected commands, and at least 20 points more than static analysis only.

Each pair of pull request and command counts once. The 95% range of each share is reported (Wilson). It is too narrow, because the commands of one pull request are related. For all candidates, the number of commands with changed requests is reported too, because it shows how often the method could save anything.

## Part 2: prediction with real costs

| Comparison | Pull request | Truth in the rehearsal |
|---|---|---|
| **I** | #4868: `/improve` runs `/review` instead of its own two requests | Only `improve` changes |
| **R** | #4866: `/review` offers a fix with each finding, and lists up to six | Only `review` changes |
| N | None. The original is compared with its own second run | Nothing changes |

- Both pull requests were chosen because they affect one command. **They show what the method achieves when it applies, not on average.** Part 1 shows how often it applies.
- Each comparison has the same diffs for each command, in the order of experiment 5's list. After the first 5 diffs, the largest of 30, 25 and 20 diffs is chosen whose projected cost, with a margin of 15%, stays within the budget. Only costs summed over all versions are used for this decision.
- **Runs.** `describe` and `improve` are run twice on the original, `improve` once after #4868, and `review` once more after #4866. The runs of `review` before and after #4866 exist from experiment 5. The rehearsal shows that all other combinations send identical requests, so these runs stand for them.
- **R is not new evidence.** Its reviews were graded in experiment 5: the pull request changed the cost by -0.4%, and the simple estimate was better than version 2. A method that corrects less is therefore favored there. For this reason, criterion 3 must also be met in I alone.
- For version 6, the affected commands come from the AI's answer for that pull request, combined with the rehearsal comparison. They are not corrected if they are wrong.

**Repetitions.** 10,000 with seed 0. Seeds 1 and 2 are reported. In each repetition, a new sample is drawn. For each job whose requests are identical before and after, the two runs are exchanged at random, because either could have come first. The result then depends less on one accidental pair of totals. Where an affected job has two runs of one version, one is chosen at random. The exchange removes any drift between the two runs, for example between experiment 5 and now, and it agrees with version 6's own assumption. Good coverage for unaffected jobs is therefore partly built in. The result without the exchange, and the totals of both runs, are reported too.

**Methods**

| Method | Description |
|---|---|
| **Version 6** | As designed, 30 places |
| **Version 2** | 30 jobs, with the same simple estimates |
| Rehearsal only | Version 6, but a job is affected only if its requests change |
| AI only | Version 6 without the rehearsal comparison |
| Wrong labels | Version 6 with the affected command declared unaffected, and one unaffected command declared affected |
| Simple estimate | The jobs that version 2 measures, and the simple estimate for all others |

**Criteria.** The error is the average absolute error of the whole list's cost.

3. **More accurate.** The error of version 6 is at most 0.80 times that of version 2, in I and averaged over I and R.
4. **Not harmful.** In I and in R, its error is at most 0.5 points above version 2, and its 90% range contains the actual cost of the jobs not run in at least 85% of the repetitions. A missing range counts as not containing it, for every method.

**Reported, not decisive:** both methods with 12, 15, 18, 21, 24, 30, 36 and 45 places, the smallest number with which version 6 is at least as accurate as version 2 with 30, the money spent on sampled jobs, comparison N, and each other method.

## Decision

| Result | Meaning |
|---|---|
| 1 to 4 met | Version 6 becomes the recommended extension. Version 2 still predicts the affected jobs |
| 3 and 4 met, 1 or 2 not | The affected jobs are taken from the rehearsal comparison. The AI is used for explanations only |
| 1 and 2 met, 3 or 4 not | The AI's answer is shown to the user, but does not change the prediction |
| Otherwise | Not adopted |

**The AI has shown additional value for accuracy only if *version 6* is better than *rehearsal only*.** For PR-Agent this is not expected, because a rehearsal shows all its requests. If both are equal, this is stated in the result.

## Limits

- With 30 places, 20 of at most 30 affected jobs are run. Part 2 therefore mainly tests the treatment of the unaffected jobs. The results with 18 and 21 places show more about the combination with version 2. With 12 and 15 places, version 6 is the same as version 2 by design.
- The range is tested with labels that are probably right. This does not test what happens after a small unnoticed error.
- The repetitions reuse the same 20 to 30 diffs. They remove the chance of the sample, not the doubt about other diffs and other changes.
- One application, one language, one main developer community. The pull requests are public, and the AI may have seen them.
- The AI's instructions were written after #4868 and #4866 had been read, but before the pull requests of part 1 were looked at in detail.
- PR-Agent sends its requests without waiting for answers of earlier ones, except in the old `improve`. In agents, the rehearsal shows less and the AI's task is harder.
- The truth of part 1 covers requests, not answers, and three diffs. No diff is so long that PR-Agent must shorten it. A pull request that adds a repetition after a failed answer counts as unaffected here. If the AI warns about it, this counts as a false alarm.
- `describe` ends with an error after its request in the rehearsal, because the simulated answer does not suit it. Its request is complete, but code that runs after the answer is missing from its execution path.
- Failed, refused and incomplete jobs are reported. A diff is used only if all its runs are complete, and the number left out is stated.
