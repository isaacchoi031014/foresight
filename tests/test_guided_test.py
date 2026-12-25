"""The simulation and the grading of AI-guided sampling, with invented data. No paid requests."""

import json
from pathlib import Path

import numpy as np
import pytest

from foresight.change_analysis import JobNote, build_request, split
from foresight.predictor import JobEstimate, size_groups
from foresight.simulated import SimulatedClaude
from validation import guided_simulation as simulation
from validation import guided_test as test
from validation.guided_test import Case

EXTERNAL = Path(__file__).parents[1] / "data" / "external"


def make_case(effect=0.0, count=114, seed=0):
    """Jobs whose true cost rises for every third job. Returns the case and those jobs."""
    rng = np.random.default_rng(seed)
    costs = rng.lognormal(15, 0.6, count).astype(int)
    jobs = tuple(JobEstimate("telecom", f"{i:03}", int(c), int(c), False) for i, c in enumerate(costs))
    affected = np.arange(count) % 3 == 0
    changed = costs[:, None] * (1 + effect * affected[:, None]) * rng.lognormal(0, 0.15, (count, 4))
    return Case("A", jobs, changed.astype(np.int64), 30), frozenset(
        job.key for job, hit in zip(jobs, affected) if hit
    )


def test_right_labels_are_better_than_chance_and_random_ones_are_not():
    case, affected = make_case(effect=1.0)
    found = test.chance(case, affected, labelings=200)
    assert found["p"] == pytest.approx(1 / 201)
    assert found["expected"] < 0.9 * found["v2"]
    other = test.shuffled(case, affected, np.random.default_rng(5))
    assert test.chance(case, other, labelings=200)["p"] > 0.05


def test_p_values_of_random_labels_are_evenly_spread():
    case, affected = make_case(effect=0.5)
    rng = np.random.default_rng(9)
    values = [test.chance(case, test.shuffled(case, affected, rng), 39)["p"] for _ in range(80)]
    assert np.mean(np.array(values) <= 0.10) < 0.22
    assert 0.35 < np.mean(values) < 0.65


def test_the_expected_error_agrees_with_sampling():
    case, affected = make_case(effect=0.5)
    one_run = Case("A", case.jobs, case.changed[:, :1], 30)
    for method, labels in (("v2", None), ("guided", affected)):
        found = test.figures(one_run, affected, 0, 3000, 1)[method]["error"]
        # The average absolute error of a normal distribution is 0.8 times its spread.
        assert found == pytest.approx(0.798 * test.expected_error(one_run, labels), rel=0.10)


def test_shuffled_and_largest_keep_the_number_per_size_group():
    case, affected = make_case()
    count = lambda keys: [sum(j.key in keys for j in g) for g in size_groups(case.jobs).values()]
    largest = test.largest_jobs(case, affected)
    assert count(largest) == count(affected)
    assert count(test.shuffled(case, affected, np.random.default_rng(0))) == count(affected)
    for group in size_groups(case.jobs).values():
        chosen = [j.simple_estimate for j in group if j.key in largest]
        assert min(chosen) >= max(j.simple_estimate for j in group if j.key not in largest)


def test_figures_do_not_depend_on_the_number_of_workers():
    case, affected = make_case(effect=0.5)
    one, two = (test.figures(case, affected, 0, 40, workers) for workers in (1, 2))
    for method in test.METHODS:
        assert one[method] == pytest.approx(two[method])


@pytest.mark.parametrize(
    ("guided", "expected"),
    [((0.050, 0.90), True), ((0.0551, 0.90), False), ((0.05, 0.84), True), ((0.05, 0.829), False)],
)
def test_criterion_2(guided, expected):
    found = {"v2": {"error": 0.05, "inside": 0.85}, "guided": dict(zip(("error", "inside"), guided))}
    assert test.harmless(found) is expected


def test_whether_b_can_still_pass():
    rows = [{"layout": "layout of B", "judge": "right", "increase": 0.3, "share": share,
             "v2": 0.04, "balanced": value} for share, value in ((0.1, 0.04), (0.3, 0.038))]  # fmt: skip
    found = lambda error: {"v2": {"error": 0.06}, "guided": {"error": error}}
    good, bad = test.needed_for_b(found(0.050), rows), test.needed_for_b(found(0.055), rows)
    assert good["possible"] and good["needed"] == pytest.approx(1.0)
    assert not bad["possible"] and bad["needed"] == pytest.approx(0.875)
    assert bad["reachable"] == pytest.approx(0.95)


def test_no_guidance_ends_the_experiment():
    result = test.grade(Path("unused"), {"likely": None, "problem": "none"}, [], 10, 1)
    assert result["run_b"] is False and "no guidance" in result["why"]


