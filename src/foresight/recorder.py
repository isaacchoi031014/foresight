"""Sends requests to Claude through the spending guard and saves every result.

This is the only file that may send paid requests.
"""

import copy
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import anthropic
from anthropic.types import Message

from foresight.ledger import DEFAULT_PATH, Ledger
from foresight.prices import cost_of, format_dollars, from_dollars

# Only these settings are allowed. Others, such as fast mode, change the price.
ALLOWED_SETTINGS = {
    "model", "max_tokens", "messages", "system", "tools", "output_config", "thinking",
}
THINKING_DISPLAY = ("summarized", "omitted")

# Longer answers would require streaming, which the experiment does not need.
MAX_OUTPUT_TOKENS = 16_000

# Errors that mean Claude refused the request before doing any work. Any other
# error might have been charged, so it is recorded as uncertain.
NOT_CHARGED = {400, 401, 403, 404, 413, 422, 429}


class PaidCallsDisabled(Exception):
    """A new request was needed, but paid calls are turned off."""


class UncertainCost(Exception):
    """A response arrived, but its exact cost could not be calculated."""


class CostAboveReservation(Exception):
    """A request cost more than expected. Its true cost was saved."""


@dataclass(frozen=True)
class Exchange:
    """One request of a job run, with its response and what it cost."""

    request: dict
    response: Message
    input_tokens: int
    output_tokens: int
    cost: int  # In nanodollars.
    cache_read_tokens: int = 0
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0


class Recorder:
    """Returns saved responses when available, and otherwise asks Claude.

    Paid calls are off by default. To turn them on, the caller must supply the
    amount approved for the experiment. The client setting is for tests only.
    """

    def __init__(
        self,
        ledger: Ledger,
        *,
        experiment: str,
        allow_paid_calls: bool = False,
        approved_dollars: str | int | float | None = None,
        client: anthropic.Anthropic | None = None,
    ):
        self._ledger = ledger
        self._experiment = experiment
        self._client = None
        self._limit = 0
        if allow_paid_calls:
            if approved_dollars is None:
                raise ValueError("Paid calls require approved_dollars.")
            if client is None and ledger.path != DEFAULT_PATH:
                raise ValueError(f"Paid calls must use the main ledger: {DEFAULT_PATH}")
            self._limit = from_dollars(approved_dollars)
            # Automatic retries are off so that no attempt bypasses the guard.
            self._client = (client or anthropic.Anthropic()).with_options(max_retries=0)

    @property
    def experiment(self) -> str:
        """The name that this recorder's spending is recorded under."""
        return self._experiment

    @property
    def allows_paid_calls(self) -> bool:
        return self._client is not None

    @property
    def ledger_path(self) -> Path:
        return self._ledger.path

    def open_ledger(self) -> Ledger:
        """A new connection for another thread, with the same limits."""
        return self._ledger.reopen()

    def using(self, ledger: Ledger, *, saved_only: bool = False) -> "Recorder":
        """Return a copy that writes through another connection to the same ledger.

        Each thread needs its own connection. With saved_only, the copy cannot pay.
        """
        if ledger.path != self._ledger.path:
            raise ValueError("The copy must use the same ledger file.")
        if ledger.total_limit != self._ledger.total_limit:
            raise ValueError("The copy must have the same total limit.")
        other = copy.copy(self)
        other._ledger = ledger
        if saved_only:
            other._client = None
        return other

    def start_job(
        self, *, app_type: str, app_version: str, job_id: str, run_number: int = 1
    ) -> "JobRun":
        """Begin one run of a job. Send all of the run's requests through the result.

        Use a new run_number to repeat a job; otherwise saved responses are
        returned, even if another experiment or app version paid for them.
        """
        return JobRun(
            self, app_type=app_type, app_version=app_version, job_id=job_id, run_number=run_number
        )

    def _send(
        self,
        request: dict,
        *,
        app_type: str,
        app_version: str,
        job_id: str,
        step: int,
        run_number: int,
    ) -> sqlite3.Row:
        """Return the response to one request, with its cost and tokens."""
        request, request_json = prepare_request(request)
        # app_version is left out, so that versions share identical requests.
        identity = json.dumps([app_type, job_id, run_number, step, request_json])
        return self.answer(
            request,
            request_json,
            request_key=hashlib.sha256(identity.encode()).hexdigest(),
            app_type=app_type,
            app_version=app_version,
            job_id=job_id,
            step=step,
            run_number=run_number,
        )

    def answer(
        self,
        request: dict,
        request_json: str,
        *,
        request_key: str,
        app_type: str,
        app_version: str,
        job_id: str,
        step: int,
        run_number: int,
    ) -> sqlite3.Row:
        """Return the saved response for request_key, or send the request through the guard.

        request and request_json must come from prepare_request(). The caller
        chooses request_key: requests with the same key share one paid answer.
        """
        saved = self._ledger.find_saved(request_key)
        if saved is not None:
            return saved
        if self._client is None:
            raise PaidCallsDisabled(
                f"No saved response for job {job_id!r}, run {run_number}, step {step}."
            )

        reserved = self._highest_cost(request)
        row_id = self._ledger.reserve(
            amount=reserved,
            experiment=self._experiment,
            experiment_limit=self._limit,
            app_type=app_type,
            job_id=job_id,
            app_version=app_version,
            run_number=run_number,
            step=step,
            request_key=request_key,
            request_model=request["model"],
            request_json=request_json,
        )
        self._send_reserved(row_id, request, reserved)
        return self._ledger.find_saved(request_key)

    def _highest_cost(self, request: dict) -> int:
        """Estimate the most a request could cost, including a safety margin.

        With prompt caching, all input is priced at the highest write price that
        the request asks for.
        """
        # Counting tokens is free, but the count is only an estimate.
        countable = {k: v for k, v in request.items() if k != "max_tokens"}
        counted = self._client.messages.count_tokens(**countable).input_tokens
        input_tokens = counted + counted // 10 + 200
        lasting = cache_lifetimes(request)
        if "1h" in lasting:
            return cost_of(request["model"], 0, request["max_tokens"],
                           cache_write_1h=input_tokens)
        if lasting:
            return cost_of(request["model"], 0, request["max_tokens"],
                           cache_write_5m=input_tokens)
        return cost_of(request["model"], input_tokens, request["max_tokens"])

    def _send_reserved(self, row_id: int, request: dict, reserved: int) -> None:
        """Send a request whose cost is reserved, and save the result."""
        try:
            response = self._client.messages.create(**request)
        except anthropic.APIStatusError as error:
            note = f"{type(error).__name__} (HTTP {error.status_code})"
            if error.status_code in NOT_CHARGED:
                self._ledger.mark_rejected(row_id, note)
            else:
                self._ledger.mark_uncertain(row_id, note)
            raise
        except Exception as error:
            # For example, a lost connection: Claude may still have answered.
            self._ledger.mark_uncertain(row_id, type(error).__name__)
            raise

        response_json = response.to_json()
        usage = response.usage
        problem = _pricing_problem(usage, caching=bool(cache_lifetimes(request)))
        if problem:
            self._ledger.mark_uncertain(row_id, problem, response_json)
            raise UncertainCost(problem)
        read, write_5m, write_1h = cache_tokens(usage)
        cost = cost_of(
            request["model"], usage.input_tokens, usage.output_tokens, read, write_5m, write_1h
        )
        self._ledger.mark_completed(
            row_id,
            cost=cost,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=read,
            cache_write_5m_tokens=write_5m,
            cache_write_1h_tokens=write_1h,
            response_json=response_json,
        )
        if cost > reserved:
            raise CostAboveReservation(
                f"Reserved {format_dollars(reserved)} but paid {format_dollars(cost)}. "
                "Review the safety margin before continuing."
            )


