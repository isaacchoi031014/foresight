"""The simple estimate: what a changed version would cost if answers kept their length.

The changed application's own code runs, but instead of asking Claude it is
given the recorded answers of the original. Only the input of each new request
has to be counted, which is free.
"""

import copy
import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import anthropic
from anthropic.types import Message

from foresight.ledger import DEFAULT_PATH
from foresight.prices import cost_of
from foresight.recorder import Exchange, Recorder
from test_app.versions import VERSIONS, Version

COUNTS_FILE = DEFAULT_PATH.with_name("token_counts.db")

# The settings that recorded reasoning (thinking) belongs to, besides the messages.
SETTINGS = ("model", "system", "tools", "output_config")

THINKING_TYPES = ("thinking", "redacted_thinking")

# Takes a request without max_tokens and returns its number of input tokens.
CountTokens = Callable[[dict], int]


class EstimateError(Exception):
    """The recorded answers do not fit the changed application, so no estimate is made."""


@dataclass(frozen=True)
class Estimate:
    cost: int  # In nanodollars.
    unchanged: bool  # Every request is exactly the same as the original's.


class TokenCounter:
    """Counts input tokens with Anthropic's free service and remembers the results."""

    def __init__(self, path: Path | str = COUNTS_FILE, client: anthropic.Anthropic | None = None):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._client = client  # Created on first use, so saved counts need no API key.
        self._db = sqlite3.connect(path, isolation_level=None, timeout=30)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS counts (key TEXT PRIMARY KEY, tokens INTEGER NOT NULL)"
        )

    def __call__(self, request: dict) -> int:
        text = json.dumps(request, sort_keys=True, ensure_ascii=False)
        key = hashlib.sha256(text.encode()).hexdigest()
        saved = self._db.execute("SELECT tokens FROM counts WHERE key = ?", (key,)).fetchone()
        if saved:
            return saved[0]
        if self._client is None:
            self._client = anthropic.Anthropic()
        tokens = self._client.messages.count_tokens(**request).input_tokens
        self._db.execute("INSERT OR REPLACE INTO counts VALUES (?, ?)", (key, tokens))
        return tokens

    def close(self) -> None:
        self._db.close()


def estimate(
    app, job, version: Version, recorder: Recorder, count_tokens: CountTokens
) -> Estimate:
    """Return the simple estimate of one job on one version.

    app is an application module, such as test_app.agent. The recorder must not
    allow paid calls: it raises PaidCallsDisabled if the job's original run was
    not recorded.
    """
    if recorder.allows_paid_calls:
        raise ValueError("The simple estimate is free, so its recorder must not allow paid calls.")
    _, original = app.run(job, version=VERSIONS["original"], recorder=recorder)

    # The run gets a name of its own, so that it can be told apart from the chatbot's
    # replay of the original, even when the version being estimated is the original.
    # The name only labels the run; the requests come from the other settings.
    marked = replace(version, name=f"estimate of {version.name}")
    stand_in = _StandInRun(original.exchanges, marked, app.CHECK_PROMPT, count_tokens)
    app.run(job, version=marked, recorder=_StandInRecorder(recorder, app.APP_TYPE, stand_in))
    stand_in.check_all_used()
    return Estimate(cost=stand_in.cost, unchanged=stand_in.unchanged)


class _StandInRecorder:
    """Gives the changed version's run the stand-in. Other runs use the real recorder.

    The chatbot also replays the original conversation to get the customer's
    messages, and that must stay a real (free) replay.
    """

    def __init__(self, recorder: Recorder, app_type: str, stand_in: "_StandInRun"):
        self._recorder = recorder
        self._app_type = app_type
        self._stand_in = stand_in

    def start_job(self, *, app_type: str, app_version: str, job_id: str, run_number: int = 1):
        if app_type == self._app_type and app_version == self._stand_in.version.name:
            return self._stand_in
        return self._recorder.start_job(
            app_type=app_type, app_version=app_version, job_id=job_id, run_number=run_number
        )


class _StandInRun:
    """Behaves like a JobRun, but answers with the recorded responses of the original."""

    def __init__(
        self,
        exchanges: list[Exchange],
        version: Version,
        check_prompt: str,
        count_tokens: CountTokens,
    ):
        self.version = version
        self._exchanges = exchanges
        self._check_prompt = check_prompt
        self._count_tokens = count_tokens
        self._used = 0  # How many recorded exchanges have been used.
        self.unchanged = True
        # The same totals and notes that a JobRun has.
        self.cost = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.finish_reasons: list[str | None] = []
        self.unresolved_attempts = 0
        self.notes: list[str] = []

    def send(self, request: dict) -> Message:
        """Price the request and return the recorded response that stands for its answer."""
        added = request["messages"][-1] == {"role": "user", "content": self._check_prompt}
        if added:
            # An added check is answered like the reply it checks, at the same length.
            if self._used == 0:
                raise EstimateError("A check was asked for before any answer.")
            recorded = self._exchanges[self._used - 1]
        else:
            if self._used == len(self._exchanges):
                raise EstimateError(
                    f"The changed version sends more requests than the {self._used} recorded."
                )
            recorded = self._exchanges[self._used]
            self._used += 1

        if request == recorded.request:
            input_tokens = recorded.input_tokens  # What was really billed.
        else:
            self.unchanged = False
            input_tokens = self._count(request, recorded.request)

        self.input_tokens += input_tokens
        self.output_tokens += recorded.output_tokens
        self.cost += cost_of(request["model"], input_tokens, recorded.output_tokens)
        self.finish_reasons.append(recorded.response.stop_reason)
        return recorded.response

    def check_all_used(self) -> None:
        left = len(self._exchanges) - self._used
        if left:
            raise EstimateError(f"The changed version did not use {left} recorded answer(s).")

    def _count(self, request: dict, original: dict) -> int:
        """Count the input tokens of a new request.

        Claude only accepts recorded thinking with the settings that produced
        it. With other settings, the request is counted without thinking, and
        the size of the thinking is measured under the original settings.
        """
        countable = {key: value for key, value in request.items() if key != "max_tokens"}
        settings = {key: original[key] for key in SETTINGS if key in original}
        same_settings = settings == {key: request[key] for key in SETTINGS if key in request}
        messages = countable["messages"]
        if same_settings or not _has_thinking(messages):
            return self._count_tokens(countable)

        bare = _without_thinking(messages)
        with_thinking = self._count_tokens(settings | {"messages": messages})
        without_thinking = self._count_tokens(settings | {"messages": bare})
        return self._count_tokens(countable | {"messages": bare}) + (
            with_thinking - without_thinking
        )


def _has_thinking(messages: list[dict]) -> bool:
    return any(
        block["type"] in THINKING_TYPES
        for message in messages
        if isinstance(message["content"], list)
        for block in message["content"]
    )


def _without_thinking(messages: list[dict]) -> list[dict]:
    """Return a copy of the messages with all thinking blocks removed."""
    messages = copy.deepcopy(messages)
    for message in messages:
        if isinstance(message["content"], list):
            message["content"] = [
                block for block in message["content"] if block["type"] not in THINKING_TYPES
            ]
            if not message["content"]:
                raise EstimateError("A message holds only thinking, so it cannot be counted.")
    return messages
