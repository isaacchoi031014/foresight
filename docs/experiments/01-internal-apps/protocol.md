# Experiment 1, internal applications: protocol

The first test of the method, on four small applications built for this project.

| | |
|---|---|
| **Question** | Can a small sample predict the cost of model, prompt and code changes? |
| **Predictor** | [Version 1](../../predictor/v1/method.md), Git tag `predictor-v1` |
| **Criteria** | Fixed on 2026-12-23, before any prediction was graded |
| **Outcome** | Passed. See the [results](results.md) |

## Setup

**Applications.** Four small applications were built to cover the main ways in which LLM costs arise. Each has 25 jobs, with many small and a few very large ones.

| Type | Task | Input |
|---|---|---|
| **Single-turn** | Answer a question about a document | US Federal Register documents ([sources](../../../src/test_app/documents/sources.json)) |
| **Pipeline** | Take notes, extract facts and write a report, in three requests | The same documents |
| **Chatbot** | Handle a support conversation | Messages of customers played by AI, recorded once and reused |
| **Agent** | Manage orders with tools | Tasks in a simulated shop that is reset before every run |

**Changes.** The original uses Claude Sonnet 5.5.

| Version | Change |
|---|---|
| `sonnet-5-6` | Claude Sonnet 5.6, at the same price |
| `opus-5-6` | Claude Opus 5.6, at twice the price |
| `long-instructions` | A long set of instructions is added |
| `detailed-answers` | The prompt asks for more detail |
| `answer-check` | The code adds a step in which the model checks its answer |
| `combined-change` | Sonnet 5.6, long instructions and answer check together |

**Settings.** All versions use low effort and at most 4,000 output tokens for each answer. Prompt caching is off. Prices per million tokens were $2 and $10 for Sonnet, and $4 and $20 for Opus.

**Simple estimate.** The input of the changed version is counted with Anthropic's free counting service, and each answer is assumed to keep its recorded length. This is a stronger baseline than in the later experiments, because it includes known changes of the input.

**Grading.** Ten jobs of each type are sampled at random, balanced across small, medium and large jobs. The prediction for the other 60 jobs is compared with their actual cost, for 1,000 samples.

## Pass criteria

Fixed on 2026-12-23, before any prediction was graded. Both had to be met.

1. **Accuracy:** for each changed version, the predicted total cost is within 10% of the actual total in at least 80% of random samples.
2. **Improvement:** averaged over the six versions, Foresight's error is smaller than the simple estimate's, and in no version is it more than 2 percentage points larger.

The second criterion first had to be met by each version separately. It was relaxed after the live checks, before any prediction was graded ([decision 11](../../decisions/decisions.md#11-judge-improvement-on-average)).
