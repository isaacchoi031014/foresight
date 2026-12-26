"""Experiment 8 with made-up runs and simulated replies. No paid requests, no network."""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import anthropic
import pytest

from foresight import app_config
from foresight.recorded import MISSING, RecordedClaude
from foresight.rehearsal import rehearse
from foresight.simulated import SimulatedClaude, ToolCallingClaude
from validation import agent_impact as ai
from validation.agent_impact import Outcome, Paths

PROJECT = Path(__file__).resolve().parents[1]
JOBS = ["a.json", "b.json"]


# --- Recorded answers ---


def request(*texts, tools=False):
    messages = []
    for number, text in enumerate(texts):
        if number:
            messages.append({"role": "assistant", "content": [{"type": "text", "text": "ok"}]})
        messages.append({"role": "user", "content": text})
    extra = {"tools": [{"name": "shell"}]} if tools else {}
    return {"model": "claude-sonnet-5-5", "max_tokens": 100, "messages": messages} | extra


def pair(sent, answer, stop="end_turn", job="leap"):
    response = {"content": [{"type": "text", "text": answer}], "stop_reason": stop}
    return job, json.dumps(sent), json.dumps(response)


PAIRS = [
    pair(request("solve the leap year exercise in python"), "leap"),
    pair(request("solve the bowling score exercise in python"), "bowling", job="bowling"),
    pair(request("solve the leap year exercise in python", "tests failed"), "leap again"),
    pair(request("solve the leap year exercise in python", tools=True), "leap tool", "tool_use"),
]


def text_of(message):
    return message.content[0].text


def test_the_most_similar_request_of_the_same_step_answers():
    client = RecordedClaude(PAIRS)
    assert text_of(client.create(**request("please solve the bowling score exercise"))) == "bowling"
    assert text_of(client.create(**request("solve the leap year exercise", "x"))) == "leap again"
    found = client.create(**request("solve the leap year exercise", tools=True))
    assert text_of(found) == "leap tool" and found.stop_reason == "tool_use"
    assert (found.usage.input_tokens, found.usage.output_tokens) == (1, 1)


def test_the_same_request_gets_the_same_answer_in_any_order():
    sent = request("something else entirely")  # A tie.
    one, other = RecordedClaude(PAIRS), RecordedClaude(PAIRS[::-1])
    assert one.create(**sent).to_json() == other.create(**sent).to_json()


def test_a_step_that_was_never_recorded_ends_the_conversation():
    found = RecordedClaude(PAIRS).create(**request("a", "b", "c"))
    assert text_of(found) == MISSING and found.stop_reason == "end_turn"


def test_a_job_never_gets_another_jobs_answer():
    client = RecordedClaude(PAIRS)  # Only the leap job has a second step.
    sent = request("solve the bowling score exercise in python", "tests failed")
    assert text_of(client.create(**sent)) == MISSING


def test_a_rehearsal_refuses_a_real_client():
    with pytest.raises(ValueError, match="real client"):
        rehearse(None, [], [], client=anthropic.Anthropic(api_key="not-a-key"))


def test_a_recorded_command_names_this_runs_folder():
    old, new = "foresight-" + "0" * 16, "foresight-" + "1" * 16
    client = RecordedClaude([pair(request(f"in /tmp/{old}/cwd"), f"cd /tmp/{old}/cwd")])
    assert text_of(client.create(**request(f"in /tmp/{new}/cwd"))) == f"cd /tmp/{new}/cwd"


def make_database(path, rows):
    """rows are (version, job, keys)."""
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE requests (request_key, request_json, response_json, status)")
        db.execute("CREATE TABLE app_runs (app, job_id, run_number, version, request_keys,"
                   " requests, result, counted, problem)")  # fmt: skip
        for version, job, keys in rows:
            db.execute("INSERT INTO app_runs VALUES ('gptme', ?, 1, ?, ?, ?, '[]', 1, NULL)",
                       (job, version, json.dumps(keys), len(keys)))  # fmt: skip
            for key in keys:
                db.execute("INSERT INTO requests VALUES (?, ?, ?, 'completed')",
                           (key, *pair(request(key), f"{version} {key}")[1:]))  # fmt: skip
    db.close()


