"""Tests of "foresight check" on small made-up applications. All replies are simulated."""

import json
import re
import sqlite3
import sys

import anthropic
import pytest

from foresight import __main__ as command_line
from foresight import app_config, check, check_explain, check_report, tracing
from foresight import ledger as ledger_module
from foresight.check import CHANGED, FAILED, NO_CHANGE, NOT_CHECKED, PARTLY, SAME, UNDECIDABLE
from foresight.runner import Run, _save, find_run, forget_problem_runs
from foresight.simulated import SimulatedClaude
from test_app_integration import (  # noqa: F401 (two are fixtures)
    Project,
    git,
    nothing_outside_the_test_folder,
    project,
    recorder_for,
    run_jobs,
)

# An application whose driver can be changed line by line. It offers a tool, and
# sends a second request if the model calls it.
AGENT = '''
import json, os, sys, urllib.request
FIRST = "Look."
SECOND = "Answer."
UNUSED = 1


def send(system, messages):
    body = {"model": "claude-sonnet-5-5", "max_tokens": 500, "system": system,
            "messages": messages, "tools": [{"name": "read", "input_schema": {"type": "object"}}]}
    request = urllib.request.Request(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages",
                                     json.dumps(body).encode())
    return json.loads(urllib.request.urlopen(request).read())


def main():
    messages = [{"role": "user", "content": open(sys.argv[1]).read()}]
    reply = send(FIRST, messages)
    if reply["stop_reason"] == "tool_use":
        call = reply["content"][0]
        messages.append({"role": "assistant", "content": reply["content"]})
        messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call["id"], "content": "text"}]})
        send(SECOND, messages)


main()
'''


def commit(project, source, files=None):
    repository = project.folder / "repository"
    for name, text in ({"app.py": source} | (files or {})).items():
        (repository / name).write_text(text)
        git(repository, "add", name)
    git(repository, "commit", "--quiet", "--allow-empty", "-m", "another")
    return git(repository, "rev-parse", "HEAD")


def settings(project, *, extra="", versions="", run=None):
    """Write a configuration without versions, unless some are given."""
    run = run or [sys.executable, "{source}/app.py", "{input}", "{output_dir}"]
    path = project.folder / "check.toml"
    path.write_text(f"""
name = "tiny"
repository = "repository"
install = [{json.dumps(sys.executable)}, "-c", "pass"]
run = {json.dumps(run)}
time_limit_seconds = 30
{extra}
[jobs]
folder = "jobs"
pattern = "*.txt"
{versions}""")
    return path


def compared(project, old, new, **options):
    path = settings(project, extra=options.pop("extra", ""), run=options.pop("run", None))
    config = app_config.load(path, versions_required=False)
    config = config.with_commits({"base": old, "head": new})
    return check.check(
        config, "base", "head", apps_root=project.apps, database=project.folder / "check.db",
        **options,
    ), config


def command(project, *arguments, config=None):
    out = ["--json", str(project.folder / "out.json"), "--markdown", str(project.folder / "out.md"),
           "--check-db", str(project.folder / "check.db")]  # fmt: skip
    path = config or project.folder / "app.toml"
    return command_line.main(
        ["check", "--config", str(path), *arguments, *out], apps_root=project.apps
    )


def written(project):
    return json.loads((project.folder / "out.json").read_text())


def verdicts(result):
    return {job: one["verdict"] for job, one in result["jobs"].items()}


# Which jobs


def test_jobs_are_spread_evenly_and_always_the_same(tmp_path):
    files = {}
    for number in range(10):
        files[f"{number}.txt"] = tmp_path / f"{number}.txt"
        files[f"{number}.txt"].write_text("x" * (10 - number))
    assert check.choose_jobs(files, {}, 2) == ["7.txt", "2.txt"]  # By size.
    assert check.choose_jobs(dict(reversed(files.items())), {}, 2) == ["7.txt", "2.txt"]
    assert len(check.choose_jobs(files, {}, 50)) == 10
    with pytest.raises(ValueError):
        check.choose_jobs(files, {}, 0)


