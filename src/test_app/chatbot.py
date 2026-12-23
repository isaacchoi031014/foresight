"""The chatbot application: a customer-support conversation about a shop's policy.

The customer is played by AI only once, while talking to the original bot. Every
version of the bot is then given those same customer messages.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from anthropic.types import Message

from foresight.recorder import JobRun, Recorder
from test_app.common import add_check, build_request, text_of
from test_app.versions import VERSIONS, Version

APP_TYPE = "chatbot"
# The customer's requests are recorded under their own name, apart from the bot's.
CUSTOMER_APP_TYPE = "chatbot_customer"

JOBS_FILE = Path(__file__).parent / "jobs" / "chatbot.json"
POLICY_FILE = Path(__file__).parent / "jobs" / "chatbot_policy.txt"

# The shop's policy and then the version's answer style follow these sentences.
TASK = "You are the shop's support assistant. Use only the shop's policy below."

CHECK_PROMPT = (
    "Check your reply against the policy. Correct any mistakes, "
    "then give only the final reply to the customer."
)

CUSTOMER_MODEL = "claude-sonnet-5-5"
CUSTOMER_SYSTEM = (
    "You are playing a customer who is chatting with a shop's support assistant. "
    "Your situation: {situation}\n\n"
    "Reply only with your next message to the assistant. Stay in character, keep it short "
    "and natural, and reveal details only when they are relevant. If your problem is solved, "
    "ask a related question that fits your situation."
)

# The note on a job whose conversation did not get all of its turns.
INCOMPLETE = "conversation incomplete"


@dataclass(frozen=True)
class Job:
    job_id: str
    situation: str
    opening: str  # The customer's first message.
    turns: int  # How many messages the customer sends in total.


def load_jobs() -> list[Job]:
    """Return all chatbot jobs, in file order."""
    return [Job(**item) for item in json.loads(JOBS_FILE.read_text(encoding="utf-8"))]


def describe(job: Job, transcript: str) -> str:
    """Show the customer's situation and the whole conversation."""
    return f"Situation: {job.situation}\n{transcript}"


def customer_messages(job: Job, recorder: Recorder) -> list[str]:
    """Return all the customer's messages for a job.

    They come from a conversation with the original bot. After the first time,
    the saved answers are used, so this costs nothing and returns the same
    messages. The list is short if that conversation could not be completed.
    """
    messages, _ = _record(job, recorder)
    return messages


def run(
    job: Job, *, version: Version, recorder: Recorder, run_number: int = 1
) -> tuple[str, JobRun]:
    """Send the customer's messages to the bot. Return the conversation and its cost.

    The cost covers the bot only, not the AI customer.

    Drift: the customer's messages were replies to the original bot, so they
    may not fit another bot's replies. As a rough sign only, this counts the
    replies where one of the two bots asked a question (has a "?") and the
    other did not. The last reply is left out, as no message answers it.
    """
    messages, original_replies = _record(job, recorder)
    job_run = recorder.start_job(
        app_type=APP_TYPE, app_version=version.name, job_id=job.job_id, run_number=run_number
    )
    history = []
    replies = []
    lines = []
    for message in messages:
        response = _bot_reply(job_run, version, history, message)
        reply = text_of(response)
        lines += [f"Customer: {message}", f"Assistant: {reply}"]
        if not _is_complete(response):
            break
        history += _turn(message, reply)
        replies.append(reply)

    compared = list(zip(original_replies[: len(messages) - 1], replies))
    drifted = sum(("?" in before) != ("?" in after) for before, after in compared)
    if drifted:
        job_run.notes.append(f"possible drift in {drifted} of {len(compared)} replies")
    if len(replies) < job.turns:
        job_run.notes.append(INCOMPLETE)
    return "\n".join(lines), job_run


def _record(job: Job, recorder: Recorder) -> tuple[list[str], list[str]]:
    """Hold the conversation between the AI customer and the original bot.

    Return the customer's messages and the bot's replies. The bot's reply to the
    last message is not needed here, so run() is the one that asks for it.
    """
    original = VERSIONS["original"]
    # Always run number 1, so that repeated runs get the same customer messages.
    # The bot's requests match those of run(), so they are only paid for once.
    bot = recorder.start_job(app_type=APP_TYPE, app_version=original.name, job_id=job.job_id)
    customer = recorder.start_job(
        app_type=CUSTOMER_APP_TYPE, app_version=original.name, job_id=job.job_id
    )
    messages = [job.opening]
    history = []
    replies = []
    while len(messages) < job.turns:
        response = _bot_reply(bot, original, history, messages[-1])
        if not _is_complete(response):
            break
        replies.append(text_of(response))
        history += _turn(messages[-1], replies[-1])
        response = customer.send(_customer_request(job, history))
        if not _is_complete(response):
            break
        messages.append(text_of(response))
    return messages, replies


def _bot_reply(job_run: JobRun, version: Version, history: list[dict], message: str) -> Message:
    """Send the conversation so far to the bot. Return its final response."""
    policy = POLICY_FILE.read_text(encoding="utf-8").strip()
    task = f"{TASK}\n\n<policy>\n{policy}\n</policy>"
    request = build_request(task, version, message)
    request["messages"] = [*history, *request["messages"]]
    response = job_run.send(request)
    # An empty reply cannot be sent back to be checked.
    if not _is_complete(response):
        return response
    return add_check(job_run, request, response, version=version, check_prompt=CHECK_PROMPT)


def _turn(message: str, reply: str) -> list[dict]:
    """Return one exchange, ready to be part of later requests."""
    # The bot's turn is plain text, not as_conversation_turn(), in every version.
    # This keeps thinking blocks out of later turns, so that they never depend
    # on a history that has changed. After a check, only the final text is here.
    return [{"role": "user", "content": message}, {"role": "assistant", "content": reply}]


def _customer_request(job: Job, history: list[dict]) -> dict:
    """Ask the AI customer for its next message."""
    names = {"user": "Customer", "assistant": "Assistant"}
    transcript = "\n\n".join(f"{names[turn['role']]}: {turn['content']}" for turn in history)
    return {
        "model": CUSTOMER_MODEL,
        "max_tokens": 1000,
        "output_config": {"effort": "low"},
        "system": CUSTOMER_SYSTEM.format(situation=job.situation),
        "messages": [
            {
                "role": "user",
                "content": f"<transcript>\n{transcript}\n</transcript>\n\nWrite your next message.",
            }
        ],
    }


def _is_complete(response: Message) -> bool:
    """Say whether a reply finished normally and has text, so the talk can go on."""
    # The API rejects an empty turn.
    return response.stop_reason == "end_turn" and bool(text_of(response).strip())
