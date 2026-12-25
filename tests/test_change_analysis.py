"""The AI analysis of a change, with simulated answers. No paid requests."""

import json

import numpy as np
import pytest

from foresight import change_analysis
from foresight.change_analysis import JobNote, analyse, build_request, excerpt, read_scores, split
from foresight.ledger import BudgetExceeded, Ledger
from foresight.recorder import Recorder
from foresight.simulated import SimulatedClaude

NOTES = [JobNote(f"secret-name-{i}", 1, 100 + i, 50, f"input {i}") for i in range(1, 11)]
GOOD = "\n".join(f"{i}:{3 if i <= 4 else 0}" for i in range(1, 11))


ORDER = np.random.default_rng(change_analysis.ORDER_SEED).permutation(len(NOTES))


def ask(tmp_path, reply, *, dollars="0.10", tokens=20):
    client = SimulatedClaude(reply=reply, output_tokens=tokens)
    ledger = Ledger(tmp_path / "test.db")
    recorder = Recorder(
        ledger, experiment="test", allow_paid_calls=True, approved_dollars=dollars, client=client
    )
    try:
        return analyse(recorder, "app", "v", "the change", NOTES), client
    finally:
        ledger.close()


def test_a_good_answer_divides_the_jobs(tmp_path):
    result, client = ask(tmp_path, GOOD)
    shown = [NOTES[i].job_id for i in ORDER]  # Job 1 of the answer is the first one shown.
    assert result.likely == set(shown[:4])
    assert [result.scores[job] for job in shown] == [3] * 4 + [0] * 6
    assert result.problem is None and result.cost > 0
    assert len(client.requests) == 1


def test_the_job_names_are_not_shown(tmp_path):
    _, client = ask(tmp_path, GOOD)
    assert "secret-name" not in json.dumps(client.requests)


@pytest.mark.parametrize(
    "reply",
    ["", "I cannot do that.", GOOD.replace("\n10:0", ""), GOOD + "\n11:1", GOOD + "\n1:3",
     GOOD.replace("10:0", "10:4"), "Here you are:\n" + GOOD],
)  # fmt: skip
def test_an_unusable_answer_is_asked_for_once_more(tmp_path, reply):
    result, client = ask(tmp_path, reply)
    assert result.scores is None and result.likely is None
    assert "every job once" in result.problem
    assert len(client.requests) == 2 and client.requests[0] == client.requests[1]


def test_an_answer_that_was_cut_off_is_not_used(tmp_path):
    result, _ = ask(tmp_path, GOOD, tokens=10 * change_analysis.MAX_TOKENS)
    assert result.likely is None and "max_tokens" in result.problem


def test_equal_scores_give_no_guidance_but_are_kept(tmp_path):
    result, _ = ask(tmp_path, "\n".join(f"{i}:2" for i in range(1, 11)))
    assert result.likely is None and result.problem == "the scores do not divide the jobs"
    assert set(result.scores.values()) == {2}


def test_the_spending_guard_stops_a_request_above_the_limit(tmp_path):
    with pytest.raises(BudgetExceeded):
        ask(tmp_path, GOOD, dollars="0.01")


def test_a_second_request_above_the_limit_means_no_guidance(tmp_path):
    result, client = ask(tmp_path, "unusable", dollars="0.0320")  # One reservation, not two.
    assert result.likely is None and "does not fit" in result.problem and result.cost > 0
    assert len(client.requests) == 1


def test_jobs_listed_twice_are_refused():
    with pytest.raises(ValueError, match="twice"):
        analyse(None, "app", "v", "change", [NOTES[0], NOTES[0]])


@pytest.mark.parametrize(
    ("counts", "expected"),  # Jobs with score 0, 1, 2, 3 -> jobs likely affected.
    [
        ((20, 20, 0, 0), 20),
        ((27, 21, 0, 12), 12),  # The strongly affected jobs stay apart from the slightly affected.
        ((10, 0, 40, 10), 50),
        ((57, 3, 0, 0), None),  # Fewer than 10%.
        ((0, 0, 0, 60), None),
        ((7, 3, 0, 0), None),  # 30%, but fewer than 4 jobs.
        ((6, 4, 0, 0), 4),
    ],
)
def test_split(counts, expected):
    scores = {f"{level}-{i}": level for level, n in enumerate(counts) for i in range(n)}
    high = split(scores)
    assert (None if high is None else len(high)) == expected
    if high:
        assert min(scores[j] for j in high) > max(s for j, s in scores.items() if j not in high)


def test_read_scores_accepts_any_order():
    assert read_scores("2:1 1:0\n3:3", 3) == [0, 1, 3]


def test_excerpt():
    assert excerpt("  a \n b ") == "a b"
    text = "".join(chr(97 + i % 26) for i in range(5000))
    short = excerpt(text)
    assert short.startswith(text[:300]) and len(short) == 500 + 2 * len(" [...] ")


def test_the_request_can_be_priced():
    from foresight.recorder import prepare_request

    request, _ = prepare_request(build_request("change", NOTES))
    assert request["model"] == "claude-sonnet-5-6"