class JobRun:
    """One run of one job: sends its requests and adds up what they cost.

    The totals cover exactly the responses this run used, whether they were
    newly paid for or saved earlier. Create with Recorder.start_job().
    """

    def __init__(
        self, recorder: Recorder, *, app_type: str, app_version: str, job_id: str, run_number: int
    ):
        self._recorder = recorder
        self._app_type = app_type
        self._app_version = app_version
        self._job_id = job_id
        self._run_number = run_number
        self.cost = 0  # In nanodollars.
        self.input_tokens = 0
        self.output_tokens = 0
        self.finish_reasons: list[str | None] = []  # Why each response ended, in step order.
        self.unresolved_attempts = 0  # Failed tries that may have been charged; not in cost.
        self.notes: list[str] = []  # Remarks the application adds about this run.
        self.exchanges: list[Exchange] = []  # One per response, in step order.

    def send(self, request: dict) -> Message:
        """Return Claude's response to the job's next request."""
        result = self._recorder._send(
            request,
            app_type=self._app_type,
            app_version=self._app_version,
            job_id=self._job_id,
            step=len(self.finish_reasons) + 1,
            run_number=self._run_number,
        )
        response = _to_message(result["response_json"])
        self.cost += result["cost_nanodollars"]
        self.input_tokens += result["usage_input_tokens"]
        self.output_tokens += result["usage_output_tokens"]
        self.finish_reasons.append(response.stop_reason)
        self.unresolved_attempts += result["unresolved_attempts"]
        self.exchanges.append(
            Exchange(
                # A copy, because the application may add to its messages later.
                request=copy.deepcopy(request),
                response=response,
                input_tokens=result["usage_input_tokens"],
                output_tokens=result["usage_output_tokens"],
                cost=result["cost_nanodollars"],
                cache_read_tokens=result["cache_read_tokens"] or 0,
                cache_write_5m_tokens=result["cache_write_5m_tokens"] or 0,
                cache_write_1h_tokens=result["cache_write_1h_tokens"] or 0,
            )
        )
        return response


