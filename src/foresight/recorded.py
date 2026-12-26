"""A stand-in for the provider that answers with real answers recorded earlier.

A replay costs nothing. An application receives the answer that the recorded run
of the same job got to its most similar request at the same step of the
conversation, so it takes a real path, with real tool calls. It has the parts of the Anthropic
client that Recorder uses. It keeps no state between requests, because the
requests of several jobs arrive at the same time.
"""

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from anthropic.types import Message

MISSING = "I cannot continue."  # For a step that the recorded runs never reached.
MISSING_ID = "msg_missing_"  # Starts the id of such an answer.
SHINGLE = 3  # Words.
# The name of a run's temporary folder (runner.py), which differs between runs.
_WORK_FOLDER = re.compile(r"foresight-[0-9a-f]{16}")


class RecordedClaude:
    def __init__(self, records: Iterable[tuple[str, str, str]]):
        """records are (job, request_json, response_json) of recorded requests."""
        self.messages = self
        self._records = []
        # Sorted, so that a tie is always broken the same way.
        for job, request_json, response_json in sorted(records):
            request = json.loads(request_json)
            self._records.append((job, _kind(request), _opening(request), _shingles(request),
                                  json.loads(response_json)))  # fmt: skip

    @classmethod
    def load(
        cls, database: Path | str, app: str, job_ids: Iterable[str], version: str = "original"
    ) -> "RecordedClaude":
        """Read the answers of the first run of these jobs. The database is only read."""
        return cls(recorded(database, app, job_ids, version))

    def with_options(self, *, max_retries: int) -> "RecordedClaude":
        return self

    def count_tokens(self, **request) -> SimpleNamespace:
        request.pop("max_tokens", None)
        return SimpleNamespace(input_tokens=len(json.dumps(request)) // 4 + 1)

    def _of_the_same_job_and_step(self, request: Mapping) -> list:
        """The job is the one whose conversations began most like this one."""
        own = _opening(request)
        scores = [_similarity(own, one[2]) for one in self._records]
        best = max(scores, default=0.0)
        jobs = {one[0] for one, score in zip(self._records, scores) if score == best}
        return [one for one in self._records if one[0] in jobs and one[1] == _kind(request)]

    def create(self, **request) -> Message:
        digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        candidates = self._of_the_same_job_and_step(request)
        prefix = "msg_rec_" if candidates else MISSING_ID
        if candidates:
            own = _shingles(request)
            *_, found = max(candidates, key=lambda one: _similarity(own, one[3]))  # The first.
            content, stop = found["content"], found["stop_reason"]
            # A recorded command can name the recorded run's folder. Name this run's.
            if own_folder := _WORK_FOLDER.search(json.dumps(request)):
                content = json.loads(_WORK_FOLDER.sub(own_folder[0], json.dumps(content)))
        else:
            content, stop = [{"type": "text", "text": MISSING}], "end_turn"
        # Tiny figures, so that the pretended costs never reach the ledger's limit.
        return Message.construct(
            id=f"{prefix}{digest[:20]}",
            type="message",
            role="assistant",
            model=request["model"],
            content=content,
            stop_reason=stop,
            stop_sequence=None,
            usage={"input_tokens": 1, "output_tokens": 1},
        )


def recorded(
    database: Path | str, app: str, job_ids: Iterable[str], version: str = "original"
) -> list[tuple[str, str, str]]:
    address = f"{Path(database).resolve().as_uri()}?mode=ro"
    found_all = []
    with closing(sqlite3.connect(address, uri=True)) as db:
        for job in job_ids:
            rows = db.execute(
                "SELECT request_keys FROM app_runs WHERE app = ? AND job_id = ?"
                " AND run_number = 1 AND substr(version, 1, ?) = ?",
                (app, job, len(version) + 1, f"{version}@"),
            ).fetchall()
            if len(rows) != 1:
                raise ValueError(f"Not exactly one recorded run of {app} {job}: {len(rows)}.")
            found_all += _answers(db, app, job, json.loads(rows[0][0]))
    return found_all


def answers(
    database: Path | str, app: str, keys: Mapping[str, Iterable[str]]
) -> list[tuple[str, str, str]]:
    """Return the records of the requests with these keys, by job. The database is only read."""
    address = f"{Path(database).resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(address, uri=True)) as db:
        return [record for job, own in keys.items() for record in _answers(db, app, job, own)]


def _answers(db: sqlite3.Connection, app: str, job: str, keys: Iterable[str]) -> list:
    found_all = []
    for key in keys:
        found = db.execute(
            "SELECT request_json, response_json FROM requests"
            " WHERE request_key = ? AND status = 'completed' LIMIT 1",
            (key,),
        ).fetchone()
        if found is None:
            raise ValueError(f"A recorded answer of {app} {job} is missing.")
        found_all.append((job, *found))
    return found_all


def _opening(request: Mapping) -> frozenset[tuple[str, ...]]:
    """What the conversation began with: it names the job's task or question."""
    opening = []
    for message in request["messages"]:
        if message.get("role") == "assistant":
            break
        opening.append(message)
    return _shingles({"messages": opening})


def _kind(request: Mapping) -> tuple[int, bool]:
    """The step of the conversation, and whether tools are offered."""
    steps = sum(message.get("role") == "assistant" for message in request["messages"])
    return steps, bool(request.get("tools"))


def _shingles(request: Mapping) -> frozenset[tuple[str, ...]]:
    words = " ".join(_texts([request.get("system", ""), request["messages"]])).split()
    return frozenset(tuple(words[i : i + SHINGLE]) for i in range(max(1, len(words) - SHINGLE + 1)))


def _texts(value: object) -> Iterable[str]:
    """Return every text in the messages, without the names of the fields and random ids."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for part in value:
            yield from _texts(part)
    elif isinstance(value, dict):
        for name, part in value.items():
            if name not in ("type", "role", "id", "tool_use_id", "signature", "cache_control"):
                yield from _texts(part)


def _similarity(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a | b else 1.0
