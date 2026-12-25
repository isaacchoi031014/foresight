"""The 14 comparisons of docs/experiments/02-exgentic-tau2/protocol.md, written as data. Do not add or remove any."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Listed:
    """One comparison: where its records are and what was changed."""

    name: str
    app: str
    kind: str  # "model" or "agent"
    source: str  # "exgentic" or "tau2"
    original: str  # Exgentic: "agent / model". tau2: the file name.
    changed: str
    model_changes: tuple[tuple[str, str], ...]  # (old model, new model) pairs.
    runs_per_job: int
    min_jobs: int  # "Shares at least 80 jobs with it (all 50 for airline)."


OPUS = "claude-opus-4-5"
DEEPSEEK = "DeepSeek-V3.2"
KIMI = "Kimi-K2.5"
GEMINI = "gemini-3-pro-preview"

GPT_4_1 = "gpt-4.1-2025-04-14"
SONNET_3_7 = "claude-3-7-sonnet-20250219"
GPT_4_1_MINI = "gpt-4.1-mini-2025-04-14"
O4_MINI = "o4-mini-2025-04-16"

# The word the file name uses for the agent's setup.
TAU2_SETUP = {GPT_4_1: "default", SONNET_3_7: "default", GPT_4_1_MINI: "base", O4_MINI: "default"}


def _exgentic_model(app: str, short: str, model: str, original: str = OPUS) -> Listed:
    return Listed(
        f"{app}: model {short}", app, "model", "exgentic",
        f"tool_calling / {original}", f"tool_calling / {model}", ((original, model),), 1, 80,
    )  # fmt: skip


def _exgentic_agent(app: str, agent: str, model: str = OPUS) -> Listed:
    return Listed(
        f"{app}: agent {agent}", app, "agent", "exgentic",
        f"tool_calling / {model}", f"{agent} / {model}", (), 1, 80,
    )  # fmt: skip


def _tau2_file(model: str, app: str) -> str:
    return f"{model}_{app}_{TAU2_SETUP[model]}_{GPT_4_1}_4trials.json"


def _tau2(app: str, short: str, model: str, min_jobs: int) -> Listed:
    return Listed(
        f"{app}: model {short}", app, "model", "tau2",
        _tau2_file(GPT_4_1, app), _tau2_file(model, app), ((GPT_4_1, model),), 4, min_jobs,
    )  # fmt: skip


COMPARISONS = (
    _exgentic_model("appworld", "DeepSeek V3.2", DEEPSEEK),
    _exgentic_model("appworld", "Kimi K2.5", KIMI),
    _exgentic_model("appworld", "Gemini 3 Pro", GEMINI),
    _exgentic_agent("appworld", "openai_solo"),
    # Its versions with Claude, Gemini and GPT-5.2 have estimated token counts, so
    # DeepSeek V3.2 is the original here. See the correction in docs/experiments/02-exgentic-tau2/protocol.md.
    _exgentic_model("browsecompplus", "Kimi K2.5", KIMI, DEEPSEEK),
    _exgentic_agent("browsecompplus", "openai_solo", DEEPSEEK),
    _exgentic_agent("browsecompplus", "smolagents_code", DEEPSEEK),
    _exgentic_agent("browsecompplus", "claude_code", DEEPSEEK),
    _tau2("airline", "Claude 3.7 Sonnet", SONNET_3_7, 50),
    _tau2("airline", "GPT-4.1 mini", GPT_4_1_MINI, 50),
    _tau2("airline", "o4-mini", O4_MINI, 50),
    _tau2("retail", "Claude 3.7 Sonnet", SONNET_3_7, 80),
    _tau2("retail", "GPT-4.1 mini", GPT_4_1_MINI, 80),
    _tau2("retail", "o4-mini", O4_MINI, 80),
)