def as_conversation_turn(response: Message) -> dict:
    """Prepare Claude's reply to be included in the next request."""
    return {"role": "assistant", "content": response.to_dict(mode="json")["content"]}


def prepare_request(request: dict) -> tuple[dict, str]:
    """Check a request and return it with its saved form.

    Raises ValueError if the spending guard cannot price it.
    """
    request_json = json.dumps(request, sort_keys=True, ensure_ascii=False)
    try:  # Half of a two-part character cannot be saved or sent.
        request_json.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("The request holds a lone surrogate character.") from None
    # Check and send exactly what is saved.
    request = json.loads(request_json)
    _check_request(request)
    return request, request_json


def _check_request(request: dict) -> None:
    """Reject anything the spending guard cannot price correctly."""
    unknown = set(request) - ALLOWED_SETTINGS
    if unknown:
        raise ValueError(f"Settings not allowed: {', '.join(sorted(unknown))}.")
    missing = {"model", "max_tokens", "messages"} - set(request)
    if missing:
        raise ValueError(f"Settings missing: {', '.join(sorted(missing))}.")
    cost_of(request["model"], 0, 0)  # Raises an error if the model has no price.
    max_tokens = request["max_tokens"]
    if type(max_tokens) is not int or not 1 <= max_tokens <= MAX_OUTPUT_TOKENS:
        raise ValueError(f"max_tokens must be a whole number from 1 to {MAX_OUTPUT_TOKENS}.")
    if any(tool.get("type", "custom") != "custom" for tool in request.get("tools", [])):
        raise ValueError("Anthropic's built-in tools are not allowed; some cost extra.")
    cache_lifetimes(request)  # Raises an error for any other kind of caching.
    if "thinking" in request:
        thinking = request["thinking"]
        if not (
            isinstance(thinking, dict)
            and thinking.get("type") == "adaptive"
            and set(thinking) <= {"type", "display"}
            and thinking.get("display", "omitted") in THINKING_DISPLAY
        ):
            # A fixed thinking budget is billed differently from what is reserved.
            raise ValueError('thinking is only allowed as {"type": "adaptive"}.')


def cache_lifetimes(value: object) -> set[str]:
    """Return how long each cache_control in a request keeps text: "5m" or "1h".

    What the model passes to a tool, and a tool's own description of its input,
    are data, so a name inside them is not an instruction to cache.
    """
    found = set()
    if isinstance(value, list):
        for part in value:
            found |= cache_lifetimes(part)
    elif isinstance(value, dict):
        for name, part in value.items():
            if name == "cache_control":
                if not (
                    isinstance(part, dict)
                    and part.get("type") == "ephemeral"
                    and set(part) <= {"type", "ttl"}
                    and part.get("ttl", "5m") in ("5m", "1h")
                ):
                    raise ValueError(
                        'cache_control is only allowed as {"type": "ephemeral"}, '
                        'with a ttl of "5m" or "1h".'
                    )
                found.add(part.get("ttl", "5m"))
            elif name != "input_schema" and not (name == "input" and value.get("type") == "tool_use"):
                found |= cache_lifetimes(part)
    return found


def cache_tokens(usage: anthropic.types.Usage) -> tuple[int, int, int]:
    """Return the tokens read from the cache, and written for 5 minutes and 1 hour."""
    split = usage.cache_creation
    if not isinstance(split, dict):
        split = None if split is None else split.to_dict()
    split = split or {}
    return (
        usage.cache_read_input_tokens or 0,
        split.get("ephemeral_5m_input_tokens") or 0,
        split.get("ephemeral_1h_input_tokens") or 0,
    )


def _pricing_problem(usage: anthropic.types.Usage, *, caching: bool) -> str | None:
    """Return a reason if the known prices do not apply to this response."""
    used = usage.cache_creation_input_tokens or usage.cache_read_input_tokens or usage.cache_creation
    if not caching:
        if usage.cache_creation_input_tokens or usage.cache_read_input_tokens:
            return "The response used prompt caching, which the request did not ask for."
    elif used:
        _, write_5m, write_1h = cache_tokens(usage)
        if write_5m + write_1h != (usage.cache_creation_input_tokens or 0):
            return "The response does not say for how long the cache was written."
    if usage.inference_geo not in (None, "", "global", "not_available"):
        return f"The response used region {usage.inference_geo!r}, which may cost more."
    if usage.speed not in (None, "standard") or usage.service_tier not in (None, "standard"):
        return "The response did not use standard speed and service."
    tools = usage.server_tool_use
    if tools and (tools.web_search_requests or tools.web_fetch_requests):
        return "The response used Anthropic's built-in tools, which may cost extra."
    return None


def _to_message(response_json: str) -> Message:
    return Message.construct(**json.loads(response_json))
