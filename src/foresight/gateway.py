"""A local server that passes an application's requests through the spending guard.

The application is connected by giving it an address such as
http://127.0.0.1:8700/run/<token> in place of the provider's. The token says
which job, version and run a request belongs to. Recorder checks, records and
sends every request, so this file never contacts the provider itself.
"""

import hashlib
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anthropic

from foresight.ledger import BudgetExceeded, Ledger
from foresight.prices import from_dollars
from foresight.recorder import (
    CostAboveReservation,
    PaidCallsDisabled,
    Recorder,
    UncertainCost,
    prepare_request,
)

MAX_BODY_BYTES = 32_000_000
FURTHER_ATTEMPTS = 2  # Of one request after a 5xx or an overload (529).
# Seconds after a request arrives within which it may still be sent. The
# applications stop waiting after 300.
MAX_HELD = 240
BLOCKED = "blocked by the spending limit"
# How live runs meet a busy or failing provider. The experiments used the same.
PAUSES = (10, 30, 60)  # Seconds before a rate limit (429) is tried again.
HOLD = 60  # Seconds every request is held after a 5xx or an overload (529).
STOP_AFTER = 3  # Jobs in a row failed by the provider or the account.
LIVE = {"pauses": PAUSES, "hold": HOLD, "stop_after": STOP_AFTER}

# Why a request was left without a complete answer from the provider.
SPENDING = "blocked"  # By the spending guard.
TEMPORARY = "temporary"  # A lost connection or a passing provider error.
INVALID = "invalid"  # The provider rejected the request as invalid or too long.
REFUSED = "refused"  # Foresight cannot price the request.
STOPPED = "stopped"  # Anything else that has to be put right before trying again.


@dataclass(frozen=True)
class RunReport:
    """What the gateway saw of one run."""

    requests: int  # All requests received, including refused and failed ones.
    keys: tuple[str, ...]  # The ledger keys of the answers, even if nobody waited for one.
    problem: str | None  # The first failure that no later retry made good.
    unanswered: frozenset[str] = frozenset()  # The kinds of those failures.
    late: bool = False  # An answer was still on its way when the application ended.
    over_limit: bool = False  # The job asked for more requests than it may.
    provider_seconds: float = 0.0  # Spent getting answers, waits included.
    held_seconds: float = 0.0  # Of that, waiting because of rate limits or outages.


@dataclass
class _Run:
    app: str
    version: str
    job_id: str
    run: int
    saved_only: bool = False  # Never pay for this run.
    received: int = 0
    active: int = 0  # Requests being handled right now.
    closed: bool = False
    keys: list = field(default_factory=list)
    taken: dict = field(default_factory=dict)  # Request -> occurrence numbers in use.
    failures: dict = field(default_factory=dict)  # Request -> (kind, why it last failed).
    max_output_tokens: int | None = None
    max_requests: int | None = None
    over_limit: bool = False
    provider_seconds: float = 0.0
    held_seconds: float = 0.0


class _Abandoned(Exception):
    """A held request was given up and not sent. The text says why."""


_ENDED = "the provider was unavailable until the application ended"
_TOO_LONG = "the provider was unavailable for longer than a request may be held"


