"""Reads the "Exgentic Agent LLM Traces v2" records (Parquet files) into traces.

One session in the records is one trace. The app is the benchmark, the version
is "harness / model" (the harness is how the agent is built), and every job has
one run. The records give each run a new number, so jobs are matched by the text
of the task.

Reading the Parquet files is slow and needs the optional package pyarrow, so the
small result is saved as JSON next to the files and used again.
"""

import hashlib
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from foresight import trace as trace_module
from foresight.importers import opentelemetry
from foresight.importers.opentelemetry import (
    INPUT,
    OPERATION,
    OUTPUT,
    REQUEST_MODEL,
    failed,
    is_model_request,
    read_spans,
)
from foresight.locked import check_unlocked
from foresight.trace import Call, Trace, check_unique

# A cache is made again if any of the code it came from changes.
CODE_FILES = (__file__, opentelemetry.__file__, trace_module.__file__)

# Set by the model's provider. Without it, token counts may be estimates.
RESPONSE_ID = "gen_ai.response.id"

BENCHMARKS = ("appworld", "browsecompplus", "swebench")

# The statuses not counted as "ended early". "unknown" only means that success was
# not judged; every status is counted in the report.
FINISHED = ("success", "unsuccessful", "unknown")

COLUMNS = ["benchmark", "harness", "models", "session_id", "status", "total_tokens", "spans"]


@dataclass
class VersionReport:
    """Counts about one version of one benchmark. No tokens or costs."""

    sessions: int = 0
    jobs: int = 0  # Sessions that became a trace.
    no_task_key: int = 0  # Sessions whose task could not be read: unmatched.
    repeated_tasks: int = 0  # Tasks with more than one session: unmatched.
    repeated_sessions: int = 0  # The sessions of those tasks.
    # How many fewer sessions this version has than the fullest version of the benchmark.
    missing_sessions: int = 0
    statuses: dict[str, int] = field(default_factory=dict)  # Status -> sessions.
    spans: int = 0
    skipped_spans: int = 0  # Spans that are not requests to a model.
    other_model_calls: int = 0  # Calls to a model other than the session's.
    sessions_without_total: int = 0  # No total of its own to check the spans against.
    error_spans: int = 0
    missing_usage_with_error: int = 0
    missing_usage_without_error: int = 0
    zero_input_calls: int = 0  # Successful requests; also counted as missing usage.
    zero_output_calls: int = 0  # Successful requests.
    unmeasured_usage: int = 0  # Successful, with token counts but no response id.
    sessions_without_calls: int = 0
    total_tokens_differ: int = 0  # The session's own total does not match its spans.
    ended_early: dict[str, int] = field(default_factory=dict)  # Status -> sessions.


@dataclass(frozen=True)
class ExgenticData:
    traces: list[Trace]
    distinct_tasks: int
    versions: dict[str, VersionReport]


def read_exgentic(
    folder: Path | str, benchmark: str, *, allow_locked: bool = False
) -> ExgenticData:
    """Return the traces of one benchmark from the Parquet files in a folder."""
    check_unlocked(benchmark, allow_locked)  # Before anything is read.
    if benchmark not in BENCHMARKS:
        raise ValueError(f"Unknown benchmark {benchmark!r}. Choose from {BENCHMARKS}.")
    folder = Path(folder)
    files = sorted(folder.glob("*.parquet"))
    if not files:
        raise ValueError(f"No Parquet files in {folder}")

    fingerprint = _fingerprint(folder, files)
    cache = folder / "cache" / f"{benchmark}.json"
    if cache.exists():
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved["source"] == fingerprint:
            return _from_json(saved["data"])

    data = build_traces(_read_rows(files, benchmark), benchmark, allow_locked=allow_locked)
    if not data.versions:
        # For example, a download that stopped halfway. Nothing is cached.
        raise ValueError(f"No sessions of {benchmark!r} in the files of {folder}")
    cache.parent.mkdir(exist_ok=True)
    # Written under another name first, so a stopped run leaves no broken cache.
    unfinished = cache.with_suffix(".tmp")
    unfinished.write_text(
        json.dumps({"source": fingerprint, "data": _to_json(data)}), encoding="utf-8"
    )
    unfinished.replace(cache)
    return data


