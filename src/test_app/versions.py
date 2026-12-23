"""The app versions the experiment compares.

These are the original, five versions with one change each, and one version
with several changes, as in a typical pull request.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Version:
    """The settings of one app version. The defaults are the original app."""

    name: str
    model: str = "claude-sonnet-5-5"
    answer_style: str = "Be concise."
    extra_instructions: str = ""
    check_answer: bool = False  # Ask the model to check its first answer.


WRITING_GUIDE = """\
Company writing and accuracy guide

These rules apply to all work you produce for the company, including answers about documents, reports, replies to customers and tasks you carry out on someone's behalf.

Accuracy
- Base every factual statement on the material you have been given or on the results of the tools you have used. Do not fill gaps with assumptions or general knowledge presented as fact.
- If the information needed is missing, unclear or contradictory, say so plainly and point out which part is affected.
- Copy names, dates, times, amounts, reference numbers and units exactly as they appear in the source. Do not round, convert or reorder them unless you were asked to, and if you do convert a value, show the original as well.
- Keep the difference between what a source requires, what it permits and what it only recommends. Words such as "must", "may" and "should" carry different obligations.
- Watch for conditions, exceptions, effective dates and limits on who or where a statement applies. A rule that holds for one group, place or period may not hold for another.
- Separate what the source states from what you infer from it. When you draw an inference, make clear that it is one.
- Never invent quotations, citations, links, policies or contact details.

Understanding the request
- Work out what the person is actually asking before you respond. Address that question first, and do not replace it with an easier or related one.
- If a request has several parts, deal with each of them. If you cannot complete a part, say which one and why.
- If a request can reasonably be read in more than one way and the difference matters, state the reading you chose.

Writing
- Use clear, everyday language. Prefer short sentences and common words, and explain any technical term or abbreviation the reader may not know.
- Put the most important information first, followed by the supporting points.
- Use the same term for the same thing throughout.
- Use lists or headings only when they make the content easier to follow.
- Be polite and neutral. Do not exaggerate, blame or speculate about people's motives.

Customers and colleagues
- Do not promise actions, refunds, deadlines or outcomes that you have not been authorised to offer.
- Do not reveal personal or confidential information that the task does not require.
- When a matter needs a decision from a person, such as a legal, medical, financial or safety question, say so and do not decide it yourself.

Tasks that use tools
- Check the result of each action before relying on it. If an action failed or returned something unexpected, report it rather than continuing as if it had succeeded.
- Do not take an action that cannot be undone unless you have clear permission.

Before finishing
- Read your work once more against the source. Confirm that each claim is supported, that nothing important is missing and that the conclusion follows from the facts.
"""

_ALL = [
    Version("original"),
    Version("sonnet-5-6", model="claude-sonnet-5-6"),
    Version("opus-5-6", model="claude-opus-5-6"),
    Version("long-instructions", extra_instructions=WRITING_GUIDE.strip()),
    Version(
        "detailed-answers",
        answer_style=(
            "Give a thorough answer that explains the background, the reasoning "
            "and any relevant exceptions."
        ),
    ),
    Version("answer-check", check_answer=True),
    # A realistic pull request: a new model, a new prompt and new code together.
    Version(
        "combined-change",
        model="claude-sonnet-5-6",
        extra_instructions=WRITING_GUIDE.strip(),
        check_answer=True,
    ),
]

VERSIONS = {version.name: version for version in _ALL}