def test_the_labels_are_saved_once(tmp_path, monkeypatch):
    notes = [JobNote(f"job-{i}", 1, 1, 1, "text") for i in range(10)]
    monkeypatch.setattr(test, "change_text", lambda external: "change")
    monkeypatch.setattr(test, "job_notes", lambda external: notes)
    client = SimulatedClaude(reply="\n".join(f"{i}:{3 * (i > 5)}" for i in range(1, 11)))
    target = tmp_path / "labels.json"
    found = test.ask(EXTERNAL, target, "0.10", client, tmp_path / "test.db")
    saved = json.loads(target.read_text())
    assert saved["likely"] == sorted(found.likely) and len(saved["scores"]) == 10
    with pytest.raises(SystemExit):
        test.ask(EXTERNAL, target, "0.10", client, tmp_path / "test.db")
    assert len(client.requests) == 1


def test_an_answer_that_was_paid_for_is_not_paid_again(tmp_path, monkeypatch):
    notes = [JobNote(f"job-{i}", 1, 1, 1, "text") for i in range(10)]
    monkeypatch.setattr(test, "change_text", lambda external: "change")
    monkeypatch.setattr(test, "job_notes", lambda external: notes)
    client = SimulatedClaude(reply="\n".join(f"{i}:{3 * (i > 5)}" for i in range(1, 11)))
    with pytest.raises(FileNotFoundError):  # The answer arrives, but cannot be saved.
        test.ask(EXTERNAL, tmp_path / "missing" / "labels.json", "0.10", client, tmp_path / "t.db")
    test.ask(EXTERNAL, tmp_path / "labels.json", "0.10", client, tmp_path / "t.db")
    assert len(client.requests) == 1


@pytest.mark.parametrize(
    ("guided", "in_b", "divided", "why"),
    [(0.03, 0.04, True, ""), (0.045, 0.04, True, "criterion 1 is out of reach"),
     (0.03, 0.10, True, "criterion 1 is out of reach"), (0.06, 0.04, True, "A fails criterion 2"),
     (0.03, 0.04, False, "no size group is divided")],
)  # fmt: skip
def test_the_decision_about_b(monkeypatch, guided, in_b, divided, why):
    case, affected = make_case(effect=1.0)
    monkeypatch.setattr(test, "load_case", lambda name, external: case)
    monkeypatch.setattr(test, "chance", lambda case, likely: {})
    found = {"v2": {"error": 0.05, "inside": 0.9}, "guided": {"error": guided, "inside": 0.9}}
    monkeypatch.setattr(test, "figures", lambda *a: found)
    if not divided:
        real = test.cells
        monkeypatch.setattr(test, "cells", lambda jobs, likely, *rest: real(jobs, None, *rest))
    row = {"layout": "layout of B", "judge": "right", "increase": 0.3, "share": 0.3,
           "v2": 0.04, "balanced": in_b}  # fmt: skip
    likely = sorted(job.job_id for job in case.jobs if job.key in affected)
    result = test.grade(Path("unused"), {"likely": likely, "problem": None}, [row], 10, 1)
    assert result["run_b"] is (why == "")
    assert why in result["why"]


@pytest.mark.skipif(not (EXTERNAL / "tau2").is_dir(), reason="needs the public records")
def test_the_real_request_does_not_name_the_faults():
    notes = test.job_notes(EXTERNAL)
    text = json.dumps(build_request("", notes)["messages"])
    assert len(notes) == 114
    for note in notes:
        assert note.job_id not in text
        assert not any(fault in text for fault in note.job_id.split("]")[1].split("[")[0].split("|"))


@pytest.mark.parametrize("judge", simulation.JUDGES)
def test_simulated_scores(judge):
    affected = np.arange(1000) < 300
    scores = simulation.judge_scores(affected, judge, np.random.default_rng(0))
    share = np.mean((scores >= 2) == affected)
    assert share == pytest.approx({"right": 1, "partly right": 0.7, "random": 0.58}[judge], abs=0.04)


def test_the_rule_for_the_choice():
    def rows(**errors):
        base = {"v2": 0.10, "balanced": 0.10, "oversampled": 0.10, "term": 0.10, "balanced with term": 0.10}
        return [{"app": "x", "judge": j} | base | {k: v[j != "right"] for k, v in errors.items()}
                for j in ("right", "random")]  # fmt: skip

    assert simulation.decide(rows())["chosen"] == "balanced"
    assert simulation.decide(rows(oversampled=(0.096, 0.10)))["chosen"] == "balanced"
    assert simulation.decide(rows(oversampled=(0.094, 0.10)))["chosen"] == "oversampled"
    assert simulation.decide(rows(oversampled=(0.094, 0.10), term=(0.09, 0.106)))["chosen"] == "oversampled"
    assert simulation.decide(rows(balanced=(0.10, 0.106)))["chosen"] is None


def test_split_can_use_what_the_simulated_judge_gives():
    affected = np.arange(60) < 18
    scores = simulation.judge_scores(affected, "right", np.random.default_rng(0))
    assert len(split({str(i): int(s) for i, s in enumerate(scores)})) == 18