class Gateway:
    """Serves requests on 127.0.0.1 while used as a context manager."""

    def __init__(
        self, recorder: Recorder, *, pauses: tuple = (), stop_after: int | None = None,
        hold: float | None = None, trials: int = 5, max_held: float = MAX_HELD,
    ):
        """pauses are the waits, in seconds, before a rate limit (429) is tried
        again. With hold, a 5xx or an overload (529) holds back all requests for
        that many seconds; then one is sent as a trial before the others follow,
        and after this many failed trials in a row paying stops. With
        stop_after, paying also stops once that many jobs in a row were refused
        as invalid, or failed by the account or the connection.
        """
        self._recorder = recorder
        self._pauses = pauses
        self._stop_after = stop_after
        self._hold, self._trials = hold, trials
        self._max_held = max_held
        self._streak: set = set()  # Jobs failed by the account or the connection.
        self._invalid: set = set()  # Jobs refused as invalid. Both since the last answer.
        self._outage = False
        self._held_until = 0.0
        self._trial_running = False
        self._failed_trials = 0
        self._runs: dict[str, _Run] = {}
        self._lock = threading.Condition()
        self._server = None
        # Why no more jobs should be started, if anything.
        self.halted: str | None = None
        self._stop_paying = False  # Set when costs can no longer be trusted.

    def __enter__(self) -> "Gateway":
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.gateway = self
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.05,))
        self._thread.start()
        return self

    def __exit__(self, *error) -> None:
        self._server.shutdown()
        self._thread.join()
        self._server.server_close()  # Waits for requests that are still being answered.

    def register(
        self, app: str, version: str, job_id: str, run: int, *, saved_only: bool = False,
        max_output_tokens: int | None = None, max_requests: int | None = None,
    ) -> str:
        """Return the address for one run of one job."""
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._runs[token] = _Run(
                app, version, job_id, run, saved_only,
                max_output_tokens=max_output_tokens, max_requests=max_requests,
            )
        return f"http://127.0.0.1:{self._server.server_port}/run/{token}"

    def close(self, url: str) -> RunReport:
        """Refuse further requests for a run, wait for current ones, and report."""
        token = url.rsplit("/", 1)[1]
        with self._lock:
            state = self._runs[token]
            state.closed = True
            late = state.active > 0
            self._lock.notify_all()  # A held request is given up.
            self._lock.wait_for(lambda: not state.active)
            failures = list(state.failures.values())
            # A spending block matters more than whatever failed first.
            failures.sort(key=lambda failure: failure[0] != SPENDING)
            return RunReport(
                state.received,
                tuple(state.keys),
                failures[0][1] if failures else None,
                frozenset(kind for kind, _ in failures),
                late,
                state.over_limit,
                round(state.provider_seconds, 3),
                round(state.held_seconds, 3),
            )

    def _begin(self, token: str) -> _Run | None:
        with self._lock:
            state = self._runs.get(token)
            if state is None or state.closed:
                return None
            state.received += 1
            state.active += 1
            return state

    def _end(self, state: _Run) -> None:
        with self._lock:
            state.active -= 1
            self._lock.notify_all()

    def _fail(self, state: _Run, request_id: str, kind: str, reason: str) -> None:
        with self._lock:
            state.failures[request_id] = (kind, reason)

    def _answer(self, state: _Run, body: bytes, beta: bool) -> tuple[int, bytes, dict]:
        """Return the status, body and extra headers for one request."""
        if state.max_requests is not None and state.received > state.max_requests:
            # Not a failure: every request that was sent on has its answer.
            state.over_limit = True
            return _error(400, "invalid_request_error",
                          f"Foresight: this job reached its limit of {state.max_requests} requests.")
        request_id = hashlib.sha256(body).hexdigest()  # For a body that cannot be read.
        try:
            if beta:
                raise ValueError("Beta features are not supported; their prices may differ.")
            request = json.loads(body)
            if not isinstance(request, dict):
                raise ValueError("The request must be a JSON object.")
            if request.get("stream") is False:
                del request["stream"]
            elif "stream" in request:
                raise ValueError("Streaming is not supported yet.")
            cap, asked = state.max_output_tokens, request.get("max_tokens")
            if cap is not None and type(asked) is int and asked > cap:
                request["max_tokens"] = cap  # Before it is saved or sent.
            request, request_json = prepare_request(request)
            # From here on, the same request written differently counts as the same.
            request_id = request_json
        except Exception as error:  # Anything unreadable cannot be priced.
            reason = f"Foresight refused the request: {error}"
            self._fail(state, request_id, REFUSED, reason)
            return _error(400, "invalid_request_error", reason)

        # The same request sent twice at once gets two numbers, and so two
        # answers. A failed one gives its number back, so that a retry, and a
        # later repeat of the whole run, find the same saved answers.
        with self._lock:
            taken = state.taken.setdefault(request_id, set())
            occurrence = 1
            while occurrence in taken:
                occurrence += 1
            taken.add(occurrence)
            step = sum(len(numbers) for numbers in state.taken.values())
        identity = json.dumps(
            ["gateway", state.app, state.version, state.job_id, state.run, occurrence, request_json]
        )
        key = hashlib.sha256(identity.encode()).hexdigest()

        answered = sent = False
        try:
            ledger = Ledger(self._recorder.ledger_path)
            try:
                # A saved answer needs no provider, so it is never held and says
                # nothing about whether the provider works again.
                saved = ledger.find_saved(key)
                sent = saved is None
                saved = saved or self._ask(state, lambda: self._recorder.using(
                    ledger, saved_only=self._stop_paying or state.saved_only
                ).answer(
                    request,
                    request_json,
                    request_key=key,
                    app_type=state.app,
                    app_version=state.version,
                    job_id=state.job_id,
                    step=step,
                    run_number=state.run,
                ))
            except CostAboveReservation as error:
                # The answer and its true cost were saved, but stop here.
                self._halt(str(error), stop_paying=True)
                saved = ledger.find_saved(key)
            finally:
                ledger.close()
            answered = True
        except _Abandoned as error:
            reason = str(error)
            self._fail(state, request_id, TEMPORARY, reason)
            return _error(502, "api_error", f"Foresight: {reason}")
        except BudgetExceeded as error:
            self._halt(f"{BLOCKED}: {error}")
            self._fail(state, request_id, SPENDING, f"{BLOCKED}: {error}")
            return _error(400, "invalid_request_error", f"Foresight: {BLOCKED}. {error}")
        except PaidCallsDisabled as error:
            reason = self.halted or "no saved answer, and paid calls are off"
            self._fail(state, request_id, STOPPED, reason)
            return _error(400, "invalid_request_error", f"Foresight: {reason}. {error}")
        except UncertainCost as error:
            self._halt(f"the cost of a reply is uncertain: {error}", stop_paying=True)
            self._fail(state, request_id, STOPPED, self.halted)
            return _error(400, "invalid_request_error", f"Foresight: {self.halted}")
        except anthropic.APIStatusError as error:
            # Passed on as the provider sent it.
            reason = f"the provider answered HTTP {error.status_code}"
            self._fail(state, request_id, _kind_of(error), reason)
            kind = _kind_of(error)
            if kind == INVALID:
                self._count_failure(self._invalid, state, "rejected as invalid", reason)
            # Outages are stopped by their own rule, the trials.
            elif kind == STOPPED or (kind == TEMPORARY and not self._is_outage(error)):
                self._count_failure(self._streak, state, "failed", reason)
            content = error.response.content
            if not content:
                content = json.dumps(error.body).encode() if error.body else b""
            retry_after = error.response.headers.get("retry-after")
            headers = {"retry-after": retry_after} if retry_after else {}
            return error.status_code, content, headers
        except anthropic.APIConnectionError as error:
            reason = f"the connection to the provider failed ({type(error).__name__})"
            self._fail(state, request_id, TEMPORARY, reason)
            self._count_failure(self._streak, state, "failed", reason)
            return _error(502, "api_error", f"Foresight: {reason}")
        except Exception as error:
            # For example, a paid answer could not be saved. Pay for nothing more.
            reason = f"the gateway failed ({type(error).__name__}: {error})"
            self._halt(reason, stop_paying=True)
            self._fail(state, request_id, STOPPED, reason)
            return _error(500, "api_error", f"Foresight: {reason}")
        finally:
            if not answered:
                with self._lock:
                    state.taken[request_id].discard(occurrence)

        with self._lock:
            if sent:  # A real reply from the provider.
                self._streak.clear()
                self._invalid.clear()
            state.keys.append(key)
            state.failures.pop(request_id, None)
        return 200, saved["response_json"].encode(), {}

    def _ask(self, state: _Run, answer):
        """Get one answer, waiting and trying again as rate limits and outages require."""
        started = time.monotonic()
        pauses, further = iter(self._pauses), FURTHER_ATTEMPTS
        try:
            deadline = started + self._max_held
            while True:
                trial = self._admit(state, deadline)
                try:
                    saved = answer()
                except anthropic.APIStatusError as error:
                    if self._is_outage(error):
                        self._failed(trial)
                        if further and not self._stop_paying:
                            further -= 1
                            continue
                        raise
                    self._trial_over(trial, recovered=error.status_code != 429)
                    if error.status_code == 429 and self._pause(
                        state, error, next(pauses, None), deadline
                    ):
                        continue
                    raise
                except anthropic.APIConnectionError:
                    if trial:
                        self._failed(trial)
                    raise
                except BaseException:
                    self._trial_over(trial, recovered=False)
                    raise
                self._trial_over(trial, recovered=True)
                return saved
        finally:
            with self._lock:
                state.provider_seconds += time.monotonic() - started

    def _is_outage(self, error: anthropic.APIStatusError) -> bool:
        return self._hold is not None and error.status_code >= 500

    def _admit(self, state: _Run, deadline: float) -> bool:
        """Wait while requests are held back. Say whether this one is the trial."""
        started = time.monotonic()
        with self._lock:
            try:
                while self._outage and not self._stop_paying:
                    if state.closed:
                        raise _Abandoned(_ENDED)
                    if time.monotonic() >= deadline:
                        raise _Abandoned(_TOO_LONG)
                    left = self._held_until - time.monotonic()
                    if not self._trial_running and left <= 0:
                        self._trial_running = True
                        return True
                    until = deadline - time.monotonic()
                    self._lock.wait(until if self._trial_running else min(left, until))
                if time.monotonic() >= deadline:
                    raise _Abandoned(_TOO_LONG)
                return False
            finally:
                state.held_seconds += time.monotonic() - started

    def _failed(self, trial: bool) -> None:
        """Hold back all requests after an outage."""
        with self._lock:
            self._outage = True
            self._held_until = time.monotonic() + self._hold
            if trial:
                self._trial_running = False
                self._failed_trials += 1
            stop = self._failed_trials >= self._trials
            self._lock.notify_all()
        if stop:
            self.stop_paying(
                f"the provider stayed unavailable: {self._failed_trials} trials in a row failed"
            )

    def _trial_over(self, trial: bool, *, recovered: bool) -> None:
        if not trial:
            return
        with self._lock:
            self._trial_running = False
            if recovered:
                self._outage, self._failed_trials = False, 0
            self._lock.notify_all()

    def _pause(
        self, state: _Run, error: anthropic.APIStatusError, pause: float | None, deadline: float
    ) -> bool:
        """Wait after a rate limit. Say whether to try again."""
        if pause is None:
            return False
        try:  # The provider may ask for a longer wait.
            asked = float(error.response.headers.get("retry-after"))
        except (TypeError, ValueError):
            asked = 0
        started = time.monotonic()
        until = started + max(pause, min(asked, 120))
        if until >= deadline:
            return False  # The refusal is passed on instead.
        with self._lock:
            while not self._stop_paying and not state.closed and time.monotonic() < until:
                self._lock.wait(until - time.monotonic())
            state.held_seconds += time.monotonic() - started
            if state.closed:
                raise _Abandoned(_ENDED)
            return not self._stop_paying

    def _count_failure(self, jobs: set, state: _Run, what: str, reason: str) -> None:
        if self._stop_after is None:
            return
        with self._lock:
            jobs.add((state.app, state.version, state.job_id, state.run))
            stop = len(jobs) >= self._stop_after
        if stop:
            verb = "failed" if what == "failed" else f"were {what}"
            self.stop_paying(f"{len(jobs)} jobs in a row {verb}: {reason}")

    def stop_paying(self, reason: str) -> None:
        """Answer only from saved answers from now on."""
        self._halt(reason, stop_paying=True)

    def _halt(self, reason: str, *, stop_paying: bool = False) -> None:
        with self._lock:
            self.halted = self.halted or reason
            self._stop_paying = self._stop_paying or stop_paying
            self._lock.notify_all()


