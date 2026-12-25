"""A whole simulated campaign with three small applications. Nothing is paid."""

import hashlib
import json
import os
import signal
import sqlite3
import sys

import pytest

from foresight import confine, ledger as ledger_module
from foresight.simulated import SimulatedClaude
from foresight.trace import Call, Trace
from test_app_integration import (  # noqa: F401  (the fixture applies here too)
    git,
    http_error,
    nothing_outside_the_test_folder,
)
from validation import campaign, real_apps as grader
import anthropic

# An application that sends one request, or as many as its job file says.
APP = """
import json, os, sys, urllib.request
job = open(sys.argv[1]).read()
for step in range(int(job.split()[0])):
    body = {"model": os.environ["MODEL"].removeprefix("anthropic/"), "max_tokens": 500,
            "system": SYSTEM, "messages": [{"role": "user", "content": f"{job} {step}"}]}
    request = urllib.request.Request(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages",
                                     json.dumps(body).encode())
    urllib.request.urlopen(request).read()
with open(sys.argv[2] + "/result.json", "w") as out:
    out.write(json.dumps({"tests_pass": True}))
"""

CONFINED = confine.available()
RULES = grader.Rules(jobs=6, job_limit=30, block=2, check=2, repeat=2)


class Project:
    def __init__(self, folder):
        self.folder = folder
        (folder / "apps" / "gptme").mkdir(parents=True)
        repository = folder / "repository"
        repository.mkdir()
        git(repository, "init", "--quiet")
        commits = []
        for system in ("Review.", "Review, and offer a fix. " * 20):
            (repository / "app.py").write_text(f"SYSTEM = {system!r}\n{APP}")
            git(repository, "add", "app.py")
            git(repository, "commit", "--quiet", "-m", "version")
            commits.append(git(repository, "rev-parse", "HEAD"))
        profile = (grader.validation.PROJECT / "apps" / "confined.sb").read_text()
        (folder / "apps" / "confined.sb").write_text(profile)
        self.apps = {}
        for name, app in grader.APPS.items():
            self.apps[name] = app
            jobs = folder / f"jobs-{name}"
            jobs.mkdir()
            listed = []
            for number in range(1, 9):
                text = f"{1 if app.rehearsal else 2 + number % 3} job {number} of {name} " * 3
                (jobs / f"{number}.txt").write_text(text)
                listed.append({"job": f"{number}.txt", "rank": number,
                               "sha256": hashlib.sha256(text.encode()).hexdigest()})
            (folder / app.jobs_file).write_text(json.dumps(listed))
            code, model = app.changes
            confined = 'sandbox_profile = "confined.sb"\n' if app.confined and CONFINED else ""
            run = json.dumps([os.path.realpath(sys.executable), "{source}/app.py", "{input}",
                              "{output_dir}"])  # fmt: skip
            (folder / app.config).write_text(
                f'name = "{name}"\nrepository = "../repository"\n'
                f'install = [{json.dumps(sys.executable)}, "-c", "pass"]\nrun = {run}\n'
                f"time_limit_seconds = 60\n{confined}"
                f'[jobs]\nfolder = "../jobs-{name}"\npattern = "*.txt"\n'
                f'[env]\n{app.model_setting} = "claude-sonnet-5-5"\nMODEL = "claude-sonnet-5-5"\n'
                f'[versions.original]\ncommit = "{commits[0]}"\n'
                f'[versions.{code}]\ncommit = "{commits[1]}"\n'
                f'[versions.{model}]\ncommit = "{commits[0]}"\n'
                f'env = {{ {app.model_setting} = "claude-opus-5-5", MODEL = "claude-opus-5-5" }}\n'
            )
        if not CONFINED:
            self.apps["gptme"] = grader.App(
                **{**grader.APPS["gptme"].__dict__, "confined": False}
            )
        self.client = SimulatedClaude()
        self.paths = grader.Paths.simulated(folder, folder / "campaign")
        self.said = []

    def setup(self, **changes):
        return campaign.Setup(
            **{"apps": self.apps, "paths": self.paths, "rules": RULES,
               "client": lambda config: self.client, "apps_root": self.folder / "installed",
               "workers": 2, "pauses": (0, 0), "hold": 0} | changes
        )  # fmt: skip

    def planned(self):
        campaign.check(self.setup(), "3", self.said.append)
        return campaign.limit(self.setup(), self.said.append)

    def run(self, plan):
        return campaign.run(self.setup(), plan["limit_dollars"], self.said.append)

    def progress(self):
        return json.loads(self.paths.progress.read_text())


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