# Verdicts


def test_a_changed_prompt_is_found_and_an_unchanged_version_is_not(project):
    project.config()
    assert command(project, "--original", "original", "--changed", "changed") == 0
    result = written(project)
    job = result["jobs"]["a.txt"]
    assert result["verdict"] == CHANGED and result["method"] == check.REHEARSAL
    assert job["requests_before"] == job["requests_after"] == 1
    assert job["characters_after"] > job["characters_before"]
    markdown = (project.folder / "out.md").read_text()
    assert markdown.startswith("**Foresight: the change alters")

    assert command(project, "--original", "original", "--changed", "same") == 0
    assert written(project)["verdict"] == NO_CHANGE
    assert "No change was found in the 1 tested jobs, with simulated or recorded" in (project.folder / "out.md").read_text()


def test_a_job_that_differs_from_itself_is_undecidable(project):
    noisy = AGENT.replace('FIRST = "Look."', "FIRST = os.urandom(8).hex()")
    old = commit(project, noisy)
    new = commit(project, noisy + "\n# changed\n")
    result, _ = compared(project, old, new)
    assert verdicts(result) == {"a.txt": UNDECIDABLE}
    assert result["verdict"] == NOT_CHECKED
    assert "could not be compared" in check_report.warnings(result)[0]


@pytest.mark.parametrize(("old_fails", "new_fails", "new_prompt", "expected"), [
    (True, True, "Look.", FAILED),  # Both stop early: equal requests show nothing.
    (False, True, "Look.", FAILED),
    (False, True, "Look again.", FAILED),
    (True, True, "Look again.", CHANGED),  # Both sent something, and it differs.
])  # fmt: skip
def test_a_run_that_ends_with_an_error_never_counts_as_unchanged(
    project, old_fails, new_fails, new_prompt, expected
):
    old = commit(project, AGENT + ("sys.exit(3)\n" if old_fails else ""))
    new = commit(project, AGENT.replace("Look.", new_prompt) + ("sys.exit(3)\n" if new_fails else ""))
    result, _ = compared(project, old, new)
    assert verdicts(result) == {"a.txt": expected}
    assert "ended with an error in 1 of 1 jobs" in check_report.warnings(result)[0]


def test_a_job_without_a_request_fails_and_nothing_could_be_checked(project):
    old = commit(project, "pass\n")
    path = settings(project)
    assert command(project, "--base", old, "--head", old, config=path) == 1
    result = written(project)
    assert verdicts(result) == {"a.txt": FAILED} and result["verdict"] == NOT_CHECKED
    assert "no request" in result["jobs"]["a.txt"]["reason"]


def test_a_commit_that_does_not_exist_could_not_be_checked(project):
    path = settings(project)
    assert command(project, "--base", "0" * 40, "--head", "1" * 40, config=path) == 1
    assert written(project)["problem"]


@pytest.mark.parametrize("arguments", [
    ["--original", "original"],
    ["--original", "original", "--head", "a" * 40],
    ["--base", "abc", "--head", "a" * 40],
    ["--original", "original", "--changed", "nope"],
    ["--original", "original", "--changed", "same", "--recorded", "original"],
    ["--original", "original", "--changed", "same", "--paid"],
    ["--original", "original", "--changed", "same", "--explain", "--paid"],
])  # fmt: skip
def test_usage_errors(project, arguments):
    project.config()
    assert command(project, *arguments) == 2


def test_the_main_database_cannot_be_used(project):
    project.config()
    config = app_config.load(project.folder / "app.toml")
    with pytest.raises(ValueError, match="main database"):
        check.check(config, "original", "same", database=ledger_module.DEFAULT_PATH,
                    apps_root=project.apps)  # fmt: skip


# Replay


def record(project, version="original"):
    """Run the version for real (simulated here), into the main database."""
    project.database = ledger_module.DEFAULT_PATH
    run_jobs(project, SimulatedClaude(reply="recorded"), version=version)


