"""The two programs of experiment 7, with made-up rehearsals and costs. No paid requests."""

import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest

from foresight import app_config
from foresight.simulated import SimulatedClaude
from validation import impact_benchmark, impact_costs
from validation.impact_benchmark import (
    COMMANDS,
    Paths,
    Rehearsed,
    count,
    grade,
    is_candidate,
    job_ids,
    normalized,
    read_rehearsals,
    select,
    truth,
    wilson,
)
from validation.impact_costs import Comparison, Job, draw, judge, one, play

PROJECT = Path(__file__).resolve().parents[1]


def rehearsed(**changes):
    requests = {job: ("a request",) for job in job_ids()}
    return Rehearsed(requests | {k.replace("__", "--") + ".json": v for k, v in changes.items()}, {}, set())


# --- Part 1 ---


def test_the_truth_is_any_difference_in_a_request():
    before = rehearsed()
    assert truth(before, rehearsed()) == []
    other = Rehearsed(before.requests | {"improve--django-22485.json": ("another",)}, {}, set())
    assert truth(before, other) == ["improve"]
    more = Rehearsed(before.requests | {"review--react-37262.json": ("a request",) * 2}, {}, set())
    assert truth(before, more) == ["review"]


def test_a_job_without_a_request_is_unusable():
    empty = Rehearsed(rehearsed().requests | {"review--react-37262.json": ()}, {}, set())
    assert truth(rehearsed(), empty) is None


def test_a_missing_or_interrupted_rehearsal_is_refused():
    partly, broken = rehearsed(), rehearsed()
    del partly.requests["review--react-37262.json"]
    broken.broken.add("review--react-37262.json")
    for one in (None, partly, broken):
        with pytest.raises(SystemExit, match="Collect again"):
            truth(one, rehearsed())


def test_the_order_of_requests_does_not_count(paths):
    with sqlite3.connect(paths.data / "json-1.db") as db:
        db.execute("CREATE TABLE requests (request_key, request_json)")
        db.execute("CREATE TABLE app_runs (version, job_id, request_keys, result, counted)")
        db.executemany("INSERT INTO requests VALUES (?, ?)", [("a", "first"), ("b", "second")])
        for version, keys in (("cx", ["a", "b"]), ("cy", ["b", "a"])):
            db.execute("INSERT INTO app_runs VALUES (?, 'j', ?, '[]', 1)",
                       (version + "0" * 11, json.dumps(keys)))  # fmt: skip
    found = read_rehearsals(paths)
    assert found[False, "x" + "0" * 11].requests == found[False, "y" + "0" * 11].requests


def test_dates_do_not_count():
    assert normalized("Date: 2026-12-26") == normalized("Date: 2026-12-27")


def test_candidates():
    executed = {"pr_agent/commands/pr_reviewer.py"}
    assert is_candidate(["pr_agent/tools/pr_reviewer.py"], executed)
    assert is_candidate(["pr_agent/settings/configuration.toml"], executed)
    assert not is_candidate(["pr_agent/settings/i18n/de.toml", "docs/a.md"], executed)


@pytest.fixture
def paths(tmp_path):
    """Twenty pull requests in a row. Every third one changes the review."""
    found = Paths(tmp_path)
    found.data.mkdir(parents=True)
    commits = [f"{i:02}" * 20 for i in range(21)]
    listed = [{"commit": commits[i], "parent": commits[i - 1], "title": f"PR {i}", "plain": False}
              for i in range(20, 0, -1)]  # fmt: skip
    (found.data / "candidates.json").write_text(json.dumps(listed))
    with sqlite3.connect(found.data / "json-0.db") as db:
        db.execute("CREATE TABLE requests (request_key, request_json)")
        db.execute("CREATE TABLE app_runs (version, job_id, request_keys, result, counted)")
        for i, commit in enumerate(commits):
            for job in job_ids():
                text = f"{job} {i // 3 if job.startswith('review') else 0}"
                db.execute("INSERT INTO requests VALUES (?, ?)", (f"{commit}{job}", text))
                db.execute("INSERT INTO app_runs VALUES (?, ?, ?, ?, 1)",
                           (f"c{commit[:12]}@x", job, json.dumps([f"{commit}{job}"]), "[]"))  # fmt: skip
    db.close()
    return found


def test_the_selection_follows_the_rule_and_is_made_once(paths):
    assert len(read_rehearsals(paths)) == 21
    plan = select(paths)
    assert plan["candidates"] == 20 and plan["unusable"] == []
    assert plan["commands_affected"] == [14, 6, 0, 0]
    changed = [one["title"] for one in plan["part_1"] if one["affected"]]
    assert changed == ["PR 18", "PR 15", "PR 12", "PR 9", "PR 6", "PR 3"]
    assert sum(not one["affected"] for one in plan["part_1"]) == impact_benchmark.UNAFFECTED
    with pytest.raises(SystemExit, match="exists already"):
        select(paths)