def blocked_request(stopped: str | None) -> tuple[bool, int | None] | None:
    """Read from why a run stopped whether the spending limit stopped it.

    Returns None if it did not. Otherwise whether it was the limit of the whole
    database, and the most that the refused request could cost, if that is said.
    """
    if not (stopped or "").startswith(BLOCKED):
        return None
    amount = re.search(r"could cost up to \$([0-9]+\.[0-9]+)\.", stopped)
    return "by the total limit of " in stopped, from_dollars(amount[1]) if amount else None


def _kind_of(error: anthropic.APIStatusError) -> str:
    status = error.status_code
    if status in (408, 409, 429) or status >= 500:
        return TEMPORARY
    # An empty account is also answered with 400, but the request is not at fault.
    if status in (400, 413) and "credit balance" not in str(error.body).lower():
        return INVALID
    return STOPPED  # For example, a wrong key.


def _error(status: int, kind: str, message: str) -> tuple[int, bytes, dict]:
    """Return an error in the provider's format."""
    body = {"type": "error", "error": {"type": kind, "message": message}}
    return status, json.dumps(body).encode(), {}


class _Server(ThreadingHTTPServer):
    daemon_threads = False  # So that closing waits for requests in progress.
    gateway: Gateway


class _Handler(BaseHTTPRequestHandler):
    timeout = 60  # Seconds to wait for a client that stops sending.

    def log_message(self, *args) -> None:
        pass  # The default prints every address, and addresses hold tokens.

    def do_GET(self) -> None:
        # Unread data would reset the connection before the answer arrives.
        length = self.headers.get("content-length", "")
        if length.isdigit() and int(length) <= MAX_BODY_BYTES:
            self.rfile.read(int(length))
        self._reply(*_error(404, "not_found_error", "Foresight: unknown address."))

    def do_POST(self) -> None:
        path, _, query = self.path.partition("?")
        parts = path.split("/")  # "", "run", token, "v1", "messages"
        state = None
        if len(parts) == 5 and parts[1] == "run" and parts[3:] == ["v1", "messages"]:
            state = self.server.gateway._begin(parts[2])
        if state is None:
            self.do_GET()
            return
        try:
            length = self.headers.get("content-length", "")
            if not length.isdigit() or int(length) > MAX_BODY_BYTES:
                reason = "Foresight refused the request: its length is missing or too large."
                self.server.gateway._fail(state, reason, REFUSED, reason)
                self._reply(*_error(400, "invalid_request_error", reason))
                return
            body = self.rfile.read(int(length))
            beta = bool(query) or "anthropic-beta" in self.headers
            self._reply(*self.server.gateway._answer(state, body, beta))
        finally:
            self.server.gateway._end(state)

    def _reply(self, status: int, body: bytes, headers: dict) -> None:
        try:
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # The application stopped waiting. The answer is already saved.
