# Experiment 6, AI-guided sampling: protocol

Does an AI that reads a code change make predictions more accurate? This experiment tests [AI-guided sampling](../../predictor/v5/method.md) on two changes whose results have never been graded.

| | |
|---|---|
| **Status** | Fixed on 2026-12-26, before any label or result existed, and corrected after a statistical review |
| **Budget** | At most $1.50 for the application and $0.10 for the AI analysis |
| **Repetitions** | 10,000, with seed 0. Seeds 1 and 2 are reported |

## Comparisons

| | Application | Change | Jobs | Run | Data |
|---|---|---|---|---|---|
| **A** | Telecom customer service, o4-mini | The agent's manual is replaced by a step-by-step workflow | 114 | 30 | Public records of tau2-bench. This pair was never graded |
| **B** | PR-Agent, Sonnet 5.5 | Failure scenarios are requested in each review | 40 | 20 | **Paid runs of this experiment** |
| C | As A, but with GPT-4.1 | As A | 114 | 30 | Graded in experiment 3, so reported only |

**About A**
- The AI receives the difference between the two policy texts, and the first customer message of each job.
- The original is always the first recorded run with o4-mini. The labels, the simple estimates and the size groups all come from it, for every method. The changed version has four recorded runs, and each repetition draws one for each job.
- The original was used in experiment 3 as a changed version, and the workflow with GPT-4.1 was graded there. The effect of the workflow on o4-mini is new.

**About B**
- The change is the review feature "failure modes" (pull request #4012 of PR-Agent). It is contained in the original but switched off. The changed version is the original with `PR_REVIEWER__REQUIRE_FAILURE_MODES = "true"`. A rehearsal confirmed that this adds the same 1,372 characters to every request.
- It is a real feature, but switched on by a setting and not a new pull request. A search of PR-Agent's history found no single pull request that strongly changes only some of the jobs.
- The AI receives the added prompt text and an excerpt of each diff.
- The jobs are the first 40 of experiment 5's list. Their original runs exist ($1.04). With 60 jobs, the limit could be exceeded.
- The simple estimates come from a rehearsal, as in experiment 5.

**About C.** It uses the labels of A and the first recorded run of GPT-4.1 as the original. It shares its jobs and labels with A and is therefore not a second confirmation.

## Procedure

1. Choose the candidate by simulation, and save the code in Git.
2. Confirm the current prices and save a copy of the ledger.
3. Request and save the labels for A.
4. Grade A and C.
5. **Decide whether B is run.** B is not run, and the experiment is not passed, if
   - A has no guidance, or no size group is divided although the candidate balances the sample (the same applies to B in step 6),
   - A fails criterion 2, or
   - criterion 1 is out of reach: B would need a lower ratio to version 2 than *right* labels reach in the simulation with B's layout and an increase of 30%, averaged over the two forms of increase. The error of version 2 in B is taken from the same simulation, and the most favorable share of affected jobs is used.
6. Otherwise, request the labels for B. If they give guidance, run its 40 jobs, then grade A and B together.

Stopping early can only lead to "not passed", so it cannot create a false success. If the limit is reached before all 40 jobs are complete, the result is reported as incomplete.

## Methods compared

| Method | Description |
|---|---|
| **AI-guided** | The chosen candidate of version 5 |
| **Version 2** | The same number of jobs and the same simple estimates |
| **Random labels** | The AI's labels exchanged at random within each size group |
| Largest jobs | The same number of labels per size group, given to the jobs with the highest simple estimates. If this does as well as the AI, reading the change did not help |
| Version 2 without rehearsal | For B only |

The last two are reported and do not decide.

## Pass criteria

The error is the average absolute error of the whole list's cost. **All three must be met.**

1. **More accurate.** The error of the AI-guided method, averaged over A and B, is at most 0.90 times that of version 2.
2. **Not harmful,** in A and in B: the error is at most 0.5 points above that of version 2, and the 90% range contains the actual cost of the jobs not run in at least 85% of the repetitions, or at most 2 points less often than version 2.
3. **Better than chance.** `p = (1 + number of random labelings that are at least as good) / 1001` is at most 0.05, with 1,000 random labelings.

**Calculation for criterion 3.** The expected error is calculated without sampling:

`E = sqrt(sum over cells of M * (M - n) / n * V) / actual total cost`

- `M` and `n` are the jobs and places of a cell. `V` is the variance (divisor `M - 1`) of the residuals in the complete list.
- The residuals come from one line fitted to the complete list with version 2's weights, without the labels. If the candidate has a term, the line contains it, and the cells are those of the candidate's sample.
- `E` is calculated for each changed run and averaged over the runs, and then over A and B.
- A random labeling exchanges the labels between jobs of the same size group, once for all runs of a job.

**Interpretation**

| Result | Meaning |
|---|---|
| All criteria met | AI-guided sampling is developed further and tested on more changes. Two comparisons do not prove that it works in general |
| Only 3 met | The judgments contain information, but too little to improve predictions |
| 3 not met | There is no evidence that the judgments contain information |

- **If B is not run,** the experiment is not passed. `p` is then calculated for A alone with the same limit of 0.05, and described as a result "in A only". C is not a confirmation.
- **A small `p` does not prove that reading the change helped.** The AI also sees the size of each job. If the labels *largest jobs* have an equal or lower expected error, the information may be job size only.

If the experiment is not passed, version 2 remains the predictor.

## Expectation

- **B alone is not expected to show a clear gain.** The change adds up to three short paragraphs to an answer. This is probably an increase of 10% to 30%, which is close to the noise.
- **A has more room.** With GPT-4.1, version 2's error for this change was about 7%. About half of the variation in the telecom data is chance between runs, which no judgment can predict. To pass, A must improve by about 15% if B does not improve.
- **A failure is therefore more likely than a pass.**

**After the simulation, and before any label was requested,** the best possible result was estimated. The data of C and of other graded comparisons was used, with labels derived from the actual costs of all runs, which no real judge could know (`uv run python -m validation.guided_simulation --best`). For the workflow change, the chosen candidate then reached about 0.89 to 0.96 times the error of version 2. In the layout of B, correct labels reached about 0.97 for an increase of 30%. **A pass is therefore very unlikely, whatever the AI answers.** The criteria are not changed. Because of this, the labels for B are only requested if the result of A still allows a pass. The main open question is criterion 3: whether the judgments contain any information.

## Limits

- tau2-bench is public, so the AI may know its tasks. This cannot be tested here.
- Many first messages in A are nearly identical, although the faults behind them differ. For such jobs, the AI can only use the numbers of requests and tokens. A weak result may therefore reflect the input and not the idea.
- With a limit of $0.10, a second request for the labels of A probably does not fit. An unusable first answer then means that there is no guidance.
- B has one run for each job and changes a setting.
- B's jobs and original runs are also part of the simulation data, with another change.
