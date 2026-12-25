"""Turns runs of the test applications, replayed from our ledger, into traces.

The ledger's rows cannot simply be grouped by version: versions share saved
answers, and a row only names the version that paid for it first. So the
application is run again from saved answers, and what that run used (its
"exchanges") becomes the trace.
"""

import sqlite3
from pathlib import Path

from foresight.ledger import Ledger
from foresight.recorder import JobRun
from foresight.trace import Call, Trace

# The reasons a response ends that do not mean something went wrong.
# "tool_use" is a normal middle step of an agent.
NORMAL_ENDINGS = ("end_turn", "tool_use")


class ReadOnlyLedger(Ledger):
    """A ledger that can be read but never changed. SQLite itself refuses writes."""

    def __init__(self, path: Path | str):
        # Ledger.__init__ is not called, because it creates folders and tables.
        self.path = Path(path).resolve()
        self._db = sqlite3.connect(
            f"{self.path.as_uri()}?mode=ro", uri=True, isolation_level=None, timeout=30
        )
        self._db.row_factory = sqlite3.Row


def trace_from_job_run(
    job_run: JobRun, *, app: str, version: str, job_id: str, run: int
) -> Trace:
    """Return the trace of a finished run of a job.

    ended_early is the first unusual reason a response ended, such as
    "max_tokens", or "tool_use" if the run stopped while a tool was still
    wanted. Notes that an application adds about a run are not read, and neither
    are failed attempts that may have been charged (unresolved_attempts).
    """
    calls = tuple(
        Call(
            model=exchange.request["model"],  # The model the cost was worked out with.
            input_tokens=exchange.input_tokens,
            output_tokens=exchange.output_tokens,
            order=order,
            call_id=exchange.response.id,
            cache_read_tokens=exchange.cache_read_tokens,
            cache_write_5m_tokens=exchange.cache_write_5m_tokens,
            cache_write_1h_tokens=exchange.cache_write_1h_tokens,
        )
        for order, exchange in enumerate(job_run.exchanges, start=1)
    )
    unusual = [reason for reason in job_run.finish_reasons if reason not in NORMAL_ENDINGS]
    if not unusual and job_run.finish_reasons[-1:] == ["tool_use"]:
        unusual = ["tool_use"]
    return Trace(
        app=app,
        version=version,
        job_id=job_id,
        run=run,
        calls=calls,
        ended_early=str(unusual[0]) if unusual else None,
    )
