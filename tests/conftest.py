"""Shared test tools. No test contacts Claude or costs money."""

from types import SimpleNamespace

import pytest
from anthropic.types import Message

from foresight.ledger import Ledger


class FakeClaude:
    """Stands in for the Anthropic client and returns simulated replies."""

    def __init__(self):
        self.messages = self
        self.max_retries = None
        self.counted_tokens = 100
        self.usage = {"input_tokens": 100, "output_tokens": 50}
        self.error = None
        self.requests_sent = 0
        self.last_request = None
        # Changes to the next replies, one dict per reply, used in order.
        self.next_replies = []
        self.stop_reason = "end_turn"
        self.content = [
            {"type": "thinking", "thinking": "", "signature": "abc"},
            {"type": "text", "text": "Reply"},
        ]

    def with_options(self, *, max_retries):
        self.max_retries = max_retries
        return self

    def count_tokens(self, **request):
        assert "max_tokens" not in request
        return SimpleNamespace(input_tokens=self.counted_tokens)

    def create(self, **request):
        self.requests_sent += 1
        self.last_request = request
        if self.error:
            raise self.error
        reply = {
            "id": f"msg_{self.requests_sent}",
            "type": "message",
            "role": "assistant",
            "model": request["model"],
            "content": self.content,
            "stop_reason": self.stop_reason,
            "stop_sequence": None,
            "usage": self.usage,
        }
        if self.next_replies:
            reply |= self.next_replies.pop(0)
        return Message.construct(**reply)


@pytest.fixture
def claude():
    return FakeClaude()


@pytest.fixture
def ledger(tmp_path):
    ledger = Ledger(tmp_path / "test.db")
    yield ledger
    ledger.close()
