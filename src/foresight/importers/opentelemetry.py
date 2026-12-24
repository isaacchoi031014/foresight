"""Reads OpenTelemetry spans that follow the "GenAI" naming rules into a trace.

OpenTelemetry is a common standard for recording what a program did. A "span" is
the record of one step. Each span here is a dictionary like this:

    {"span_id": "b2", "parent_span_id": "a1", "start_time": 1700000000,
     "status_code": "OK",
     "attributes": {"gen_ai.request.model": "...",
                    "gen_ai.usage.input_tokens": 120,
                    "gen_ai.usage.output_tokens": 30}}

The status may also be written as "status": {"code": "ERROR"}.

All the spans given at once must belong to one run of one job. This is not
checked.
"""

from dataclasses import dataclass

from foresight.trace import Call, Trace

INPUT = "gen_ai.usage.input_tokens"
OUTPUT = "gen_ai.usage.output_tokens"
REQUEST_MODEL = "gen_ai.request.model"
RESPONSE_MODEL = "gen_ai.response.model"
OPERATION = "gen_ai.operation.name"

# Operations that are one request to a model.
MODEL_OPERATIONS = ("chat", "text_completion", "generate_content", "embeddings")

# Operations that surround requests. Their token counts, if any, are usually the
# sum of the requests inside them, so counting them too would count twice.
WRAPPER_OPERATIONS = ("create_agent", "invoke_agent", "invoke_workflow", "execute_tool")


@dataclass(frozen=True)
class Problem:
    """A span that should be in the trace but could not be used."""

    span_id: str
    reason: str
    failed: bool  # The span's status says that the step failed.


@dataclass(frozen=True)
class SpanImport:
    trace: Trace
    problems: tuple[Problem, ...]  # If not empty, the trace is probably missing cost.


def read_spans(
    spans: list[dict],
    *,
    app: str,
    version: str,
    job_id: str,
    run: int = 1,
    ended_early: str | None = None,
) -> SpanImport:
    """Return the trace of the spans of one run, and the calls that could not be used.

    Spans that are not requests to a model are skipped. A failed request that
    has token counts is kept, because it may have been charged. A request that
    did not fail but reports zero input tokens counts as having no token count. A request
    recorded inside another request raises an error: it may be the same request
    recorded twice, or the outer span may be a total.
    """
    ids = [span["span_id"] for span in spans]
    if len(ids) != len(set(ids)):
        raise ValueError("The same span_id appears twice.")

    requests = [span for span in spans if is_model_request(span)]
    _check_not_nested(spans, requests)
    problems = [
        Problem(span["span_id"], reason, failed(span))
        for span in requests
        if (reason := _what_is_missing(span))
    ]
    problems += _unexplained_wrappers(spans, requests)

    usable = [span for span in requests if not _what_is_missing(span)]
    for span in usable:
        if span.get("start_time") is None:
            raise ValueError(f"Span {span['span_id']!r} has no start_time.")
    usable.sort(key=lambda span: span["start_time"])

    calls = tuple(
        Call(
            # The response names the exact model that answered, so it comes first.
            model=span["attributes"].get(RESPONSE_MODEL) or span["attributes"][REQUEST_MODEL],
            input_tokens=span["attributes"][INPUT],
            output_tokens=span["attributes"].get(OUTPUT, 0),
            order=order,
            call_id=span["span_id"],
            parent_id=span.get("parent_span_id"),
        )
        for order, span in enumerate(usable, start=1)
    )
    return SpanImport(Trace(app, version, job_id, run, calls, ended_early), tuple(problems))


def is_model_request(span: dict) -> bool:
    """Say whether a span is one request to a model."""
    attributes = span.get("attributes", {})
    operation = attributes.get(OPERATION)
    if operation in WRAPPER_OPERATIONS:
        return False
    if operation in MODEL_OPERATIONS:
        return True
    # No known operation name: a model name or token counts show a request.
    return any(name in attributes for name in (INPUT, OUTPUT, REQUEST_MODEL, RESPONSE_MODEL))


def _what_is_missing(span: dict) -> str | None:
    """Return why a request cannot be priced, or None if it can."""
    attributes = span.get("attributes", {})
    # Embeddings (text turned into numbers) have no output tokens.
    needed = (INPUT,) if attributes.get(OPERATION) == "embeddings" else (INPUT, OUTPUT)
    if any(attributes.get(name) is None for name in needed):
        return "no token usage"
    # A request that worked must have read something, so zero is a missing count.
    if attributes[INPUT] == 0 and not failed(span):
        return "no token usage"
    if not (attributes.get(RESPONSE_MODEL) or attributes.get(REQUEST_MODEL)):
        return "no model name"
    return None


def _check_not_nested(spans: list[dict], requests: list[dict]) -> None:
    """Raise an error if a request is inside another request, to avoid counting twice."""
    parents = {span["span_id"]: span.get("parent_span_id") for span in spans}
    request_ids = {span["span_id"] for span in requests}
    for request in requests:
        for above in _above(request["span_id"], parents):
            if above in request_ids:
                raise ValueError(
                    f"Request span {request['span_id']!r} is inside request span {above!r}, "
                    "so its tokens may be counted twice."
                )


def _above(span_id: str, parents: dict[str, str | None]) -> list[str]:
    """Return the ids of the spans around a span, nearest first."""
    found = []
    above = parents.get(span_id)
    while above is not None and above not in found:
        found.append(above)
        above = parents.get(above)
    return found


def _unexplained_wrappers(spans: list[dict], requests: list[dict]) -> list[Problem]:
    """Report wrapping spans that count more tokens than the requests inside them.

    A smaller total is accepted, because some tools record only the last request.
    """
    parents = {span["span_id"]: span.get("parent_span_id") for span in spans}
    inside: dict[str, list[dict]] = {}
    for request in requests:
        for above in _above(request["span_id"], parents):
            inside.setdefault(above, []).append(request["attributes"])

    problems = []
    for span in spans:
        attributes = span.get("attributes", {})
        if attributes.get(OPERATION) not in WRAPPER_OPERATIONS:
            continue
        if any(
            (attributes.get(name) or 0)
            > sum(request.get(name) or 0 for request in inside.get(span["span_id"], []))
            for name in (INPUT, OUTPUT)
        ):
            reason = "counts more tokens than the requests recorded inside it"
            problems.append(Problem(span["span_id"], reason, failed(span)))
    return problems


def failed(span: dict) -> bool:
    """Say whether a span's status says that the step failed."""
    code = span.get("status_code") or (span.get("status") or {}).get("code")
    # Exporters write an error as "ERROR", "STATUS_CODE_ERROR" or the number 2.
    return code in ("ERROR", "STATUS_CODE_ERROR", 2)
