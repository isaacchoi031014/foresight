import json

import pytest

from foresight.importers.tau2 import GREETING, read_tau2
from foresight.locked import LockedApplication


def agent(tokens_in, tokens_out):
    return {
        "role": "assistant",
        "content": "x",
        "tool_calls": None,
        "usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out},
    }


GREETING_MESSAGE = {"role": "assistant", "content": GREETING, "tool_calls": None, "usage": None}
CUSTOMER = {"role": "user", "content": "hello", "usage": {"prompt_tokens": 9, "completion_tokens": 9}}


def run(task_id="t1", trial=0, messages=None, reason="user_stop"):
    if messages is None:
        messages = [GREETING_MESSAGE, CUSTOMER, agent(10, 2), {"role": "tool"}, agent(20, 3)]
    return {"task_id": task_id, "trial": trial, "termination_reason": reason, "messages": messages}


def write(tmp_path, runs, task_ids=("t1",), domain="shop"):
    data = {
        "info": {
            "environment_info": {"domain_name": domain},
            "agent_info": {"llm": "model-x"},
        },
        "tasks": [{"id": task_id} for task_id in task_ids],
        "simulations": runs,
    }
    path = tmp_path / "results.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_only_the_agent_requests_are_read(tmp_path):
    [trace] = read_tau2(write(tmp_path, [run()]), version="original")
    assert (trace.app, trace.version, trace.job_id, trace.run) == ("shop", "original", "t1", 0)
    assert [(c.model, c.input_tokens, c.output_tokens, c.order) for c in trace.calls] == [
        ("model-x", 10, 2, 1),
        ("model-x", 20, 3, 2),
    ]
    assert trace.ended_early is None


@pytest.mark.parametrize("reason, ended", [("agent_stop", None), ("max_steps", "max_steps")])
def test_how_a_run_ended(tmp_path, reason, ended):
    [trace] = read_tau2(write(tmp_path, [run(reason=reason)]), version="v")
    assert trace.ended_early == ended


@pytest.mark.parametrize(
    "messages",
    [
        [{"role": "assistant", "content": "Something else", "usage": None}],
        [CUSTOMER, GREETING_MESSAGE],  # The greeting text, but not first.
        [GREETING_MESSAGE | {"tool_calls": [{}]}],
    ],
)
def test_missing_token_counts_are_an_error(tmp_path, messages):
    with pytest.raises(ValueError, match="no token counts"):
        read_tau2(write(tmp_path, [run(messages=messages)]), version="v")


def test_incomplete_token_counts_and_an_empty_file_are_errors(tmp_path):
    messages = [agent(1, 1) | {"usage": {"prompt_tokens": 1}}]
    with pytest.raises(ValueError, match="incomplete token counts"):
        read_tau2(write(tmp_path, [run(messages=messages)]), version="v")
    with pytest.raises(ValueError, match="no runs"):
        read_tau2(write(tmp_path, []), version="v")


def test_zero_input_tokens_count_as_no_token_count(tmp_path):
    runs = [run(messages=[agent(0, 5), agent(0, 0), agent(7, 0)])]
    with pytest.raises(ValueError, match="2 request.*zero input tokens"):
        read_tau2(write(tmp_path, runs), version="v")
    # Zero output is accepted, and the customer's counts are not looked at.
    customer = {"role": "user", "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
    [trace] = read_tau2(write(tmp_path, [run(messages=[customer, agent(7, 0)])]), version="v")
    assert len(trace.calls) == 1


def test_every_job_needs_the_same_number_of_runs(tmp_path):
    runs = [run("t1", 0), run("t1", 1), run("t2", 0)]
    with pytest.raises(ValueError, match="different numbers of runs"):
        read_tau2(write(tmp_path, runs, ("t1", "t2")), version="v")
    # A job with no run at all counts too.
    with pytest.raises(ValueError, match="different numbers of runs"):
        read_tau2(write(tmp_path, [run()], ("t1", "t2")), version="v")


def test_unexpected_runs_are_errors(tmp_path):
    with pytest.raises(ValueError, match="not in the task list"):
        read_tau2(write(tmp_path, [run("t9")]), version="v")
    with pytest.raises(ValueError, match="listed twice"):
        read_tau2(write(tmp_path, [run(), run()]), version="v")


@pytest.mark.parametrize("domain", ["telecom", "telecom-workflow"])
def test_locked_domains_are_refused_unless_allowed(tmp_path, domain):
    path = write(tmp_path, [run()], domain=domain)
    with pytest.raises(LockedApplication):
        read_tau2(path, version="v")
    assert read_tau2(path, version="v", allow_locked=True)[0].app == domain
