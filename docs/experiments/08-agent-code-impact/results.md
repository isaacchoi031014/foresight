# Experiment 8, code impact analysis on agents: results

**Both criteria were met, but a better free rehearsal does the same.** In PaperQA, the AI found all five request changes that the basic rehearsal missed, without a false alarm. A review then showed that this rehearsal stopped at the agent's first step. After this was corrected, the free rehearsal also found all five.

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

- **The reasons were correct.** For example, the AI wrote that the default summary prompt loses its `used_images` field, which shortens these requests.
- **One release needed no AI.** No job reaches the code changed by #1122. The AI judged the other 11.
- **No missed effect was found with more jobs.** Each of the 12 was replayed with 20 further jobs. None of the 238 comparisons showed a difference.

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

**The AI therefore has no measured advantage over a good rehearsal.** Two effects appeared in only one of the six jobs, so such a rehearsal needs several jobs. It also needs a suitable simulated answer for each application, and tools that are safe to call. gptme's tools run commands and were not tested in this way.

## Replay of recorded answers

The replay served as the truth, so its own accuracy was not measured. It was faithful: for the original versions of both applications, all 12 jobs sent as many requests as in experiment 5. Where recorded answers exist, it is the preferred method, because it is free and shows the changed requests directly.

| | PaperQA | gptme |
|---|---|---|
| Pull requests | 40 | 40 |
| Hidden effect | 5 | 0 |
| Visible effect | 1 | 1 |
| No effect | 34 | 32 |
| Undecidable | 0 | 7 |

All seven undecidable pull requests fail because of one gptme job that sometimes sends one additional request. Two of them also change the other five jobs and probably have a visible effect.

## Conclusion

1. **First, use a free method that reaches every step:** the replay of recorded answers, or a rehearsal that uses the tools.
2. **Use the AI as a second opinion and to explain a change.** It is cheap, was right in all cases, and helps if a rehearsal stops early.

## Limits

- Five hidden effects are the minimum for a conclusion. All are in PaperQA, three were merged on one day, and all change prompts or the text of tool answers.
- The result is about *whether* requests change, not by how much the cost changes.
- The AI received execution paths from recorded answers. Its accuracy without them was not tested.
- With 12 of 12 released, the true share of false alarms could still be up to 24%.
- PaperQA's later versions do not start with the original's packages. All its versions therefore use the packages of the last candidate.
- Two PaperQA jobs share a paper, so one of them can receive the other's recorded citation. Both versions are treated alike.
