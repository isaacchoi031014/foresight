"""A stand-in for the provider, so that everything can be tried at no cost.

It has the parts of the Anthropic client that Recorder uses. The same request
always gets the same answer. Its costs are not real.
"""

import hashlib
import json
import re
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


class ToolCallingClaude(SimulatedClaude):
    """Calls the tools that a request offers, so that a rehearsal of an agent goes further.

    Each conversation uses every offered tool once, in a random order that depends only on
    its first message, and then starts again. The arguments are made from the tool's schema
    and the longest of the first words of the first message, because a search for many words
    can find nothing. Nothing in it depends on the application. Only for
    tools that are safe to call with meaningless arguments.
    """

    def __init__(
        self, *, turns: int = 12, order: int = 0, output_tokens: int = 200,
        reply: str | None = None,
    ):  # fmt: skip
        super().__init__(output_tokens=output_tokens, reply=reply)
        self.turns = turns
        self.seed = f" order {order}" if order else ""  # Another random order of the tools.

    def create(self, **request) -> Message:
        message = super().create(**request)
        turn = sum(m["role"] == "assistant" for m in request["messages"])
        tools = request.get("tools")
        if not tools or turn >= self.turns:
            return message
        words = re.findall(r"[A-Za-z0-9]+", _text(request["messages"][0]["content"]))
        cycle, place = divmod(turn, len(tools))
        order = sorted(
            tools,
            key=lambda tool: hashlib.sha256(
                f"{' '.join(words)} {cycle} {tool['name']}{self.seed}".encode()
            ).hexdigest(),
        )
        schema = order[place].get("input_schema", {})
        values = {
            name: _value(schema.get("properties", {}).get(name, {}), max(words[:20], key=len, default="text"))
            for name in schema.get("required", [])
        }
        call = {"type": "tool_use", "id": f"toolu_sim_{turn}", "name": order[place]["name"],
                "input": values}  # fmt: skip
        return message.model_copy(
            update={"content": Message.construct(content=[call]).content, "stop_reason": "tool_use"}
        )


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    return " ".join(block.get("text", "") for block in content if block.get("type") == "text")


def _value(schema: dict, text: str) -> object:
    """Make a value that a tool's schema allows, for the common simple types."""
    if schema.get("enum"):
        return schema["enum"][0]
    kinds = []
    for one in (schema, *schema.get("anyOf", [])):
        kind = one.get("type")
        kinds += kind if isinstance(kind, list) else [kind]
    if "null" in kinds:
        return None
    simple = {"integer": 1, "number": 1, "boolean": False, "array": [], "object": {}}
    return next((simple[kind] for kind in kinds if kind in simple), text)