def build_traces(rows, benchmark: str, *, allow_locked: bool = False) -> ExgenticData:
    """Turn session rows (dictionaries) into traces and counts.

    A task with more than one session in a version is left out of that version
    and counted, because there is no fair way to choose between them.
    """
    check_unlocked(benchmark, allow_locked)
    reports: dict[str, VersionReport] = {}
    found: dict[str, dict[str, list[Trace]]] = {}  # version -> job_id -> traces
    session_ids = set()
    for row in rows:
        if row["benchmark"] != benchmark:
            continue
        if len(row["models"]) != 1:
            raise ValueError(f"Session {row['session_id']!r} does not name exactly one model.")
        version = f"{row['harness']} / {row['models'][0]}"
        if (version, row["session_id"]) in session_ids:
            raise ValueError(f"Session listed twice: {row['session_id']!r}")
        session_ids.add((version, row["session_id"]))

        report = reports.setdefault(version, VersionReport())
        jobs = found.setdefault(version, {})
        report.sessions += 1
        key = task_key(benchmark, row["spans"][0]["attributes"]) if row["spans"] else None
        job_id = "" if key is None else _job_id(key)
        status = row["status"]
        spans = [_span(span) for span in row["spans"]]
        imported = read_spans(
            spans,
            app=benchmark,
            version=version,
            job_id=job_id,
            run=0,  # The records have one run of each job.
            ended_early=None if status in FINISHED else str(status),
        )
        _count(report, row, spans, imported)
        if key is None:
            report.no_task_key += 1
        else:
            jobs.setdefault(job_id, []).append(imported.trace)

    all_jobs = {job_id for jobs in found.values() for job_id in jobs}
    traces = []
    most = max((report.sessions for report in reports.values()), default=0)
    for version, jobs in sorted(found.items()):
        report = reports[version]
        report.missing_sessions = most - report.sessions
        for job_id, sessions in sorted(jobs.items()):
            if len(sessions) > 1:
                report.repeated_tasks += 1
                report.repeated_sessions += len(sessions)
            else:
                report.jobs += 1
                traces.append(sessions[0])
    check_unique(traces)
    return ExgenticData(traces, len(all_jobs), dict(sorted(reports.items())))


def unpaired_jobs(data: ExgenticData, original: str, changed: str) -> tuple[int, int]:
    """Return how many jobs only the original has, and how many only the changed version has.

    Jobs unmatched within a version (repeated or unreadable tasks) are not in
    either number. They are in that version's report.
    """
    for version in (original, changed):
        if version not in data.versions:
            raise ValueError(f"No such version: {version!r}")
    first = {trace.job_id for trace in data.traces if trace.version == original}
    second = {trace.job_id for trace in data.traces if trace.version == changed}
    return len(first - second), len(second - first)


def task_key(benchmark: str, attributes: dict):
    """Return what identifies a session's task, or None if it cannot be found.

    These are the rules of pairing_check.py, which was used to plan the test.
    """
    text = "\n".join(
        str(part.get("content", ""))
        for message in json.loads(attributes.get("gen_ai.input.messages") or "[]")
        for part in message["parts"]
    )
    if benchmark == "appworld":
        task = re.search(
            r"Task from supervisor:(?:\\n|\s)*(.+?)(?:<policy>|\n\n|\n<|\Z)", text, re.S
        )
        if not task:
            return None
        system = attributes.get("gen_ai.system_instructions") or ""
        email = re.search(r"['\"]email\\?['\"]: \\?['\"]([^'\"\\]+)", text + system)
        words = _normal(task[1])[:300]
        return (words, email[1] if email else None) if words else None
    if benchmark == "browsecompplus":
        task = re.search(r"Question:(.+?)(?:You must|Your response|Submit|\n\n|\Z)", text, re.S)
        return (_normal(task[1])[:200] or None) if task else None
    task = re.search(
        r"Repository directory on the remote machine:(.{0,6000})",
        text.replace("\\n", "\n"),
        re.S,
    )
    return (_normal(task[1])[:900] or None) if task else None


def _normal(text: str) -> str:
    """Remove differences in punctuation, spacing and capital letters."""
    text = text.replace("\\n", " ").replace("\\'", "'").replace('\\"', '"')
    return re.sub(r"\W+", " ", text).strip().lower()


def _job_id(key) -> str:
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]


