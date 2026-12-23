"""The agent application: a shop employee gives a task, and Claude completes it with tools.

Claude asks for tool calls, the application runs them in the simulated shop and
sends back the results, and this repeats until Claude gives its final reply.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from anthropic.types import Message

from foresight.recorder import JobRun, Recorder, as_conversation_turn
from test_app.common import INCOMPLETE, build_request, text_of
from test_app.shop import TOOLS, Shop
from test_app.versions import Version

APP_TYPE = "agent"

JOBS_FILE = Path(__file__).parent / "jobs" / "agent.json"

# The version's answer style follows these sentences. The date and time match the shop's.
TASK = (
    "You are an assistant for the staff of Maple & Pine, an online shop. The user is a shop "
    "employee who gives you one task. Complete it with the tools. Take only the actions the "
    "task asks for. You cannot ask follow-up questions. Finish by reporting what you did and "
    "what you found. Today is Tuesday, 2026-12-15, and the time is 12:00 Eastern."
)

CHECK_PROMPT = (
    "Check your reply against the tool results and the task. Correct any mistakes, "
    "then give only the final reply."
)

# The most requests one job may send, including the check. This stops endless loops.
MAX_REQUESTS = 20


@dataclass(frozen=True)
class Job:
    job_id: str
    task: str


def load_jobs() -> list[Job]:
    """Return all agent jobs, in file order."""
    return [Job(**item) for item in json.loads(JOBS_FILE.read_text(encoding="utf-8"))]


def describe(job: Job, transcript: str) -> str:
    """Show the task, the tool calls and the final reply."""
    return f"Task: {job.task}\n{transcript}"


def run(
    job: Job, *, version: Version, recorder: Recorder, run_number: int = 1
) -> tuple[str, JobRun]:
    """Work on the task. Return what happened and the record of what it cost."""
    job_run = recorder.start_job(
        app_type=APP_TYPE, app_version=version.name, job_id=job.job_id, run_number=run_number
    )
    shop = Shop()
    request = build_request(TASK, version, job.task) | {"tools": TOOLS}
    lines = []
    response = _work(job_run, request, shop, lines)
    complete = _is_complete(response)
    if complete and version.check_answer:
        if len(job_run.finish_reasons) < MAX_REQUESTS:
            # The model may use tools again while checking, so this is the same loop.
            request["messages"] += [
                as_conversation_turn(response),
                {"role": "user", "content": CHECK_PROMPT},
            ]
            response = _work(job_run, request, shop, lines)
            complete = _is_complete(response)
        else:
            complete = False
    if not complete:
        job_run.notes.append(INCOMPLETE)
    lines.append(f"Reply: {text_of(response)}")
    return "\n".join(lines), job_run


def _work(job_run: JobRun, request: dict, shop: Shop, lines: list[str]) -> Message:
    """Send the request and run the tools Claude asks for, until it stops asking.

    The request's messages grow as the work goes on, and lines gets one line
    for each tool call. Return the last response.
    """
    response = job_run.send(request)
    # Tools in a cut-off or refused response are not run: it may be incomplete.
    while response.stop_reason == "tool_use" and len(job_run.finish_reasons) < MAX_REQUESTS:
        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            content, is_error = shop.use(block.name, block.input)
            result = {"type": "tool_result", "tool_use_id": block.id, "content": content}
            if is_error:
                result["is_error"] = True
            results.append(result)
            failed = " (failed)" if is_error else ""
            lines.append(f"Tool: {block.name} {json.dumps(block.input, sort_keys=True)}{failed}")
        # The reply goes back unchanged, including any thinking.
        request["messages"] += [
            as_conversation_turn(response),
            {"role": "user", "content": results},
        ]
        response = job_run.send(request)
    return response


def _is_complete(response: Message) -> bool:
    """Say whether a reply finished normally and has text."""
    return response.stop_reason == "end_turn" and bool(text_of(response).strip())
