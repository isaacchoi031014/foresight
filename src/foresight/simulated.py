"""A stand-in for the provider, so that everything can be tried at no cost.

It has the parts of the Anthropic client that Recorder uses. The same request
always gets the same answer. Its costs are not real.
"""

import hashlib
import json
import threading
from types import SimpleNamespace

from anthropic.types import Message


class SimulatedClaude:
    def __init__(self, *, output_tokens: int = 200, reply: str | None = None):
        """output_tokens sets the typical length of answers, and reply their text."""
        self.messages = self
        self.output_tokens = output_tokens
        self.reply = reply
        self.errors: list[BaseException] = []  # Raised by the next requests, in order.
        self.requests: list[dict] = []
        # A function of the request that returns extra usage fields, such as cache use.
        self.usage = lambda request: {}
        self._lock = threading.Lock()

    def with_options(self, *, max_retries: int) -> "SimulatedClaude":
        return self

    def count_tokens(self, **request) -> SimpleNamespace:
        request.pop("max_tokens", None)
        return SimpleNamespace(input_tokens=len(json.dumps(request, sort_keys=True)) // 4 + 1)

    def create(self, **request) -> Message:
        with self._lock:
            self.requests.append(request)
            error = self.errors.pop(0) if self.errors else None
        if error:
            raise error
        digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        input_tokens = self.count_tokens(**request).input_tokens
        # Between half and one and a half times the typical length.
        length = self.output_tokens // 2 + int(digest[:8], 16) % (self.output_tokens + 1)
        stop = "end_turn" if length <= request["max_tokens"] else "max_tokens"
        length = max(1, min(length, request["max_tokens"]))
        text = self.reply if self.reply is not None else "word " * length
        return Message.construct(
            id=f"msg_sim_{digest[:20]}",
            type="message",
            role="assistant",
            model=request["model"],
            content=[{"type": "text", "text": text}],
            stop_reason=stop,
            stop_sequence=None,
            usage={"input_tokens": input_tokens, "output_tokens": length} | self.usage(request),
        )