def test_recorded_runs_are_replayed_and_the_main_database_is_left_alone(project):
    project.config()
    record(project)
    before = ledger_module.DEFAULT_PATH.read_bytes()
    assert command(project, "--original", "original", "--changed", "changed") == 0
    result = written(project)
    assert result["method"] == check.REPLAY and result["recorded_version"] == "original"
    assert result["verdict"] == CHANGED
    assert ledger_module.DEFAULT_PATH.read_bytes() == before


def test_commits_use_the_recorded_answers_of_a_named_version(project):
    project.config()
    record(project)
    old, new = project.commits
    path = project.folder / "app.toml"
    assert command(project, "--base", old, "--head", new, config=path) == 0
    assert written(project)["method"] == check.REPLAY
    assert command(project, "--base", old, "--head", new, "--recorded", "same", config=path) == 0
    assert written(project)["method"] == check.REHEARSAL  # "same" was never run.


def test_an_edited_input_is_not_replayed(project):
    project.config()
    record(project)
    project.add_job("a.txt", "another text")
    assert command(project, "--original", "original", "--changed", "same") == 0
    assert written(project)["method"] == check.REHEARSAL


def test_a_job_without_a_recorded_run_means_no_replay(project):
    project.config()
    record(project)
    project.add_job("b.txt", "new job")
    assert command(project, "--original", "original", "--changed", "same") == 0
    assert written(project)["method"] == check.REHEARSAL


# Tools and the database


def test_simulated_tools_reach_later_steps_without_changing_labels(project):
    old = commit(project, AGENT)
    new = commit(project, AGENT.replace("Answer.", "Answer briefly."))
    plain, config = compared(project, old, new)
    assert verdicts(plain) == {"a.txt": SAME}
    assert any("offers tools" in text for text in check_report.warnings(plain))

    tools, with_tools = compared(project, old, new, extra="simulated_tools = true")
    assert tools["method"] == check.TOOLS and verdicts(tools) == {"a.txt": CHANGED}
    assert tools["jobs"]["a.txt"]["requests_before"] == 2
    assert with_tools.label("base") == config.label("base")


def test_runs_with_different_answers_are_not_mixed_up(project):
    old = commit(project, AGENT)
    rows = lambda: sqlite3.connect(project.folder / "check.db").execute(
        "SELECT COUNT(DISTINCT run_number), COUNT(*) FROM app_runs").fetchone()  # fmt: skip
    compared(project, old, old, extra='simulated_reply = "one"')
    assert rows() == (2, 4)  # Two repeats of two versions.
    compared(project, old, old, extra='simulated_reply = "one"')
    assert rows() == (2, 4)  # Finished runs are used again.
    compared(project, old, old, extra='simulated_reply = "two"')
    assert rows() == (4, 8)


# The AI step


class Analyst(SimulatedClaude):
    """Answers the impact request with one effect for every group."""

    def __init__(self, effect="certain", reason="Because."):
        super().__init__()
        self.effect, self.reason = effect, reason

    def create(self, **request):
        count = len(re.findall(r"^Group \d+:", request["messages"][0]["content"], re.M))
        self.reply = json.dumps({"summary": self.reason, "groups": [
            {"group": n, "reason": self.reason, "effect": self.effect, "direction": "none",
             "new_requests": False} for n in range(1, count + 1)]})  # fmt: skip
        return super().create(**request)


def explained(project, old, new, client, *, dollars="10", **options):
    result, config = compared(project, old, new, **options)
    ledger = ledger_module.Ledger(project.folder / "ai.db")
    try:
        result["ai"] = check_explain.explain(
            recorder_for(ledger, client, dollars), config, result,
            project.apps / "tiny" / "source.git",
        )
    finally:
        ledger.close()
    result["warnings"] = check_report.warnings(result)
    return result