def test_counting_and_the_criteria(paths):
    plan = select(paths)
    answers = {
        one["commit"]: {"title": one["title"], "ai": one["affected"], "static": list(COMMANDS),
                        "kept_lines": 5, "asked": True, "cut": False,
                        "impact": {"cost": 10, "groups": []}}
        for one in plan["part_1"]
    }  # fmt: skip
    assert count(plan["part_1"], answers, "ai") == {
        "found": 6, "affected": 6, "released": 48, "unaffected": 48,
    }  # fmt: skip
    assert count(plan["part_1"], answers, "static")["released"] == 0
    assert count(plan["part_1"], answers, "every") == count(plan["part_1"], answers, "static")
    paths.answers.write_text(json.dumps(answers))
    results, text = grade(paths)
    assert results["safe"] and results["useful"] and "AI analysis: affected found 6/6" in text
    first = next(one for one in plan["part_1"] if one["affected"])
    answers[first["commit"]]["ai"] = []
    paths.answers.write_text(json.dumps(answers))
    assert not grade(paths)[0]["safe"]


def test_wilson():
    low, high = wilson(30, 30)
    assert low == pytest.approx(0.8865, abs=1e-3) and high == pytest.approx(1)
    assert wilson(0, 0) == (0.0, 1.0)


def test_the_workload_configuration_loads_and_can_be_shared(tmp_path):
    config = app_config.load(PROJECT / "apps" / "pr-agent-suite.toml")
    assert set(config.versions) == {"original", "improve-runs-review", "before-fixes", "fixes"}
    assert set(impact_costs.VERSIONS) == set(config.versions)
    for version, commit in impact_benchmark.PART_2.items():
        assert config.version(version).commit.startswith(commit)
    # The copy for the benchmark changes only what it must.
    (tmp_path / "apps").symlink_to(PROJECT / "apps")
    (tmp_path / "data" / "apps" / "pr-agent-suite" / "jobs").mkdir(parents=True)
    paths = Paths(tmp_path)
    paths.data.mkdir()
    for plain in (False, True):
        copy = app_config.load(impact_benchmark.write_config(paths, ["ab" * 20], plain=plain))
        env = copy.version("cabababababab").env
        assert env.items() >= config.version("original").env.items()
        assert (copy.run[-1] == "plain") is plain
        assert copy.simulated_reply == config.simulated_reply


# --- Part 2 ---


def comparison(effect=0.5, count=30, noise=0.2, seed=0):
    rng = np.random.default_rng(seed)
    jobs = []
    for i in range(count):
        for command in COMMANDS:
            a, b, c = (int(x) for x in 1e6 * (1 + i % 5) * np.exp(rng.normal(0, noise, 3)))
            after = (int(c * effect),) if command == "improve" else ()
            jobs.append(Job(f"{command}--{i}", command, (a, b), after, (a, b)))
    labels = {"v6": {"improve"}, "rehearsal": {"improve"}, "ai": {"improve"}, "wrong": {"describe"}}
    return Comparison("I", tuple(jobs), labels)


def test_runs_of_unaffected_jobs_are_exchanged_and_others_are_not():
    found = comparison()
    seen = set()
    for r in range(20):
        jobs, costs = draw(found, np.random.default_rng(r))
        for job, now in zip(found.jobs, jobs):
            new = costs[now.key]
            if job.after:
                assert new == job.after[0] and now.original_cost in job.before
            else:
                assert {now.original_cost, new} == set(job.before)
                seen.add((job.job_id, new))
            assert now.simple_estimate == now.original_cost
    assert len(seen) == 2 * 60
    jobs, costs = draw(found, np.random.default_rng(0), exchange=False)
    assert [j.original_cost for j in jobs] == [j.before[0] for j in found.jobs]
    assert all(costs[j.key] == (o.after or o.before[1:])[0] for j, o in zip(jobs, found.jobs))


def test_the_simple_estimate_belongs_to_the_chosen_run():
    job = Job("review--1", "review", (100, 200), (300, 400), (110, 220))
    found = Comparison("R", (job,), {})
    pairs = set()
    for r in range(40):
        (now,), costs = draw(found, np.random.default_rng(r))
        pairs.add((now.original_cost, now.simple_estimate, costs[now.key]))
    assert pairs == {(100, 110, 300), (100, 110, 400), (200, 220, 300), (200, 220, 400)}


def test_knowing_the_affected_jobs_helps_and_wrong_labels_do_not():
    result = play((comparison(), 30, 0, 200, True))
    assert result["v6"]["error"] < 0.8 * result["v2"]["error"] < result["wrong"]["error"]
    assert result["v6"]["jobs"] == 30 == result["v2"]["jobs"]
    assert result["v6"] == result["ai"] == result["rehearsal"]
    assert result["v6"]["coverage"] > 0.8 and result["simple"]["coverage"] == 0
    assert play((comparison(), 30, 0, 200, True)) == result  # The same seed, the same result.


def test_the_error_is_a_share_of_the_whole_list():
    jobs, costs = draw(comparison(noise=0), np.random.default_rng(0))
    out = one(jobs, costs, {}, 30, [0])
    simple = sum(j.simple_estimate for j in jobs)
    # Half of the improvement's cost is missed for the jobs that were not run.
    assert 0 < out["simple"][0] < (simple - sum(costs.values())) / sum(costs.values())
    assert out["simple"][5] > 0


