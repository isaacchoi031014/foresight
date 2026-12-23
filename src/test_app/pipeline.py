"""The pipeline application: analyze a document, extract facts and write a short report.

Each step is a separate request that reads the output of the step before it.
Only the first step reads the document.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from foresight.recorder import JobRun, Recorder
from test_app.common import INCOMPLETE, add_check, build_request, read_document, text_of
from test_app.versions import Version

APP_TYPE = "pipeline"

JOBS_FILE = Path(__file__).parent / "jobs" / "pipeline.json"

# Each step has a task for the system prompt and an instruction that follows its input.
ANALYZE_TASK = "Analyze the document. Use only what it says."
ANALYZE_PROMPT = (
    "Write notes on the document's purpose, its main points, who is affected, "
    "and important dates and amounts."
)

EXTRACT_TASK = "Extract facts from the notes. Use only what they say."
EXTRACT_PROMPT = 'List the key facts, one per line, as "label: value", using only the notes.'

REPORT_TASK = "Write reports from lists of facts. Use only the facts you are given."
REPORT_PROMPT = "Write a short report for {audience}, using only the facts."

CHECK_PROMPT = (
    "Check your report against the facts. Correct any mistakes, then give only the final report."
)


@dataclass(frozen=True)
class Job:
    job_id: str
    document: str
    audience: str


def load_jobs() -> list[Job]:
    """Return all pipeline jobs, in file order."""
    return [Job(**item) for item in json.loads(JOBS_FILE.read_text(encoding="utf-8"))]


def describe(job: Job, report: str) -> str:
    """Show who the report is for and what it says."""
    return f"Audience: {job.audience}\nReport: {report}"


def run(
    job: Job, *, version: Version, recorder: Recorder, run_number: int = 1
) -> tuple[str, JobRun]:
    """Run the three steps. Return the report and the record of what it cost.

    If a step does not finish normally or has no text, the later steps are skipped and that
    step's text is returned.
    """
    job_run = recorder.start_job(
        app_type=APP_TYPE, app_version=version.name, job_id=job.job_id, run_number=run_number
    )
    # For each step: the tag around its input, its task and its instruction.
    steps = [
        ("document", ANALYZE_TASK, ANALYZE_PROMPT),
        ("notes", EXTRACT_TASK, EXTRACT_PROMPT),
        ("facts", REPORT_TASK, REPORT_PROMPT.format(audience=job.audience)),
    ]
    text = read_document(job.document)
    for tag, task, instruction in steps:
        request = build_request(task, version, f"<{tag}>\n{text}\n</{tag}>\n\n{instruction}")
        response = job_run.send(request)
        text = text_of(response)
        if response.stop_reason != "end_turn":
            return text, job_run
        if not text.strip():
            job_run.notes.append(INCOMPLETE)
            return text, job_run
    # The check continues the last step's conversation.
    response = add_check(job_run, request, response, version=version, check_prompt=CHECK_PROMPT)
    return text_of(response), job_run