def test_only_the_chosen_jobs_of_the_original_are_loaded(tmp_path):
    database = tmp_path / "main.db"
    make_database(database, [("original@1", "a", ["one"]), ("original@1", "b", ["two"]),
                             ("release@2", "a", ["three"])])  # fmt: skip
    client = RecordedClaude.load(database, "gptme", ["a"])
    assert text_of(client.create(**request("two"))) == "original@1 one"
    with pytest.raises(ValueError, match="Not exactly one"):
        RecordedClaude.load(database, "gptme", ["c"])


# --- Jobs, normalization and truth ---


def test_the_jobs_are_those_at_the_ranks_of_the_protocol():
    counts = {f"j{i:02}": i // 2 for i in range(60)}
    assert ai.six_jobs(counts) == ["j04", "j14", "j24", "j34", "j44", "j54"]
    further = ai.further_jobs(counts)
    assert len(further) == 20 and not set(further) & set(ai.six_jobs(counts))
    assert further == ai.further_jobs(counts)


def test_what_differs_between_equal_runs_is_removed():
    one = ("On 2026-12-26 at 17:01:02.5, Dec 26 17:16, Ran 4 tests in 0.002s, "
           "/var/x/foresight-0123456789abcdef/cwd foresight-9ed769412e... "
           "/u/data/agent-impact/apps/gptme/" + "a" * 40 + "/gptme/x.py")  # fmt: skip
    two = ("On 2027-01-02 at 09:59:59.1, Jan  2 08:00, Ran 4 tests in 0.105s, "
           "/var/x/foresight-fedcba9876543210/cwd foresight-1111111111... "
           "/u/data/agent-impact/apps/gptme/" + "b" * 40 + "/gptme/x.py")  # fmt: skip
    assert ai.normalize_text(one) == ai.normalize_text(two)
    assert ai.normalized({"a": [one, 3]}) == ai.normalized({"a": [two, 3]})
    assert ai.normalize_text("Ran 4 tests") != ai.normalize_text("Ran 5 tests")


def outcome(*a, b=("x",), broken=None):
    return Outcome({"a.json": a or ("x",), "b.json": b}, {}, broken or {})


def test_a_difference_counts_only_if_both_runs_of_each_version_agree():
    same, new, other = outcome(), outcome("y"), outcome("z")
    assert ai.compare([same, same], [same, same], JOBS) == ([], [])
    assert ai.compare([same, same], [new, new], JOBS) == (["a.json"], [])
    assert ai.compare([same, same], [new, other], JOBS) == ([], ["a.json"])
    # The first runs agree, but a second one does not: undecidable as well.
    assert ai.compare([same, same], [same, new], JOBS) == ([], ["a.json"])
    assert ai.compare([same, outcome("x", "x")], [same, same], JOBS) == ([], ["a.json"])


def pull(n):
    return {"parent": f"{n:02}" * 20, "commit": f"{n + 1:02}" * 20, "title": f"PR {n}"}


def judged(basic, replay):
    """One pull request, with the outcomes of the old and the new version."""
    runs = {}
    for mode, (before, after) in (("basic", basic), ("replay", replay)):
        for number in (1, 2):
            runs[mode, number] = {
                "01" * 6: before[number - 1],
                "02" * 6: after[number - 1],
            }
    return ai.judge_pull_requests("gptme", [pull(1)], runs, {}, JOBS)[0]


def test_judging_a_pull_request():
    same, new = [outcome()] * 2, [outcome("y")] * 2
    found = judged((same, same), (same, new))
    assert found["replay"] == ["a.json"] and found["basic"] == [] and ai.category(found) == "hidden"
    assert ai.category(judged((same, new), (same, new))) == "visible"
    assert ai.category(judged((same, new), (same, same))) == "none"
    assert "undecidable (replay)" in judged((same, same), (same, [new[0], same[0]]))["left_out"]
    silent = [outcome(b=())] * 2
    assert "no request in 1 of 2" in judged((same, silent), (same, same))["left_out"]
    broken = [outcome(broken={"a.json": "refused"})] * 2
    assert "not answered" in judged((same, same), (same, broken))["left_out"]


def test_a_run_that_was_not_collected_is_refused():
    runs = {(mode, n): {} for mode in ai.MODES for n in ai.RUNS}
    with pytest.raises(SystemExit, match="Run --collect"):
        ai.judge_pull_requests("gptme", [pull(1)], runs, {}, JOBS)
    errors = {pull(1)[k][:12]: "did not install" for k in ("parent", "commit")}
    found = ai.judge_pull_requests("gptme", [pull(1)], runs, errors, JOBS)
    assert "did not install" in found[0]["left_out"]


def listed(hidden, visible, none, app="gptme"):
    kinds = [("hidden", hidden), ("visible", visible), ("none", none)]
    found = []
    for kind, count in kinds:
        for i in range(count):
            found.append({"app": app, "commit": f"{app}-{kind}-{i}", "title": kind,
                          "parent": "p", "static": ["a.json"],
                          "replay": [] if kind == "none" else ["a.json"],
                          "basic": ["a.json"] if kind == "visible" else []})  # fmt: skip
    return found


def test_the_selection_draws_at_most_8_3_and_6():
    chosen = ai.choose(listed(12, 5, 20) + [{"left_out": "x"}])
    kinds = [ai.category(one) for one in chosen]
    assert [kinds.count(k) for k in ("hidden", "visible", "none")] == [8, 3, 6]
    assert chosen == ai.choose(listed(12, 5, 20))
    assert len(ai.choose(listed(2, 0, 1))) == 3


def test_candidates_change_an_executed_or_a_prompt_file():
    executed = {"gptme/chat.py"}
    assert ai.is_candidate("gptme", ["gptme/chat.py"], executed)
    assert ai.is_candidate("gptme", ["gptme/prompts/tools.py"], executed)
    assert not ai.is_candidate("gptme", ["tests/test_prompts.py", "docs/prompts.md", ""], executed)


def test_generated_files_are_not_looked_up_in_git():
    saved = json.dumps([["src/paperqa/version.py", "<module>"], ["src/paperqa/docs.py", "f"]])
    assert ai.tracked_path(saved) == {("src/paperqa/docs.py", "f")}


# --- Grading ---


def answers_for(chosen, flagged):
    return {one["commit"]: {"ai": ["a.json"] if flagged(one) else [], "asked": True,
                            "cut": False, "impact": {"cost": 10, "groups": []}}
            for one in chosen}  # fmt: skip


def test_counting_and_the_criteria():
    chosen = listed(5, 1, 5)
    perfect = answers_for(chosen, lambda one: ai.category(one) != "none")
    counts = ai.count(chosen, perfect, "ai")
    assert counts == {"hidden_found": 5, "hidden": 5, "found": 6, "affected": 6,
                      "released": 5, "unaffected": 5}  # fmt: skip
    static = ai.count(chosen, perfect, "static")
    assert static["released"] == 0 and static["hidden_found"] == 5
    assert ai.count(chosen, perfect, "basic")["hidden_found"] == 0
    assert ai.count(chosen, perfect, "either") == counts
    assert ai.verdict(counts, static) == {
        "finds": True, "selective": True, "beats_static": True, "result": "met",
    }  # fmt: skip
    missed = counts | {"hidden_found": 3}
    assert ai.verdict(missed, static)["result"] == "not shown"
    assert not ai.verdict(missed, static)["beats_static"]
    assert not ai.verdict(counts | {"released": 2}, static)["selective"]
    few = ai.verdict(counts | {"hidden": 4, "hidden_found": 4}, static)
    assert few["finds"] is None and few["result"] == "inconclusive"


def test_the_grade_reports_both_applications_further_jobs_and_unasked_ones(tmp_path):
    paths = Paths(tmp_path)
    paths.data.mkdir(parents=True)
    with sqlite3.connect(paths.main_database) as db:
        db.execute("CREATE TABLE app_runs (app, job_id, run_number, version, requests)")
        db.executemany("INSERT INTO app_runs VALUES (?, ?, 1, 'original@1', 1)",
                       [(app, f"{i:02}") for app in ai.ORIGINALS for i in range(60)])  # fmt: skip
    db.close()
    chosen = listed(3, 1, 2) + listed(3, 0, 2, "paper-qa")
    paths.plan.write_text(json.dumps({"judged": chosen, "chosen": chosen}))
    answers = answers_for(chosen, lambda one: ai.category(one) != "none")
    answers["gptme-visible-0"] = {"unasked": True}
    paths.answers.write_text(json.dumps(answers))
    results, text = ai.grade(paths)
    assert results["criteria"]["result"] == "met" and results["unasked"] == ["gptme-visible-0"]
    assert results["named"] == ["gptme", "paper-qa"]
    assert results["both"]["ai"]["hidden"] == 6 and results["gptme"]["ai"]["affected"] == 3
    assert results["both"]["static"]["expected_false_alarms"] == 4
    assert results["both"]["ai"]["expected_false_alarms"] == 0
    assert "AI analysis: hidden found 3/3" in text and "0 of 0 jobs differ" in text


# --- Asking ---


def test_asking_is_capped_and_puts_nothing_off_silently(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    paths.data.mkdir(parents=True)
    chosen = listed(2, 0, 0)
    paths.plan.write_text(json.dumps({"chosen": chosen}))
    groups = [["a.json"], ["b.json"]]
    change = type("Change", (), {"cut": False})()
    sent = {"model": "claude-sonnet-5-6", "max_tokens": 1000,
            "messages": [{"role": "user", "content": "x"}]}  # fmt: skip
    monkeypatch.setattr(
        ai, "questions",
        lambda paths, listed: [(one, ai.Question(change, groups, [], sent)) for one in listed],
    )  # fmt: skip
    entries = [{"group": g, "effect": "none" if g == 1 else "possible", "direction": "none",
                "new_requests": False, "reason": "R."} for g in (1, 2)]  # fmt: skip
    client = SimulatedClaude(reply=json.dumps({"summary": "S.", "groups": entries}))
    with pytest.raises(SystemExit, match="At most"):
        ai.ask(paths, "1.01", client=client, database=tmp_path / "l.db")
    quiet = lambda text: None
    ai.ask(paths, "0.0001", client=client, database=tmp_path / "l.db", say=quiet)
    assert not client.requests
    assert all(a == {"unasked": True} for a in json.loads(paths.answers.read_text()).values())
    ai.ask(paths, "1", client=client, database=tmp_path / "l.db", say=quiet)
    found = json.loads(paths.answers.read_text())
    assert [a["ai"] for a in found.values()] == [["b.json"], ["b.json"]]
    count = len(client.requests)
    ai.ask(paths, "1", client=client, database=tmp_path / "l.db", say=quiet)
    assert len(client.requests) == count  # A second start pays for nothing.


def test_paying_needs_an_approved_amount(capsys):
    with pytest.raises(SystemExit):
        ai.main(["--ask"])
    assert "--approved" in capsys.readouterr().err


# --- Running ---


@pytest.mark.parametrize("app", list(ai.ORIGINALS))
def test_the_benchmark_configuration_loads(tmp_path, app):
    (tmp_path / "apps").symlink_to(PROJECT / "apps")
    (tmp_path / "src").symlink_to(PROJECT / "src")
    paths = Paths(tmp_path)
    paths.data.mkdir(parents=True)
    config = app_config.load(ai.write_config(paths, app, ["ab" * 20], "one"))
    original = app_config.load(PROJECT / "apps" / f"{app}.toml")
    env = config.version("cabababababab").env
    assert env.items() >= original.version("original").env.items()
    assert all(part.startswith("{source}") for part in env["PYTHONPATH"].split(":")[1:])
    assert config.max_output_tokens == original.max_output_tokens
    if app == "gptme":
        profile = config.sandbox_profile.read_text()
        before = (PROJECT / "apps" / "confined.sb").read_text()
        # Only lines that allow reading were changed.
        changed = set(profile.split("\n")) - set(before.split("\n"))
        assert len(changed) == 2 and "file-write" not in "".join(changed)


@pytest.mark.skipif(sys.version_info < (3, 12), reason="the recorder needs Python 3.12")
@pytest.mark.parametrize("per_process", [False, True])
def test_the_paths_of_several_processes_are_merged(tmp_path, per_process):
    source, output, tmp = (tmp_path / name for name in ("source", "output", "tmp"))
    for folder in (source, output, tmp):
        folder.mkdir()
    (source / "one.py").write_text("def first():\n    pass\n")
    (source / "two.py").write_text("def second():\n    pass\n")
    program = (
        "import subprocess, sys, one\n"
        "one.first()\n"
        "subprocess.run([sys.executable, '-c', 'import two; two.second()'], check=True)\n"
    )
    env = {
        "PYTHONPATH": f"{PROJECT / 'src' / 'foresight' / 'path_trace'}:{source}",
        "FORESIGHT_TRACE_ROOT": str(source),
        "TMPDIR": str(tmp),
    }
    if per_process:
        env["FORESIGHT_TRACE_PER_PROCESS"] = "1"
    wrapper = PROJECT / "src" / "validation" / "agent_impact_wrap.py"
    command = [sys.executable, "-c", program]
    if per_process:
        command = [sys.executable, "-I", str(wrapper), str(output), *command]
    subprocess.run(command, env=env, check=True)
    seen = {tuple(x) for x in json.loads((output / "result.json").read_text())}
    assert ("one.py", "first") in seen
    # Without the setting, the process that ends last replaces the others, as before.
    assert (("two.py", "second") in seen) is per_process


def test_the_simulated_agent_uses_every_tool_and_depends_only_on_the_first_message():
    tools = [
        {"name": "search", "input_schema": {
            "properties": {"query": {"type": "string"}, "year": {"anyOf": [{"type": "integer"},
                           {"type": "null"}]}}, "required": ["query", "year"]}},
        {"name": "finish", "input_schema": {"properties": {"ok": {"type": "boolean"}},
                                            "required": ["ok"]}},
    ]  # fmt: skip
    request = {"model": "claude-sonnet-5-5", "max_tokens": 500, "tools": tools,
               "messages": [{"role": "user", "content": "Which approach performs best?"}]}  # fmt: skip
    client, inputs = ToolCallingClaude(turns=2, reply="Fine."), {}
    for _ in range(2):
        answer = client.create(**request)
        assert answer.stop_reason == "tool_use"
        inputs[answer.content[0].name] = answer.content[0].input
        changed = request | {"system": "Another version."}
        assert client.create(**changed).content[0].name == answer.content[0].name
        request["messages"] = request["messages"] + [
            {"role": "assistant", "content": [answer.content[0].model_dump()]},
            {"role": "user", "content": "Result"},
        ]
    assert inputs == {"search": {"query": "approach", "year": None}, "finish": {"ok": False}}
    assert client.create(**request).content[0].text == "Fine."  # The turns are used up.
    first = {"messages": request["messages"][:1]}
    names = {ToolCallingClaude(order=n).create(**request | first).content[0].name for n in range(9)}
    assert names == {"search", "finish"}  # Another number gives another order.
    del request["tools"]
    assert client.create(**request).stop_reason == "end_turn"