def _span(span: dict) -> dict:
    """Return a span as the OpenTelemetry importer expects it, without the messages.

    The response's model name is left out on purpose: some records give a cloud
    provider's long name there, and the requested name is the one with a price.
    Parquet lists every attribute, so empty ones are removed.
    """
    attributes = {
        name: span["attributes"].get(name)
        for name in (OPERATION, REQUEST_MODEL, INPUT, OUTPUT)
    }
    return {
        "span_id": span["span_id"],
        "parent_span_id": span.get("parent_span_id") or None,
        # A real time, because text with and without fractions does not sort safely.
        "start_time": (
            datetime.fromisoformat(span["start_time"]) if span.get("start_time") else None
        ),
        "status": span.get("status"),
        "attributes": {name: value for name, value in attributes.items() if value is not None},
    }


def _count(report: VersionReport, row: dict, spans: list[dict], imported) -> None:
    """Add one session's counts to its version's report."""
    other = [problem for problem in imported.problems if problem.reason != "no token usage"]
    if other:
        raise ValueError(f"Session {row['session_id']!r}: {other[0].reason}.")
    calls = imported.trace.calls
    report.spans += len(row["spans"])
    report.error_spans += sum((span.get("status") or {}).get("code") == 2 for span in row["spans"])
    report.missing_usage_with_error += sum(problem.failed for problem in imported.problems)
    report.missing_usage_without_error += sum(not problem.failed for problem in imported.problems)
    for raw, span in zip(row["spans"], spans):
        if not is_model_request(span) or failed(span):
            continue
        tokens_in, tokens_out = (span["attributes"].get(name) for name in (INPUT, OUTPUT))
        report.zero_input_calls += tokens_in == 0
        report.zero_output_calls += tokens_out == 0
        if tokens_in and tokens_out is not None and not raw["attributes"].get(RESPONSE_ID):
            report.unmeasured_usage += 1
    report.sessions_without_calls += not calls
    status = str(row["status"])
    report.statuses[status] = report.statuses.get(status, 0) + 1
    report.skipped_spans += len(row["spans"]) - len(calls) - len(imported.problems)
    report.other_model_calls += sum(call.model != row["models"][0] for call in calls)
    total = row.get("total_tokens")
    report.sessions_without_total += total is None
    if total is not None:
        report.total_tokens_differ += total != sum(
            call.input_tokens + call.output_tokens for call in calls
        )
    if imported.trace.ended_early:
        status = imported.trace.ended_early
        report.ended_early[status] = report.ended_early.get(status, 0) + 1


def _read_rows(files: list[Path], benchmark: str):
    """Yield the session rows of a benchmark, one row group at a time to save memory."""
    try:
        import pyarrow.parquet as parquet
    except ImportError as error:
        raise ImportError(
            "Reading the Exgentic files needs pyarrow. Install it with: uv sync --extra data"
        ) from error
    for path in files:
        source = parquet.ParquetFile(path)
        for group in range(source.num_row_groups):
            names = source.read_row_group(group, columns=["benchmark"]).column(0).to_pylist()
            wanted = [index for index, name in enumerate(names) if name == benchmark]
            if wanted:
                yield from source.read_row_group(group, columns=COLUMNS).take(wanted).to_pylist()


def _fingerprint(folder: Path, files: list[Path]) -> list:
    """Describe the input and the code, so that an out-of-date cache is not used."""
    revision = folder / "REVISION"
    return [
        [hashlib.sha256(Path(code).read_bytes()).hexdigest() for code in CODE_FILES],
        revision.read_text(encoding="utf-8").strip() if revision.exists() else None,
        [[path.name, path.stat().st_size, path.stat().st_mtime_ns] for path in files],
    ]


def _to_json(data: ExgenticData) -> dict:
    return {
        "traces": [asdict(trace) for trace in data.traces],
        "distinct_tasks": data.distinct_tasks,
        "versions": {name: asdict(report) for name, report in data.versions.items()},
    }


def _from_json(saved: dict) -> ExgenticData:
    traces = [
        Trace(**(trace | {"calls": tuple(Call(**call) for call in trace["calls"])}))
        for trace in saved["traces"]
    ]
    versions = {name: VersionReport(**report) for name, report in saved["versions"].items()}
    return ExgenticData(traces, saved["distinct_tasks"], versions)