@pytest.mark.parametrize(("new_prompt", "effect", "warning"), [
    ("Look again.", "certain", None),
    ("Look again.", "none", "the AI did not expect"),
    ("Look.", "none", None),
    ("Look.", "possible", "AI expects a change"),
])  # fmt: skip
def test_the_ai_agrees_or_disagrees(project, new_prompt, effect, warning):
    old = commit(project, AGENT)
    new = commit(project, AGENT.replace("Look.", new_prompt).replace("UNUSED = 1", "UNUSED = 2"))
    client = Analyst(effect)
    result = explained(project, old, new, client)
    assert result["ai"]["status"] == check_explain.ANSWERED and result["ai"]["paths_recorded"]
    assert len(client.requests) == 1
    disagreements = [text for text in result["warnings"] if "AI" in text]
    assert (not disagreements) if warning is None else (warning in disagreements[0])
    assert "Because." in check_report.markdown(result)


def test_no_ai_is_asked_if_no_executed_code_is_reachable(project):
    old = commit(project, AGENT)
    (project.folder / "repository" / "examples").mkdir()
    new = commit(project, AGENT, files={"README.md": "changed", "README.rst": "changed",
                                        "SUPPORT.md": "changed", "docs.lock": "changed",
                                        "examples/logo.png": "changed",
                                        "examples/data.bin": "a\0b"})  # fmt: skip
    client = Analyst()
    result = explained(project, old, new, client)
    assert result["ai"]["status"] == check_explain.NOT_NEEDED and not client.requests
    assert "not asked" in check_report.markdown(result)


@pytest.mark.parametrize("problem", ["budget", "unusable", "refused"])
def test_a_failed_ai_step_leaves_the_free_result(project, problem):
    old = commit(project, AGENT)
    new = commit(project, AGENT.replace("Look.", "Look again."))
    client = Analyst() if problem == "budget" else SimulatedClaude(reply="not JSON")
    if problem == "refused":
        client.errors = [RuntimeError("no")]
    result = explained(project, old, new, client, dollars="0.000001" if problem == "budget" else "1")
    assert result["ai"]["status"] == check_explain.FAILED and result["ai"]["problem"]
    assert result["verdict"] == CHANGED
    assert any("AI step failed" in text for text in result["warnings"])


