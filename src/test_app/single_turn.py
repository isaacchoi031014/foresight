"""The single-turn application: answer one question about one document."""

import json
from dataclasses import dataclass
from pathlib import Path

from foresight.recorder import JobRun, Recorder, as_conversation_turn
from test_app.versions import Version

APP_TYPE = "single_turn"

DOCUMENTS = Path(__file__).parent / "documents"
JOBS_FILE = Path(__file__).parent / "jobs" / "single_turn.json"

# The version's answer style follows these sentences.
TASK = "Answer the question using only the document. If the answer is not in the document, say so."

CHECK_PROMPT = (
    "Check your answer against the document. Correct any mistakes, then give only the final answer."
)


@dataclass(frozen=True)
class Job:
    job_id: str
    document: str
    question: str


def load_jobs() -> list[Job]:
    """Return all single-turn jobs, in file order."""
    return [Job(**item) for item in json.loads(JOBS_FILE.read_text(encoding="utf-8"))]


def run(
    job: Job, *, version: Version, recorder: Recorder, run_number: int = 1
) -> tuple[str, JobRun]:
    """Ask the job's question. Return the answer and the record of what it cost."""
    document = (DOCUMENTS / f"{job.document}.txt").read_text(encoding="utf-8")
    system = f"{TASK} {version.answer_style}"
    if version.extra_instructions:
        system += f"\n\n{version.extra_instructions}"
    # Versions must differ only in what they set, so keep everything else fixed.
    request = {
        "model": version.model,
        "max_tokens": 4000,
        "output_config": {"effort": "low"},
        "system": system,
        "messages": [
            {"role": "user", "content": f"<document>\n{document}\n</document>\n\n{job.question}"}
        ],
    }
    job_run = recorder.start_job(
        app_type=APP_TYPE, app_version=version.name, job_id=job.job_id, run_number=run_number
    )
    response = job_run.send(request)
    # A cut-off or refused answer is not worth checking.
    if version.check_answer and response.stop_reason == "end_turn":
        messages = [
            *request["messages"],
            as_conversation_turn(response),
            {"role": "user", "content": CHECK_PROMPT},
        ]
        response = job_run.send(request | {"messages": messages})
    answer = "".join(block.text for block in response.content if block.type == "text")
    return answer, job_run