def sent(project):
    return len(project.client.requests)


def test_a_whole_campaign_with_a_stop_and_a_resume(project, capsys):
    plan = project.planned()
    assert plan["apps"] == list(grader.APPS) and plan["repeat"] and plan["factor"] == 1.5
    assert "$" in project.said[-3]  # The limit is shown; it is needed for the approval.

    # The key stops working: three jobs in a row are refused, and the run stops.
    before = sent(project)
    working = project.client.create
    answered = []

    def fail_after_four(**request):
        if len(answered) >= 4:
            raise http_error(anthropic.AuthenticationError, 401)
        answered.append(1)
        return working(**request)

    project.client.create = fail_after_four
    assert project.run(plan) == 1
    stopped = project.progress()
    assert "jobs in a row failed: the provider answered HTTP 401" in stopped["stopped"]
    assert not stopped["done"] and not stopped["limit_reached"]

    project.client.create = working
    assert project.run(plan) == 0
    state = project.progress()
    assert state["done"] and state["stopped"] is None
    for name, app in project.apps.items():
        counts = state["counts"][name]
        assert set(counts) == {*app.versions, "repeat"}
        full = {"complete": 6, "counted": 6, "of": 6, "held": 0, "time_limit_after_waiting": 0}
        assert all(counts[v] == full for v in app.versions)
        assert counts["repeat"]["complete"] == 2
    assert not any(word in json.dumps(state) for word in ("cost", "billed"))
    money = [key for key, value in state.items() if "$" in str(value)]
    assert money == ["total_spent", "main_run_spent", "main_run_limit"]

    # Every request was paid once, also across the stop.
    ledger = ledger_module.Ledger(project.paths.main_db)
    rows = ledger._db.execute(
        "SELECT request_key, COUNT(*) AS n FROM requests WHERE status = 'completed'"
        " GROUP BY request_key HAVING n > 1"
    ).fetchall()
    ledger.close()
    assert rows == [] and sent(project) > before

    # Starting again runs and pays nothing.
    before = sent(project)
    assert project.run(plan) == 0 and sent(project) == before

    with pytest.raises(campaign.Stopped, match="No application was left out"):
        campaign.extend(project.setup())
    project.paths.plan_2.write_text(json.dumps(
        {"apps": [], "repeat": False, "jobs": {}, "versions": {}}
    ))
    assert grade(project) == 0, capsys.readouterr().err
    saved = json.loads((project.paths.results / "three-apps-result.json").read_text())
    assert all("seeds" in result for result in saved["apps"].values())


def test_an_interrupted_run_goes_on_where_it_stopped(project):
    plan = project.planned()
    working = project.client.create
    answered = []

    def interrupted(**request):
        answered.append(1)
        if len(answered) == 5:
            os.kill(os.getpid(), signal.SIGINT)  # As Ctrl-C would.
        return working(**request)

    project.client.create = interrupted
    try:
        assert project.run(plan) == 1
    except KeyboardInterrupt:
        pass
    state = project.progress()
    assert not state["done"] and state["stopped"] == "interrupted"
    project.client.create = working
    assert project.run(plan) == 0


def test_the_spending_limit_ends_the_run(project):
    plan = project.planned()
    plan["limit_dollars"] = "0.030000"
    project.paths.plan.write_text(json.dumps(plan))
    assert project.run(plan) == 1
    state = project.progress()
    assert state["limit_reached"] and state["stopped"] == "the spending limit was reached"
    ledger = ledger_module.Ledger(project.paths.main_db)
    assert ledger.amount_used(campaign.MAIN_EXPERIMENT) <= 30_000_000
    ledger.close()


def test_the_approved_amount_must_be_the_plans(project):
    plan = project.planned()
    with pytest.raises(campaign.Stopped, match="disagree"):
        campaign.run(project.setup(), "1.0")
    with pytest.raises(campaign.Stopped, match="chosen only once"):
        campaign.limit(project.setup())
    path = project.folder / grader.APPS["paper-qa"].config
    path.write_text(path.read_text().replace("[env]\n", '[env]\nEXTRA = "1"\n'))
    with pytest.raises(campaign.Stopped, match="changed after the plan"):
        project.run(plan)


def test_the_cost_check_may_use_at_most_three_dollars(project):
    with pytest.raises(campaign.Stopped, match="at most"):
        campaign.check(project.setup(), "3.01")
    assert not project.client.requests