def test_without_paid_nothing_is_sent_to_the_provider(project, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("a real client was made")

    monkeypatch.setattr(anthropic.Anthropic, "__init__", forbidden)
    old = commit(project, AGENT)
    new = commit(project, AGENT.replace("Look.", "Look again."))
    ledger_module.Ledger(ledger_module.DEFAULT_PATH).close()
    path = settings(project)
    assert command(project, "--base", old, "--head", new, "--explain", config=path) == 0
    ai = written(project)["ai"]
    assert ai["status"] == check_explain.FAILED and "PaidCallsDisabled" in ai["problem"]


# Execution paths


DRIVER = """
import json, subprocess, sys
done = subprocess.run([sys.executable, sys.argv[3], sys.argv[1]])
open(sys.argv[2] + "/result.json", "w").write(json.dumps({"own": True}))
sys.exit(done.returncode)
"""


def test_paths_of_further_processes_are_recorded(project):
    old = commit(project, AGENT, files={"driver.py": DRIVER})
    run = [sys.executable, "{source}/driver.py", "{input}", "{output_dir}", "{source}/app.py"]
    result, _ = compared(project, old, old, run=run)
    assert {file for file, _ in result["paths"]["a.txt"]} == {"app.py", "driver.py"}
    assert ("app.py", "send") in result["paths"]["a.txt"]


def test_without_paths_the_whole_change_counts_as_reachable(project):
    old = commit(project, AGENT)
    new = commit(project, AGENT.replace("Look.", "Look again."))
    client = Analyst()
    run = [sys.executable, "-I", "{source}/app.py", "{input}"]  # -I ignores PYTHONPATH.
    result = explained(project, old, new, client, run=run)
    assert not result["ai"]["paths_recorded"] and len(result["ai"]["groups"]) == 1
    assert "Look again." in client.requests[0]["messages"][0]["content"]
    assert any("could not be recorded" in text for text in result["warnings"])


def test_a_link_in_the_output_folder_is_not_followed(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text('[["secret", "secret"]]')
    output = tmp_path / "output"
    output.mkdir()
    (output / "trace-1.json").symlink_to(secret)
    assert tracing.collect(output, 1000) is None


# Markdown


def test_untrusted_text_cannot_make_links_mentions_or_html():
    bad = "@someone #1 ![x](http://evil) <img src=x> | ``` ` \n\n# Title www.evil.com"
    job = {"verdict": CHANGED, "errors": [bad], "reason": None, "runs": 4}
    result = {
        "app": "tiny", "original": {"name": "base", "commit": "a" * 40},
        "changed": {"name": "head", "commit": "b" * 40}, "jobs_in_list": 1,
        "jobs_tested": [bad], "method": check.REHEARSAL, "recorded_version": None,
        "jobs": {bad: job}, "problem": bad, "verdict": CHANGED, "jobs_with_errors": 1,
        "counts": {"changed": 1, "same": 0, "undecidable": 0, "failed": 0},
        "changed_size": {"requests_before": 1, "requests_after": 1,
                         "characters_before": 10, "characters_after": 20},
        "ai": {"status": check_explain.ANSWERED, "summary": bad, "paths_recorded": True,
               "cut": False, "expects_change": True,
               "groups": [{"jobs": [bad], "effect": "certain", "reason": bad}]},
    }  # fmt: skip
    result["warnings"] = check_report.warnings(result)
    text = check_report.markdown(result)
    outside = re.sub(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", "CODE", text)
    for forbidden in ("@", "http", "<", "![", "www.", "# Title"):
        assert forbidden not in outside
    table = [line for line in text.splitlines() if line.startswith("|")]
    assert len(table) == 3 and table[2].count("|") == 8
    assert not any(line.startswith("#") for line in text.splitlines())


# Cases that must never look like "no change"


@pytest.mark.parametrize(("old_text", "new_text"), [
    ("Stop after 30 seconds.", "Stop after 60 seconds."),
    ("Data up to 2024-06-01.", "Data up to 2025-01-01."),
])  # fmt: skip
def test_a_change_of_only_a_date_or_duration_is_not_called_the_same(project, old_text, new_text):
    old = commit(project, AGENT.replace("Look.", old_text))
    new = commit(project, AGENT.replace("Look.", new_text))
    result, _ = compared(project, old, new)
    assert verdicts(result) == {"a.txt": UNDECIDABLE}
    assert "dates" in result["jobs"]["a.txt"]["reason"]


def test_a_time_that_differs_between_equal_runs_is_left_out(project):
    clock = AGENT.replace('FIRST = "Look."', 'import time; FIRST = f"took {time.time_ns()} ms"')
    old = commit(project, clock)
    new = commit(project, clock + "# changed\n")
    result, _ = compared(project, old, new)
    assert verdicts(result) == {"a.txt": SAME}


SKIPPING = AGENT.replace(
    "    reply = send(",
    "    if 'skip' in messages[0]['content']:\n        return\n    reply = send(")  # fmt: skip


def test_a_request_that_disappears_or_appears_is_a_change(project):
    old = commit(project, AGENT)
    new = commit(project, SKIPPING)
    project.add_job("s.txt", "skip")
    path = settings(project)
    for base, head, counts in ((old, new, (1, 0)), (new, old, (0, 1))):
        assert command(project, "--base", base, "--head", head, config=path) == 0
        result = written(project)
        job = result["jobs"]["s.txt"]
        assert verdicts(result) == {"a.txt": SAME, "s.txt": CHANGED}
        assert (job["requests_before"], job["requests_after"]) == counts and not job["errors"]
        assert f"{counts[0]} -> {counts[1]} requests" in (project.folder / "out.md").read_text()


def test_a_job_that_cannot_be_compared_makes_the_check_partial(project):
    old = commit(project, SKIPPING)  # No version sends a request for s.txt.
    new = commit(project, SKIPPING + "# changed\n")
    project.add_job("s.txt", "skip")
    path = settings(project)
    assert command(project, "--base", old, "--head", new, config=path) == 1
    result = written(project)
    assert verdicts(result) == {"a.txt": SAME, "s.txt": FAILED} and result["verdict"] == PARTLY
    first = (project.folder / "out.md").read_text().splitlines()[0]
    assert "no change found in 1 of 2 jobs; the others could not be compared" in first
    result["ai"] = {"status": check_explain.ANSWERED, "expects_change": True, "cut": False,
                    "paths_recorded": True}  # fmt: skip
    assert any("in the jobs that it could compare" in one for one in check_report.warnings(result))


def test_a_changed_tool_description_is_named_and_counted(project):
    old = commit(project, AGENT)
    new = commit(project, AGENT.replace('"name": "read",', '"name": "read", "description": "New.",'))
    result, _ = compared(project, old, new)
    job = result["jobs"]["a.txt"]
    assert job["differs_in"] == ["tools"] and job["characters_after"] > job["characters_before"]


def test_a_run_that_went_wrong_is_run_again(project):
    flag = project.folder / "broken"
    old = commit(project, AGENT + f"sys.exit(3 if os.path.exists({str(flag)!r}) else 0)\n")
    flag.write_text("")
    assert verdicts(compared(project, old, old)[0]) == {"a.txt": FAILED}
    flag.unlink()
    assert verdicts(compared(project, old, old)[0]) == {"a.txt": SAME}


def test_the_same_version_twice_and_output_over_the_main_database_are_refused(project):
    project.config()
    assert command(project, "--original", "original", "--changed", "original") == 2
    ledger_module.Ledger(ledger_module.DEFAULT_PATH).close()
    before = ledger_module.DEFAULT_PATH.read_bytes()
    arguments = ["check", "--config", str(project.folder / "app.toml"), "--original", "original",
                 "--changed", "same", "--json", str(ledger_module.DEFAULT_PATH)]  # fmt: skip
    assert command_line.main(arguments, apps_root=project.apps) == 2
    assert ledger_module.DEFAULT_PATH.read_bytes() == before


def test_secret_settings_are_not_sent(project):
    project.config()
    config = app_config.load(project.folder / "app.toml")
    env = {"API_AUTH": "s1", "DATABASE_URL": "db://me:s2@host/x", "CONFIG__MAX_OUTPUT_TOKENS": "8000",
           "SLACK_WEBHOOK": "s3", "PRIVATE_DATA": "s4", "SENTRY_DSN": "s5", "HF_TOKENS": "s6"}
    versions = config.versions | {
        "keys": app_config.Version("keys", project.commits[0], env)
    }
    from dataclasses import replace

    text = check_explain._changed_settings(replace(config, versions=versions), "original", "keys")
    assert not re.search(r"\bs\d|:s\d", text) and "8000" in text


def test_a_tool_argument_with_several_types_has_a_value():
    from foresight.simulated import _value

    assert _value({"type": ["string", "null"]}, "word") is None
    assert _value({"type": ["integer"]}, "word") == 1


# Clock values, the end of a recording, and random differences


def test_a_running_clock_does_not_hide_a_changed_duration(project):
    text = 'import time; FIRST = f"Stop after 30 seconds. It took {time.time_ns()} ms."'
    old = commit(project, AGENT.replace('FIRST = "Look."', text))
    new = commit(project, AGENT.replace('FIRST = "Look."', text.replace("30 seconds", "60 seconds")))
    result, _ = compared(project, old, new)
    assert verdicts(result) == {"a.txt": UNDECIDABLE}
    assert result["jobs"]["a.txt"]["reason"] == "only ids, dates, times or durations differ"


# Asks once more, and goes on to LAST only if the model then calls a tool.
NEW_STEP = AGENT.replace("    reply = send(FIRST, messages)\n", """    send(FIRST, messages)
    messages += [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "more"}]
    reply = send("New step.", messages)
""").replace("send(SECOND, messages)", "send(LAST, messages)").replace(
    'UNUSED = 1', 'LAST = "End."')  # fmt: skip


@pytest.mark.parametrize(("old_text", "new_text", "expected"), [
    ('LAST = "End."', 'LAST = "Another end."', UNDECIDABLE),
    ('"New step."', '"Another step."', CHANGED),
])  # fmt: skip
def test_a_replay_that_runs_out_of_answers_is_not_called_the_same(
    project, old_text, new_text, expected
):
    project.config()
    record(project)
    old = commit(project, NEW_STEP)
    new = commit(project, NEW_STEP.replace(old_text, new_text))
    path = project.folder / "app.toml"
    command(project, "--base", old, "--head", new, config=path)
    result = written(project)
    assert result["method"] == check.REPLAY and verdicts(result) == {"a.txt": expected}
    if expected == UNDECIDABLE:
        assert "recorded answers end" in result["jobs"]["a.txt"]["reason"]
    else:
        assert any("Later steps were not checked" in one for one in result["warnings"])


def test_a_difference_that_later_runs_do_not_repeat_is_undecidable(project):
    counter = project.folder / "counter"
    flip = f"""
import pathlib
seen = pathlib.Path({str(counter)!r})
count = int(seen.read_text()) + 1 if seen.exists() else 1
seen.write_text(str(count))
FIRST = "Heads." if count <= 2 else "Tails."
"""
    old = commit(project, AGENT)
    new = commit(project, AGENT.replace('FIRST = "Look."', flip))
    result, _ = compared(project, old, new)
    assert verdicts(result) == {"a.txt": UNDECIDABLE} and result["jobs"]["a.txt"]["runs"] == 4
    assert counter.read_text() == "4"


def test_a_changed_job_is_run_four_times_with_a_fixed_hash_seed(project):
    seed = 'FIRST = "seed " + os.environ["PYTHONHASHSEED"]'
    old = commit(project, AGENT)
    new = commit(project, AGENT.replace('FIRST = "Look."', seed))
    result, config = compared(project, old, new)
    assert result["jobs"]["a.txt"]["runs"] == 4 and "PYTHONHASHSEED" not in config.shared_env
    assert "4 times on each version" in check_report.limits(result)
    with sqlite3.connect(project.folder / "check.db") as db:
        sent = " ".join(row[0] for row in db.execute("SELECT request_json FROM requests"))
    assert "seed 0" in sent


@pytest.mark.parametrize("files", [
    {"prompts/second_step.md": "new"}, {"agent/README.md": "new"},
    {"src/app/examples/few_shot.yaml": "new"}, {"support-agent.md": "new"},
])  # fmt: skip
def test_a_changed_prompt_file_is_shown_to_the_ai(project, files):
    (project.folder / "repository" / next(iter(files))).parent.mkdir(parents=True, exist_ok=True)
    old = commit(project, AGENT)
    new = commit(project, AGENT, files=files)
    client = Analyst("none")
    result = explained(project, old, new, client)
    assert result["ai"]["status"] == check_explain.ANSWERED
    assert result["ai"]["other_files"] == list(files)
    sent = client.requests[0]
    assert "+new" in sent["messages"][0]["content"] and "cost, price" in sent["system"]


# Costs and records


def test_the_cost_of_the_ai_step_is_what_it_added(project):
    old = commit(project, AGENT)
    new = commit(project, AGENT.replace("Look.", "Look again."))

    def total():
        ledger = ledger_module.Ledger(project.folder / "ai.db")
        try:
            return ledger.amount_used()
        finally:
            ledger.close()

    cost = explained(project, old, new, Analyst())["ai"]["cost"]
    assert cost == total() > 0
    assert explained(project, old, new, Analyst())["ai"]["cost"] == 0  # A saved answer.

    newer = commit(project, AGENT.replace("Look.", "Look once more."))
    client = SimulatedClaude(reply="not JSON")
    spent = explained(project, old, newer, client)["ai"]["cost"]
    assert len(client.requests) == 2 and spent == total() - cost > 0


def test_only_failed_runs_of_one_number_and_version_are_forgotten(tmp_path):
    database = tmp_path / "runs.db"
    rows = [("v1", "a", 1, "broke"), ("v1", "b", 1, None),
            ("v1", "a", 2, "broke"), ("v2", "a", 1, "broke")]  # fmt: skip
    find_run(database, "app", "v1", "a", 1)  # Makes the table.
    for version, job, number, problem in rows:
        _save(database, Run("app", version, job, number, "c", "h", "now", problem=problem))
    forget_problem_runs(database, "app", "v1", 1)
    left = [row for row in rows if find_run(database, "app", *row[:3])]
    assert left == rows[1:]
    with pytest.raises(ValueError, match="main database"):
        forget_problem_runs(ledger_module.DEFAULT_PATH, "app", "v1", 1)


@pytest.mark.parametrize("target", ["check.db", "other.db", "same"])
def test_a_report_never_overwrites_a_database_or_the_other_report(project, target):
    project.config()
    sqlite3.connect(project.folder / "other.db").execute("CREATE TABLE t (x)").connection.close()
    before = (project.folder / "other.db").read_bytes()
    path = str(project.folder / ("out.txt" if target == "same" else target))
    markdown = path if target == "same" else str(project.folder / "out.md")
    arguments = ["check", "--config", str(project.folder / "app.toml"), "--original", "original",
                 "--changed", "changed", "--check-db", str(project.folder / "check.db"),
                 "--json", path, "--markdown", markdown]  # fmt: skip
    assert command_line.main(arguments, apps_root=project.apps) == 2
    assert not (project.folder / "check.db").exists()  # Refused before any work.
    assert (project.folder / "other.db").read_bytes() == before


# Fixed ids, and values that vary in one version only


@pytest.mark.parametrize(("old_id", "new_id"), [
    ("11111111-2222-3333-4444-555555555555", "99999999-2222-3333-4444-555555555555"),
    ("tmpabcd1234", "tmpwxyz9876"),
])  # fmt: skip
def test_a_changed_fixed_id_is_not_called_the_same(project, old_id, new_id):
    old = commit(project, AGENT.replace("Look.", f"Use {old_id}."))
    new = commit(project, AGENT.replace("Look.", f"Use {new_id}."))
    assert verdicts(compared(project, old, new)[0]) == {"a.txt": UNDECIDABLE}


def test_a_random_id_is_left_out(project):
    random = AGENT.replace('FIRST = "Look."', 'import uuid; FIRST = f"Use {uuid.uuid4()}."')
    old = commit(project, random)
    new = commit(project, random + "# changed\n")
    assert verdicts(compared(project, old, new)[0]) == {"a.txt": SAME}


@pytest.mark.parametrize("running_first", [True, False])
def test_a_running_time_replaced_by_a_fixed_one_is_undecidable(project, running_first):
    running = AGENT.replace('FIRST = "Look."', 'import time; FIRST = f"took {time.time_ns()} ms"')
    fixed = AGENT.replace("Look.", "took 5 ms")
    old, new = (running, fixed) if running_first else (fixed, running)
    result, _ = compared(project, commit(project, old), commit(project, new))
    assert verdicts(result) == {"a.txt": UNDECIDABLE} and result["jobs"]["a.txt"]["runs"] == 4


def test_a_short_duration_that_sometimes_differs_is_left_out(project):
    counter = project.folder / "counter"
    varying = f"""
import pathlib
seen = pathlib.Path({str(counter)!r})
count = int(seen.read_text()) + 1 if seen.exists() else 1
seen.write_text(str(count))
FIRST = "in 0.01s" if count % 2 else "in 0.02s"
"""
    old = commit(project, AGENT.replace("Look.", "in 0.01s"))
    new = commit(project, AGENT.replace('FIRST = "Look."', varying))
    assert verdicts(compared(project, old, new)[0]) == {"a.txt": SAME}
