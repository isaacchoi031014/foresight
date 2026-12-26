# Experiment 8, code impact analysis on agents: protocol

In [experiment 7](../07-code-impact/results.md), AI code analysis was no better than a free rehearsal. PR-Agent is a simple case, because a rehearsal shows nearly all its requests. In an agent, later requests depend on real answers, so a rehearsal with simulated answers shows only the beginning. **Is AI code analysis more useful than the rehearsal there?**

| | |
|---|---|
| **Status** | Fixed on 2026-12-26 and corrected after a statistical review, before any result. Completed on the same day: [results](results.md) |
| **Applications** | PaperQA and gptme, as in [experiment 5](../05-pr-agent-paperqa-gptme/agent-apps-protocol.md) |
| **Budget** | At most $1.00 for the AI analysis. Everything else is free |

## Unit

One pull request in one application: does it change any request to the model? Only requests are compared. No cost is predicted.

## Methods

| Method | A pull request changes a request if | Cost |
|---|---|---|
| **Basic rehearsal** | The requests differ when both versions receive simulated answers | $0 |
| **AI analysis** | The answer is *possible* or *certain* for at least one group of jobs, as in [version 6](../../predictor/v6/method.md), steps 1 to 3 | About $0.03 |
| Static analysis only | A job executes changed code, or code that refers to it | $0 |
| Basic rehearsal or AI | Either of the two says so | About $0.03 |

## Truth: replay of recorded answers

The real answers of all jobs of the original versions were saved in experiment 5. Both versions of a pull request are run again and receive these answers. A request gets the recorded answer of the most similar request of the same job at the same step of the conversation. The agent therefore takes its real path, with real tool calls, at no cost.

- A pull request is *affected* if the requests of any job differ before and after it, in number, model, settings or text. The order does not count.
- Dates, times, durations, temporary folders and random identifiers are normalized first. The rules for this are fixed with runs of the original version only.
- Every version is run twice. If the two runs of one version differ in any job, the pull request is *undecidable*: it is left out and reported. The basic rehearsal uses the same jobs, normalization and rule.
- A pull request is left out if a version sends no request. The number and reasons are reported.

The replay stands for the truth here, but it is also a free method. **If it works, it is the stronger alternative to the AI,** and the result will say so. It has two weaknesses: after the first changed request, the real answers could have been different, and conditions that do not occur in the six jobs are not seen.

## Selection

- **Jobs:** six for each application. The 60 jobs are sorted by their number of requests in experiment 5, then by name, and those at ranks 5, 15, 25, 35, 45 and 55 are used.
- **Candidates:** for each application, the first 40 pull requests after the original version that change a file executed by these jobs in a replay, or a prompt file. Starting near the original keeps the recorded answers suitable.
- **Asked:** for each application, up to 8 pull requests with a hidden effect (truth *affected*, basic rehearsal unchanged), up to 3 with a visible effect, and 6 without an effect. If there are more, they are drawn at random with seed 0. Visible effects are asked last. Any that no longer fit in the budget are reported. The AI sees neither the rehearsal nor the replay of the new version, but the execution paths of the old version's replay.

## Criteria

Both applications are counted together, and also reported separately.

1. **Finds what the basic rehearsal misses.** The AI finds at least 80% of the hidden effects. With fewer than 5 hidden effects, the result is *inconclusive*.
2. **Selective.** The AI releases at least 60% of the pull requests without an effect.

| Result | Meaning |
|---|---|
| Fewer than 5 hidden effects | Inconclusive. No candidates are added |
| Both met | In this sample, the AI, given execution paths from recorded answers, found most request changes that the basic rehearsal missed, and released most pull requests without an effect |
| Otherwise | This is not shown |

- **The basic rehearsal finds no hidden effect by definition.** Criterion 1 therefore tests the AI and is not a comparison. For all candidates, the numbers of visible, hidden and absent effects are reported, and the false alarms to be expected among them.
- **Static analysis is the baseline.** It uses the same execution paths. A benefit is credited to the AI only if it finds at least as many hidden effects as static analysis and releases more pull requests without an effect.
- **Where recorded answers exist, the replay is the method to beat.**
- An application with fewer than 3 hidden effects is not named in the conclusion.

## Is the AI ever better than the replay?

For every asked pull request without an effect, flagged or released, the replay is repeated with 20 further jobs, drawn with seed 0. The AI was right to flag one only if a difference appears and matches its stated reason. A difference in a released one is a miss. This is reported and does not change the criteria.

## Limits

- About 30 pull requests of two applications. The ranges will be wide.
- One pull request changes many jobs or none in these applications, so the experiment does not test which *jobs* are affected.
- The packages of the original version are used for all versions, unless this fails.
- The pull requests are public, and the AI may have seen them.
