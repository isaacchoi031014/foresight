"""Sends requests to Claude through the spending guard and saves every result.

This is the only file that may send paid requests.
"""

import copy
import hashlib
import json
import sqlite3
from dataclasses import dataclass

import anthropic
from anthropic.types import Message

from foresight.ledger import DEFAULT_PATH, Ledger
from foresight.prices import cost_of, format_dollars, from_dollars

# Only these settings are allowed. Others, such as fast mode, change the price.
ALLOWED_SETTINGS = {"model", "max_tokens", "messages", "system", "tools", "output_config"}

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
    def allows_paid_calls(self) -> bool:
        return self._client is not None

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
        request_json = json.dumps(request, sort_keys=True, ensure_ascii=False)
        # Check and send exactly what is saved.
        request = json.loads(request_json)
        _check_request(request)
        # app_version is left out, so that versions share identical requests.
        identity = json.dumps([app_type, job_id, run_number, step, request_json])
        request_key = hashlib.sha256(identity.encode()).hexdigest()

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
        """Estimate the most a request could cost, including a safety margin."""
        # Counting tokens is free, but the count is only an estimate.
        countable = {k: v for k, v in request.items() if k != "max_tokens"}
        counted = self._client.messages.count_tokens(**countable).input_tokens
        input_tokens = counted + counted // 10 + 200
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
        problem = _pricing_problem(response.usage)
        if problem:
            self._ledger.mark_uncertain(row_id, problem, response_json)
            raise UncertainCost(problem)
        usage = response.usage
        cost = cost_of(request["model"], usage.input_tokens, usage.output_tokens)
        self._ledger.mark_completed(
            row_id,
            cost=cost,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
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
            )
        )
        return response


def as_conversation_turn(response: Message) -> dict:
    """Prepare Claude's reply to be included in the next request."""
    return {"role": "assistant", "content": response.to_dict(mode="json")["content"]}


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
    if _contains_key(request, "cache_control"):
        raise ValueError("Prompt caching must stay off during the experiment.")


def _contains_key(value: object, key: str) -> bool:
    if isinstance(value, dict):
        return key in value or any(_contains_key(v, key) for v in value.values())
    if isinstance(value, list):
        return any(_contains_key(v, key) for v in value)
    return False


def _pricing_problem(usage: anthropic.types.Usage) -> str | None:
    """Return a reason if standard prices do not apply to this response."""
    if usage.cache_creation_input_tokens or usage.cache_read_input_tokens:
        return "The response used prompt caching, which has different prices."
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
