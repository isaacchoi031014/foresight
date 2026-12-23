"""What the test applications share: reading documents, building requests and reading replies."""

from pathlib import Path

from anthropic.types import Message

from foresight.recorder import JobRun, as_conversation_turn
from test_app.versions import Version

DOCUMENTS = Path(__file__).parent / "documents"

# The note on a job that stopped before its work was finished. It flags the job.
INCOMPLETE = "job incomplete"

# How the note starts on a job whose recorded customer messages may not fit.
DRIFT = "possible drift"

# Labels for common reasons that an answer is not complete.
FLAGS = {
    "max_tokens": "CUT OFF",
    "model_context_window_exceeded": "CUT OFF",
    "refusal": "REFUSED",
}


def problems_of(job_run: JobRun) -> list[str]:
    """Return labels for what went wrong with a job's answers or attempts."""
    problems = [
        FLAGS.get(reason, f"ENDED EARLY ({reason})")
        for reason in job_run.finish_reasons
        # "tool_use" is a normal middle step of an agent job.
        if reason not in ("end_turn", "tool_use")
    ]
    if job_run.unresolved_attempts:
        problems.append(
            f"{job_run.unresolved_attempts} earlier attempt(s) may also have been charged"
        )
    return problems


def flag_reasons(job_run: JobRun) -> list[str]:
    """Return why a job is flagged. Drift is only a warning, so it is not a reason."""
    incomplete = [INCOMPLETE] if INCOMPLETE in job_run.notes else []
    return problems_of(job_run) + incomplete


def read_document(name: str) -> str:
    """Return the text of one document."""
    return (DOCUMENTS / f"{name}.txt").read_text(encoding="utf-8")


def build_request(task: str, version: Version, user_message: str) -> dict:
    """Build a one-message request. The version's answer style follows the task."""
    system = f"{task} {version.answer_style}"
    if version.extra_instructions:
        system += f"\n\n{version.extra_instructions}"
    # Versions must differ only in what they set, so keep everything else fixed.
    return {
        "model": version.model,
        "max_tokens": 4000,
        "output_config": {"effort": "low"},
        "system": system,
        "messages": [{"role": "user", "content": user_message}],
    }


def add_check(
    job_run: JobRun, request: dict, response: Message, *, version: Version, check_prompt: str
) -> Message:
    """Ask Claude to check its answer, if the version does that. Return the final response.

    An answer that ended normally but has no text marks the job as incomplete.
    """
    # A cut-off or refused answer is not worth checking.
    if response.stop_reason != "end_turn":
        return response
    # An empty answer cannot be sent back to be checked.
    if not text_of(response).strip():
        job_run.notes.append(INCOMPLETE)
        return response
    if not version.check_answer:
        return response
    messages = [
        *request["messages"],
        as_conversation_turn(response),
        {"role": "user", "content": check_prompt},
    ]
    checked = job_run.send(request | {"messages": messages})
    if checked.stop_reason == "end_turn" and not text_of(checked).strip():
        job_run.notes.append(INCOMPLETE)
    return checked


def text_of(response: Message) -> str:
    """Join the text of a response, leaving out any reasoning."""
    return "".join(block.text for block in response.content if block.type == "text")