def test_the_criteria_of_part_2():
    at = lambda i, r, inside=0.9: {
        name: {"v6": {"error": e, "coverage": inside}, "v2": {"error": 0.05}}
        for name, e in (("I", i), ("R", r))
    }
    assert judge(at(0.03, 0.045)) | {"ratio": 0} == {
        "ratio": 0, "more_accurate": True, "not_harmful": True,
    }  # fmt: skip
    assert not judge(at(0.041, 0.01))["more_accurate"]  # I alone must pass too.
    assert not judge(at(0.03, 0.056))["not_harmful"]
    assert not judge(at(0.03, 0.03, inside=0.84))["not_harmful"]


def test_every_paid_run_is_needed_and_none_is_missing():
    runs = {(v, n, c) for v, n, commands in impact_costs.RUNS for c in commands}
    assert runs == {
        ("original", 1, "describe"), ("original", 1, "improve"),
        ("original", 2, "describe"), ("original", 2, "improve"),
        ("improve-runs-review", 1, "improve"), ("fixes", 1, "review"),
    }  # fmt: skip


def test_paying_needs_an_approved_amount(capsys):
    for step in ("--check", "--run", "--size"):
        with pytest.raises(SystemExit):
            impact_costs.main([step])
    assert "--approved" in capsys.readouterr().err


def test_asking_saves_every_answer(paths, monkeypatch, tmp_path):
    select(paths)
    plan = json.loads(paths.plan.read_text())
    groups = [[j for j in job_ids() if j.startswith(c)] for c in COMMANDS]
    change = impact_benchmark.Change("code", frozenset(), frozenset(), frozenset(), False, False,
                                     False, 10, 1)  # fmt: skip
    request = {"model": "claude-sonnet-5-6", "max_tokens": 1000,
               "messages": [{"role": "user", "content": "x"}]}  # fmt: skip
    listed = [
        (one, impact_benchmark.Question(change, groups, ["review"], request if n else None))
        for n, one in enumerate(plan["part_1"][:3])
    ]
    monkeypatch.setattr(impact_benchmark, "questions", lambda paths: listed)
    entries = [{"group": g, "effect": "none" if g < 3 else "possible", "direction": "none",
                "new_requests": False, "reason": "R."} for g in (1, 2, 3)]  # fmt: skip
    client = SimulatedClaude(reply=json.dumps({"summary": "S.", "groups": entries}))
    database = tmp_path / "ledger.db"
    impact_benchmark.ask(paths, "1", client=client, database=database, say=lambda text: None)
    answers = json.loads(paths.answers.read_text())
    assert len(client.requests) == 2  # Nothing is asked if no changed code can be reached.
    assert [answers[one["commit"]]["ai"] for one, _ in listed] == [[], ["review"], ["review"]]
    # A second start pays for nothing.
    impact_benchmark.ask(paths, "1", client=client, database=database, say=lambda text: None)
    assert len(client.requests) == 2


def test_older_prompt_changes_are_added_once_and_before_any_answer(paths):
    select(paths)
    listed = [{"commit": c * 40, "parent": "a" * 40, "title": c, "plain": True} for c in "bcd"]
    (paths.data / "more-candidates.json").write_text(json.dumps(listed))
    with sqlite3.connect(paths.data / "more-0.db") as db:
        db.execute("CREATE TABLE requests (request_key, request_json)")
        db.execute("CREATE TABLE app_runs (version, job_id, request_keys, result, counted)")
        for commit, text in zip("abcd", ("old", "new", "old", None)):
            for job in job_ids():
                key = f"{commit}{job}"
                db.execute("INSERT INTO requests VALUES (?, ?)", (key, f"{job} {text}"))
                keys = [key] if text else []
                db.execute("INSERT INTO app_runs VALUES (?, ?, ?, '[]', 1)",
                           (f"c{commit * 12}@x", job, json.dumps(keys)))  # fmt: skip
    plan = impact_benchmark.extend(paths)
    assert plan["more"] == {"candidates": 3, "unusable": ["d" * 40], "affected": 1}
    assert plan["part_1"][-1]["commit"] == "b" * 40 and len(plan["part_1"]) == 19
    with pytest.raises(SystemExit, match="extended already"):
        impact_benchmark.extend(paths)
    answers = {
        one["commit"]: {"ai": one["affected"], "static": list(COMMANDS), "asked": True, "cut": False,
                        "kept_lines": 1, "impact": {"cost": 0, "groups": []}}
        for one in plan["part_1"] + plan["part_2"]
    }  # fmt: skip
    paths.answers.write_text(json.dumps(answers))
    results, text = impact_benchmark.grade(paths)
    added = len(plan["part_1"][-1]["affected"])
    assert results["ai"]["found"] - results["without_older"]["ai"]["found"] == added > 0
    assert "Without the 1 added older pull requests:" in text


def test_the_list_is_not_extended_after_some_answers_exist(paths):
    select(paths)
    paths.answers.with_suffix(".partial").write_text("{}")
    with pytest.raises(SystemExit, match="answers exist"):
        impact_benchmark.extend(paths)
