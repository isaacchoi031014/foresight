"""The single-turn application: answer one question about one document."""

import json
from dataclasses import dataclass
from pathlib import Path

from foresight.recorder import JobRun, Recorder
from test_app.common import add_check, build_request, read_document, text_of
from test_app.versions import Version

APP_TYPE = "single_turn"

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


def describe(job: Job, answer: str) -> str:
    """Show what was asked and what came back."""
    return f"Question: {job.question}\nAnswer: {answer}"


def run(
    job: Job, *, version: Version, recorder: Recorder, run_number: int = 1
) -> tuple[str, JobRun]:
    """Ask the job's question. Return the answer and the record of what it cost."""
    document = read_document(job.document)
    request = build_request(
        TASK, version, f"<document>\n{document}\n</document>\n\n{job.question}"
    )
    job_run = recorder.start_job(
        app_type=APP_TYPE, app_version=version.name, job_id=job.job_id, run_number=run_number
    )
    response = job_run.send(request)
    response = add_check(job_run, request, response, version=version, check_prompt=CHECK_PROMPT)
    return text_of(response), job_run
