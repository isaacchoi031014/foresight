"""Shared test tools. No test contacts Claude or costs money."""

from types import SimpleNamespace

import pytest
from anthropic.types import Message

import test_app.__main__ as command_line
from foresight.ledger import Ledger
from foresight.recorder import Recorder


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
        self.requests = []  # Every request sent, in order.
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
        self.requests.append(request)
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


def paid_recorder(ledger, claude):
    return Recorder(
        ledger, experiment="test", allow_paid_calls=True, approved_dollars=1, client=claude
    )


def run_command(ledger, claude, *extra, version="original", paid=True, dollars="1"):
    argv = ["--version", version, "--experiment", "test", *extra]
    if paid:
        argv += ["--paid", "--approved-dollars", dollars]
    return command_line.main(argv, ledger=ledger, client=claude)


@pytest.fixture(autouse=True)
def outside_github_actions(monkeypatch):
    """The suite also runs in GitHub Actions. A test that needs the variable sets it."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture
def claude():
    return FakeClaude()


@pytest.fixture
def ledger(tmp_path):
    ledger = Ledger(tmp_path / "test.db")
    yield ledger
    ledger.close()