def test_an_application_that_must_be_confined_needs_a_profile(project):
    path = project.folder / grader.APPS["gptme"].config
    path.write_text(path.read_text().replace('sandbox_profile = "confined.sb"\n', ""))
    apps = project.apps | {"gptme": grader.APPS["gptme"]}
    with pytest.raises(campaign.Stopped, match="not run unconfined"):
        campaign.check(project.setup(apps=apps), "3")
    assert not project.client.requests


def test_the_experiment_gets_smaller_in_the_fixed_order():
    parts = {"original": 1.0, "change": 1.0, "model-change": 2.0, "repeat": 1.0}
    found = {name: dict(parts) for name in grader.APPS}
    found["gptme"] = {k: 2 * v for k, v in parts.items()}

    def choose(remaining):
        chosen = campaign.choose(grader.APPS, found, remaining)
        return chosen and (len(chosen["apps"]), chosen["repeat"], chosen["factor"],
                           chosen["estimate"])  # fmt: skip

    # With repeat 20, without it 16; without gptme 8.
    assert choose(30) == (3, True, 1.5, 20)
    assert choose(29.9) == (3, False, 1.5, 16)
    assert choose(23.9) == (3, False, 1.25, 16)
    assert choose(19.9) == (2, False, 1.25, 8)
    assert campaign.choose(grader.APPS, found, 19.9)["apps"] == ["pr-agent", "paper-qa"]
    assert choose(9.9) is None


def test_estimates_of_an_agent_by_hand(project):
    campaign.check(project.setup(), "3", project.said.append)
    app = project.apps["paper-qa"]
    found = campaign.estimates(project.setup(), app)
    config = campaign._config(project.setup(), app)
    jobs = grader.job_list(app, project.folder, config, RULES)
    runs = grader.read_runs(project.paths.main_db, config, "original",
                            grader.check_jobs(jobs, RULES))  # fmt: skip
    mean = sum(s.used_cost for s in runs.values()) / 2
    assert found == {"original": mean * 6, "release": mean * 6, "model-change": mean * 12,
                     "repeat": mean * 2}  # fmt: skip


def test_paying_needs_the_flag_and_the_ledger(tmp_path, capsys):
    (tmp_path / "apps").mkdir()
    assert campaign.main(["run", "--approved-dollars", "1"], project=tmp_path) == 2
    assert "--paid" in capsys.readouterr().err
    assert campaign.main(["check", "--paid", "--approved-dollars", "3"], project=tmp_path) == 2
    assert "earlier spending" in capsys.readouterr().err


def test_the_limit_is_twice_the_estimate(project):
    plan = project.planned()
    assert float(plan["limit_dollars"]) == pytest.approx(
        2 * float(plan["estimate_dollars"]), abs=2e-6
    )


def test_the_first_version_changes_from_block_to_block_and_repeat_runs_last(
    project, monkeypatch
):
    plan = project.planned()
    calls = []
    run_jobs = campaign.Runner.run_jobs

    def record(runner, version, jobs, **options):
        calls.append((runner._config.name, version, options.get("run_number", 1)))
        return run_jobs(runner, version, jobs, **options)

    monkeypatch.setattr(campaign.Runner, "run_jobs", record)
    assert project.run(plan) == 0
    expected = []
    for name, app in project.apps.items():
        a, b, c = app.versions
        expected += [(name, v, 1) for v in (a, b, c, b, c, a, c, a, b)]
    expected += [(name, "original", 2) for name in project.apps]
    assert calls == expected


def test_spending_shown_moves_only_after_a_whole_block(project):
    plan = project.planned()
    working = project.client.create
    answered = []

    def refuse_later(**request):
        answered.append(1)
        if len(answered) > 3:  # In the middle of the first block.
            raise http_error(anthropic.AuthenticationError, 401)
        return working(**request)

    before = campaign._used(project.paths.main_db)
    project.client.create = refuse_later
    assert project.run(plan) == 1
    assert campaign._used(project.paths.main_db) > before
    shown = project.progress()["total_spent"]
    assert shown == campaign.format_dollars(before)
    assert project.run(plan) == 1  # A restart does not reveal it either.
    assert project.progress()["total_spent"] == shown


def test_the_cost_check_names_problems_and_shows_no_cost_per_application(project):
    working = project.client.create

    def refused(**request):
        raise http_error(anthropic.BadRequestError, 400)

    project.client.create = refused
    campaign.check(project.setup(), "3", project.said.append)
    project.client.create = working
    text = "\n".join(project.said)
    assert "0 of 2 jobs count; application errors: 0" in text
    assert ".txt: the provider answered HTTP 400" in text
    assert [line for line in project.said if "$" in line] == [project.said[-1]]


