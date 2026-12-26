# Experiment 8, code impact analysis on agents: results

**Both criteria were met, but a better free rehearsal comes close.** In PaperQA, the AI found all five request changes that the basic rehearsal missed, without a false alarm. A review then showed that this rehearsal stopped at the agent's first step. After this was corrected, the free rehearsal found three to five of them, depending on the order in which it used the tools.

| | |
|---|---|
| **Date** | 2026-12-26 |
| **Cost** | $0.2452 for 18 AI requests, about $0.014 for each pull request. Everything else was free |
| **Failures** | None among the AI requests. 7 of 80 pull requests could not be decided |
| **Command** | `uv run python -m validation.agent_impact --grade` |

## Criteria

| Criterion | Result | |
|---|---|---|
| **1. Finds what the basic rehearsal misses:** at least 80% of the hidden effects | 5 of 5 (95% range 57% to 100%) | **Met** |
| **2. Selective:** at least 60% of the pull requests without an effect released | 12 of 12 (76% to 100%) | **Met** |
| **Better than static analysis** | Equally many hidden effects, and 12 instead of 2 released | Yes |

The conclusion fixed in the [protocol](protocol.md#criteria): *in this sample, the AI, given execution paths from recorded answers, found most request changes that the basic rehearsal missed, and released most pull requests without an effect.* It applies to PaperQA only, because gptme had no hidden effect.

## All methods

19 pull requests: 12 of PaperQA and 7 of gptme.

| Method | Hidden effects found | Visible effects found | Without an effect, released | Cost |
|---|---|---|---|---|
| Basic rehearsal | 0 of 5, by definition | 2 of 2 | 12 of 12 | $0 |
| Static analysis only | 5 of 5 | 2 of 2 | 2 of 12 | $0 |
| **AI analysis** | **5 of 5** | 2 of 2 | **12 of 12** | About $0.014 |

- **The reasons were plausible.** They were read after grading, without a formal check. For example, the AI wrote that the default summary prompt loses its `used_images` field, which shortens these requests.
- **One release needed no AI.** No job reaches the code changed by #1122. The AI judged the other 11.
- **No missed effect was found with more jobs.** Each of the 12 was replayed with 20 further jobs. None of the 238 comparisons showed a difference. Two more were undecidable.
- **Expected false alarms** among the 66 pull requests without an effect: about 55 for static analysis and none for the AI, although up to 24% (16) are possible.

## A better free rehearsal

*Added after the result was known, following the code review. It does not affect the criteria.*

In the basic rehearsal, the simulated AI answers with filler text and never uses a tool. PaperQA repeats its request and then gives up, so **all 318 rehearsed jobs ended with an error** before any evidence was collected. All five hidden effects are in later steps.

A second simulated AI calls each offered tool once, in random order, and answers with one sentence that looks like a citation. It was adjusted with the original version only, until all kinds of requests appeared.

| PaperQA, 40 pull requests | Basic rehearsal | Rehearsal that uses tools |
|---|---|---|
| Hidden effects found | 0 of 5 | **5 of 5** |
| Visible effect found | 1 of 1 | 1 of 1 |
| False alarms | 0 of 34 | 0 of 34 |
| Jobs that ended with an error | 318 of 318 | 0 of 318 |

**The result depends on the order of the tools.** The rehearsal was repeated with five other random orders for the 12 asked pull requests:

| Order | First | 2nd | 3rd | 4th | 5th | 6th |
|---|---|---|---|---|---|---|
| Hidden effects found, of 5 | 5 | 5 | 5 | 5 | 3 | 3 |
| False alarms, of 6 | 0 (of 34) | 0 | 0 | 0 | 0 | 0 |

- **One rehearsal can miss a change that the AI finds.** Several orders together found all five, at no cost.
- **It shows less for each job.** All six jobs were affected by each of the five changes. With the first order, the rehearsal showed this in 11 of 30 cases.

It also needs a suitable simulated answer for each application, and tools that are safe to call. gptme's tools run commands and were not tested in this way.

## Replay of recorded answers

The replay served as the truth, so its own accuracy was not measured. For the original versions of both applications, all 12 jobs sent the same number of requests as in experiment 5. Where recorded answers exist, it is the preferred method, because it is free and shows the changed requests directly.

| | PaperQA | gptme |
|---|---|---|
| Pull requests | 40 | 40 |
| Hidden effect | 5 | 0 |
| Visible effect | 1 | 1 |
| No effect | 34 | 32 |
| Undecidable | 0 | 7 |

All seven undecidable pull requests fail because of one gptme job that sends three requests in some runs and four in most. Two of them also change the other five jobs and probably have a visible effect.

## Conclusion

1. **First, use a free method that reaches every step:** the replay of recorded answers, or rehearsals that use the tools in several orders.
2. **Use the AI as a second opinion and to explain a change.** It is cheap, was right in all 18 cases about whether requests change, and can notice what a single rehearsal misses.

## Limits

- The rehearsal that uses tools was designed after the five effects were known, and adjusted with the original version of the same application. It needs a test with another application.
- Five hidden effects are the minimum for a conclusion. All are in PaperQA, three were merged on one day, and all change prompts or the text of tool answers.
- The result is about *whether* requests change, not by how much the cost changes.
- The AI received execution paths from recorded answers. Its accuracy without them was not tested.
- With 12 of 12 released, the true share of false alarms could still be up to 24%.
- PaperQA's later versions do not start with the original's packages. All its versions therefore use the packages of the last candidate.
- Two PaperQA jobs share a paper, so one of them can receive the other's recorded citation. Both versions are treated alike.
