"""The AI's judgment about groups of jobs, with simulated answers. No paid requests."""

import json

import pytest

from foresight import impact_analysis
from foresight.code_impact import Change
from foresight.impact_analysis import affected_jobs, analyse, build_request, read_answer
from foresight.ledger import BudgetExceeded, Ledger
from foresight.recorder import Recorder
from foresight.simulated import SimulatedClaude

GROUPS = [["d1"], ["r1", "r2"]]
PATHS = {
    "d1": frozenset({("a.py", "run"), ("d.py", "describe")}),
    "r1": frozenset({("a.py", "run"), ("r.py", "review")}),
    "r2": frozenset({("a.py", "run"), ("r.py", "review")}),
}
CHANGE = Change("the changed code", frozenset({("r.py", "review")}), frozenset(), frozenset(),
                False, False, False, 100, 1)  # fmt: skip


def entry(group, effect="none", **other):
    return {"group": group, "effect": effect, "direction": "none", "new_requests": False,
            "reason": "Because."} | other  # fmt: skip


def answer(*entries):
    return json.dumps({"summary": "A change.", "groups": list(entries)})


GOOD = answer(entry(2, "certain", direction="higher", new_requests=True), entry(1))


def request():
    inputs = {job: f"input of {job}" for job in PATHS}
    return build_request(CHANGE, GROUPS, PATHS, inputs, dict.fromkeys(PATHS, 1))


def ask(tmp_path, reply, *, dollars="0.50", tokens=20):
    client = SimulatedClaude(reply=reply, output_tokens=tokens)
    ledger = Ledger(tmp_path / "test.db")
    recorder = Recorder(
        ledger, experiment="test", allow_paid_calls=True, approved_dollars=dollars, client=client
    )
    try:
        return analyse(recorder, "app", "change", request(), 2), client
    finally:
        ledger.close()


def test_a_good_answer(tmp_path):
    impact, client = ask(tmp_path, GOOD)
    assert [g.effect for g in impact.groups] == ["none", "certain"]  # In the order of the groups.
    assert impact.groups[1].new_requests and impact.problem is None and impact.cost > 0
    assert affected_jobs(CHANGE, GROUPS, impact) == {"r1", "r2"}
    assert len(client.requests) == 1


def test_possible_counts_as_affected(tmp_path):
    impact, _ = ask(tmp_path, answer(entry(1, "possible"), entry(2)))
    assert affected_jobs(CHANGE, GROUPS, impact) == {"d1"}


def test_what_the_ai_is_told():
    sent = request()
    text = sent["messages"][0]["content"]
    assert "the changed code" in text and "input of r1" in text
    assert "Group 2: 2 jobs, 1 requests each" in text
    assert "Changed functions it executed: review (2 of 2 jobs)" in text
    assert "Changed functions it executed: none" in text
    assert "d.py: describe" in text and "a.py: run" not in text


@pytest.mark.parametrize(
    "reply",
    ["", "no", "[]", "{}", answer(), answer(entry(1)), answer(entry(1), entry(1)),
     answer(entry(1), entry(3)), answer(entry(1), entry(2), entry(3)),
     answer(entry(1), entry(2, "perhaps")), answer(entry(1), entry(2, new_requests="no")),
     answer(entry(1), entry(2, direction="sideways")), answer(entry(1), entry(2, ["none"]))],
)  # fmt: skip
def test_an_unusable_answer_means_that_everything_is_affected(tmp_path, reply):
    impact, client = ask(tmp_path, reply)
    assert impact.groups is None and "every group once" in impact.problem
    assert len(client.requests) == 2
    assert affected_jobs(CHANGE, GROUPS, impact) == set(PATHS)


def test_an_answer_that_was_cut_off_is_not_used(tmp_path):
    impact, _ = ask(tmp_path, GOOD, tokens=10 * impact_analysis.MAX_TOKENS)
    assert impact.groups is None and "max_tokens" in impact.problem


def test_cut_code_means_that_everything_is_affected(tmp_path):
    impact, _ = ask(tmp_path, GOOD)
    cut = Change(**{**CHANGE.__dict__, "cut": True})
    assert affected_jobs(cut, GROUPS, impact) == set(PATHS)


def test_the_spending_limit_applies(tmp_path):
    with pytest.raises(BudgetExceeded):
        ask(tmp_path, GOOD, dollars="0.01")
    # One request fits, the second one does not.
    impact, client = ask(tmp_path, "no", dollars="0.0620")
    assert len(client.requests) == 1
    assert impact.groups is None and "does not fit" in impact.problem


def test_reading_does_not_accept_booleans_as_numbers():
    assert read_answer(answer(entry(1), entry(2)), 2) is not None
    assert read_answer(answer(entry("1"), entry(2)), 2) is None