def test_pr_agents_estimate_by_hand(tmp_path, monkeypatch):
    """Two jobs of 1,000 and 3,000 characters; the changed prompt doubles both."""
    app = grader.PR_AGENT
    jobs = {"a": "h", "b": "h"}
    chars = {"original": {"a": 1_000, "b": 3_000}, "prompt-change": {"a": 2_000, "b": 6_000}}

    class Saved:
        counts = True

        def __init__(self, size):
            self.requests = [{"messages": [{"role": "user", "content": "x" * size}]}]
            call = Call("claude-sonnet-5-5", size // 2, 100, 1)  # Half a token a character.
            self.trace = Trace("pr-agent", "original", "a", 1, (call,))

    class Config:
        def version(self, name):
            model = "claude-opus-5-5" if name == "model-change" else "claude-sonnet-5-5"
            return type("V", (), {"env": {"CONFIG__MODEL": f"anthropic/{model}"}})

    monkeypatch.setattr(campaign, "_config", lambda setup, app: Config())
    monkeypatch.setattr(campaign, "job_list", lambda *args: jobs)
    monkeypatch.setattr(campaign, "read_runs", lambda *args: {"a": Saved(1_000)})
    monkeypatch.setattr(
        campaign, "rehearse",
        lambda *args, **options: {
            v: {j: Saved(n) for j, n in chars.get(v, chars["original"]).items()}
            for v in app.versions
        },
    )  # fmt: skip
    setup = campaign.Setup(
        {app.name: app}, grader.Paths.simulated(tmp_path, tmp_path), RULES, None
    )
    # Output of a job: 100 tokens, doubled for the changed prompt.
    assert campaign.estimates(setup, app) == {
        "original": 4_000 * 0.5 * 2_000 + 2 * 100 * 10_000,
        "prompt-change": 8_000 * 0.5 * 2_000 + 2 * 200 * 10_000,
        "model-change": 4_000 * 0.5 * 4_000 + 2 * 100 * 20_000,
        "repeat": 4_000 * 0.5 * 2_000 + 2 * 100 * 10_000,
    }


def test_no_limit_while_a_job_of_the_cost_check_is_incomplete(project):
    campaign.check(project.setup(), "3", project.said.append)
    with sqlite3.connect(project.paths.main_db) as db:
        db.execute("UPDATE app_runs SET cut_short = 1 WHERE app = 'gptme'")
    with pytest.raises(campaign.Stopped, match="not complete: gptme"):
        campaign.limit(project.setup())
    with sqlite3.connect(project.paths.main_db) as db:
        db.execute("UPDATE app_runs SET cut_short = 0")
        db.execute("UPDATE app_runs SET counted = 0 WHERE app = 'gptme'"
                   " AND job_id = (SELECT MIN(job_id) FROM app_runs WHERE app = 'gptme')")
    campaign.limit(project.setup(), project.said.append)
    assert any(line.startswith("Does not count") for line in project.said)


def test_jobs_refused_as_invalid_are_run_again_only_with_the_option(project):
    plan = project.planned()
    working = project.client.create

    def refused(**request):
        raise http_error(anthropic.BadRequestError, 400)

    project.client.create = refused
    assert project.run(plan) == 1
    assert "rejected as invalid" in project.progress()["stopped"]
    project.client.create = working
    assert project.run(plan) == 0
    first = project.progress()["counts"]["pr-agent"]["original"]
    assert first["complete"] == 6 and first["counted"] < 6
    assert campaign.run(
        project.setup(), plan["limit_dollars"], project.said.append, retry_invalid=True
    ) == 0
    assert all(
        c["counted"] == c["of"] for app in project.progress()["counts"].values()
        for c in app.values()
    )


def test_the_cost_check_can_run_refused_jobs_again(project):
    working = project.client.create

    def refused(**request):
        raise http_error(anthropic.BadRequestError, 400)

    project.client.create = refused
    campaign.check(project.setup(), "3", project.said.append)
    project.client.create = working
    campaign.check(project.setup(), "3", project.said.append)
    assert not project.client.requests  # No automatic repeat.
    campaign.check(project.setup(), "3", project.said.append, retry_invalid=True)
    assert "pr-agent: 2 of 2 jobs count; application errors: 0" in project.said


def without_paper_qa(monkeypatch):
    """Make the first plan leave PaperQA out, as the real one did."""
    def choose(apps, found, remaining):
        names = ["pr-agent", "gptme"]
        estimate = sum(campaign._sum(found[n], False) for n in names)
        return {"apps": names, "repeat": False, "factor": 1.25, "estimate": estimate}

    monkeypatch.setattr(campaign, "choose", choose)


def grade(project):
    return grader.main(
        ["--grade", "--simulated", str(project.paths.plan.parent), "--workers", "1"],
        project=project.folder, apps=project.apps, rules=RULES, repetitions=5,
    )  # fmt: skip


def test_the_left_out_application_is_run_as_an_extension(project, monkeypatch, capsys):
    without_paper_qa(monkeypatch)
    plan = project.planned()
    assert plan["apps"] == ["pr-agent", "gptme"] and plan["left_out"] == ["paper-qa"]
    with pytest.raises(campaign.Stopped, match="not complete"):
        campaign.extend(project.setup())
    assert project.run(plan) == 0
    first_progress = project.paths.progress.read_text()
    assert grade(project) == 2 and "not decided yet" in capsys.readouterr().err

    before = sent(project)
    assert campaign.extend(project.setup(), project.said.append) is True
    assert sent(project) == before  # Deciding sends nothing.
    second = json.loads(project.paths.plan_2.read_text())
    assert second["apps"] == ["paper-qa"] and second["repeat"] is False
    assert float(second["limit_dollars"]) == pytest.approx(
        2 * float(second["estimate_dollars"]), abs=2e-6
    )
    with pytest.raises(campaign.Stopped, match="only once"):
        campaign.extend(project.setup())
    assert grade(project) == 2 and "has not ended" in capsys.readouterr().err

    setup = campaign.extension(project.setup())
    with pytest.raises(campaign.Stopped, match="disagree"):
        campaign.run(setup, plan["limit_dollars"])
    assert campaign.run(setup, second["limit_dollars"], project.said.append) == 0
    assert project.paths.progress.read_text() == first_progress
    state = json.loads(project.paths.progress_2.read_text())
    assert state["done"] and set(state["counts"]) == {"paper-qa"}
    ledger = ledger_module.Ledger(project.paths.main_db)
    spent = ledger.amount_used(campaign.EXTENSION_EXPERIMENT)
    assert 0 < spent <= float(second["limit_dollars"]) * 1e9
    ledger.close()

    assert grade(project) == 0, capsys.readouterr().err
    saved = json.loads((project.paths.results / "three-apps-result.json").read_text())
    assert all("seeds" in result for result in saved["apps"].values())


def test_an_extension_that_does_not_fit_is_refused_and_has_no_result(project, monkeypatch):
    without_paper_qa(monkeypatch)
    assert project.run(project.planned()) == 0
    used = campaign._used(project.paths.main_db)
    monkeypatch.setattr(ledger_module, "HARD_LIMIT", used + 1_000_000)
    assert campaign.extend(project.setup(), project.said.append) is False
    assert any(line.startswith("NO") for line in project.said)
    second = json.loads(project.paths.plan_2.read_text())
    with pytest.raises(campaign.Stopped, match="no application"):
        campaign.run(campaign.extension(project.setup()), second["limit_dollars"])
    assert grade(project) == 0
    saved = json.loads((project.paths.results / "three-apps-result.json").read_text())
    assert "left out" in saved["apps"]["paper-qa"]["no_result"] and not saved["passed"]


def test_no_extension_after_a_first_run_that_the_limit_ended(project, monkeypatch):
    without_paper_qa(monkeypatch)
    plan = project.planned()
    plan["limit_dollars"] = "0.030000"
    project.paths.plan.write_text(json.dumps(plan))
    assert project.run(plan) == 1
    assert campaign.extend(project.setup(), project.said.append) is False


def test_the_extension_needs_1_1_times_its_estimate_and_is_capped(project, monkeypatch):
    without_paper_qa(monkeypatch)
    assert project.run(project.planned()) == 0
    assert campaign.extend(project.setup(), project.said.append) is True
    estimate = float(json.loads(project.paths.plan_2.read_text())["estimate_dollars"]) * 1e9
    used = campaign._used(project.paths.main_db)
    for remaining, fits in ((1.1 * estimate - 2_000, False), (1.1 * estimate + 2_000, True)):
        project.paths.plan_2.unlink()
        monkeypatch.setattr(ledger_module, "HARD_LIMIT", used + round(remaining))
        assert campaign.extend(project.setup(), project.said.append) is fits
    second = json.loads(project.paths.plan_2.read_text())
    # Less than twice the estimate remains, so that is the limit (rounded down).
    limit = float(second["limit_dollars"]) * 1e9
    assert limit == pytest.approx(round(remaining), abs=1_000) and limit <= round(remaining)
    assert limit < 2 * estimate
