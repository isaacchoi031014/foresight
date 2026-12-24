"""Reads one results file of the tau2-bench benchmark into traces.

In these files an AI agent serves a customer, who is played by another AI. Only
the agent's requests are kept: they are the cost of the application.
"""

import json
from collections import Counter
from pathlib import Path

from foresight.locked import check_unlocked
from foresight.trace import Call, Trace, check_unique

# The benchmark writes this first message itself, without asking a model.
GREETING = "Hi! How can I help you today?"

# The ways a run can end that mean the conversation was finished.
FINISHED = ("user_stop", "agent_stop")


def read_tau2(path: Path | str, *, version: str, allow_locked: bool = False) -> list[Trace]:
    """Return one trace for each run in the file. The caller names the version.

    Raises ValueError if the file is not as expected, so nothing is left out
    without anyone noticing. Locked applications are refused (foresight.locked).
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    app = data["info"]["environment_info"]["domain_name"]
    check_unlocked(app, allow_locked)
    model = data["info"]["agent_info"]["llm"]
    zero = sum(
        (message.get("usage") or {}).get("prompt_tokens") == 0
        for run in data["simulations"]
        for message in run["messages"]
        if message["role"] == "assistant"
    )
    if zero:
        # A request must read something, so zero means that no count was recorded.
        raise ValueError(
            f"{zero} request(s) of the agent report zero input tokens, which counts as "
            "having no token count."
        )

    traces = [
        Trace(
            app=app,
            version=version,
            job_id=run["task_id"],
            run=run["trial"],
            calls=_calls(run, model),
            ended_early=(
                None if run["termination_reason"] in FINISHED else run["termination_reason"]
            ),
        )
        for run in data["simulations"]
    ]
    check_unique(traces)
    _check_runs_per_job([task["id"] for task in data["tasks"]], traces)
    return traces


def _calls(run: dict, model: str) -> tuple[Call, ...]:
    """Return the agent's requests of one run, numbered from 1."""
    calls = []
    for position, message in enumerate(run["messages"]):
        if message["role"] != "assistant":
            continue
        usage = message.get("usage")
        if not usage:
            is_greeting = (
                position == 0
                and message.get("content") == GREETING
                and not message.get("tool_calls")
            )
            if is_greeting:
                continue
            raise ValueError(
                f"Job {run['task_id']!r}, trial {run['trial']}: message {position} of the agent "
                "has no token counts and is not the fixed first greeting."
            )
        if "prompt_tokens" not in usage or "completion_tokens" not in usage:
            raise ValueError(
                f"Job {run['task_id']!r}, trial {run['trial']}: message {position} of the agent "
                "has incomplete token counts."
            )
        calls.append(
            Call(
                model=model,
                input_tokens=usage["prompt_tokens"],
                output_tokens=usage["completion_tokens"],
                order=len(calls) + 1,
            )
        )
    return tuple(calls)


def _check_runs_per_job(job_ids: list[str], traces: list[Trace]) -> None:
    """Raise an error unless every job of the file has the same number of runs."""
    if not traces:
        raise ValueError("The file has no runs.")
    runs = Counter(trace.job_id for trace in traces)
    unknown = set(runs) - set(job_ids)
    if unknown:
        raise ValueError(f"Runs of jobs that are not in the task list: {sorted(unknown)}")
    counts = {runs[job_id] for job_id in job_ids}
    if len(counts) > 1:
        raise ValueError(
            f"Jobs have different numbers of runs: from {min(counts)} to {max(counts)}."
        )
