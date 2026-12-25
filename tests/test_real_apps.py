"""Tests of the grader for the three external applications, on artificial runs.

Nothing is run or paid.
"""

import hashlib
import json
import math
import sqlite3

import numpy as np
import pytest

from foresight import app_config, ledger as ledger_module
from foresight.predictor import JobEstimate
from foresight.prices import cost_of
from foresight.runner import Run, _save, database_lock, find_run
from validation import real_apps as grader

APPS = grader.APPS
SONNET, OPUS = "claude-sonnet-5-5", "claude-opus-5-5"
RULES = grader.Rules()


class World:
    """Configurations, job files, job lists, a plan and two databases."""

    def __init__(self, folder):
        self.folder = folder
        self.saves = 0
        self.paths = grader.Paths.real(folder)
        (folder / "apps").mkdir()
        self.configs, self.jobs = {}, {}
        for app in APPS.values():
            jobs_folder = folder / f"jobs-{app.name}"
            jobs_folder.mkdir()
            listed = []
            for repo in range(10):
                for rank in range(1, 11):
                    name = f"j{repo}-{rank}"
                    (jobs_folder / name).write_text(name)
                    number = rank if app.by_rank else repo * 10 + rank
                    listed.append({"job": name, "rank": number,
                                   "sha256": hashlib.sha256(name.encode()).hexdigest()})
            (folder / app.jobs_file).write_text(json.dumps(listed))
            versions = "".join(
                f'[versions.{name}]\ncommit = "{number}{"0" * 39}"\n'
                + (f'env = {{ {app.model_setting} = "anthropic/{OPUS}" }}\n'
                   if name == "model-change" else "")
                for number, name in enumerate(app.versions, start=1)
            )
            (folder / app.config).write_text(
                f'name = "{app.name}"\nrepository = "r"\ninstall = ["x"]\nrun = ["x"]\n'
                f'time_limit_seconds = 1\n[jobs]\nfolder = "../jobs-{app.name}"\n'
                f'pattern = "j*"\n[env]\n{app.model_setting} = "anthropic/{SONNET}"\n{versions}'
            )
            config = app_config.load(folder / app.config)
            self.configs[app.name] = config
            self.jobs[app.name] = grader.job_list(app, folder, config, RULES)
        self.plan()

    def plan(self, apps=tuple(APPS), extension=(), repeat=True):
        for path, names, again in (
            (self.paths.plan, apps, repeat), (self.paths.plan_2, extension, False)
        ):
            path.write_text(json.dumps({
                "apps": list(names),
                "repeat": again,
                "jobs": {n: list(self.jobs[n]) for n in names},
                "versions": {
                    n: {v: self.configs[n].label(v) for v in APPS[n].versions} for n in names
                },
            }))

    def save(self, database, name, version, job, calls, *, run=1, counted=True, problem=None,
             cut_short=False, result=None):  # fmt: skip
        """Save a run. calls holds (characters, input tokens, output tokens)."""
        label, checksum = self.configs[name].label(version), self.jobs[name][job]
        model = OPUS if version == "model-change" else SONNET
        keys = []
        ledger = ledger_module.Ledger(database)
        for step, (characters, tokens_in, tokens_out) in enumerate(calls, start=1):
            self.saves += 1  # A later save of the same run replaces it.
            key = f"{self.saves}"
            cost = cost_of(model, tokens_in, tokens_out)
            request = {"model": model, "max_tokens": 8_000,
                       "messages": [{"role": "user", "content": "x" * characters}]}  # fmt: skip
            row = ledger.reserve(
                amount=cost, experiment="t", experiment_limit=ledger_module.HARD_LIMIT,
                app_type=name, job_id=job, app_version=f"{label}/{checksum[:12]}",
                run_number=run, step=step, request_key=key, request_model=model,
                request_json=json.dumps(request),
            )  # fmt: skip
            ledger.mark_completed(
                row, cost=cost, input_tokens=tokens_in, output_tokens=tokens_out,
                response_json=json.dumps({"id": "m", "stop_reason": "end_turn"}),
            )  # fmt: skip
            keys.append(key)
        ledger.close()
        find_run(database, name, label, job, run)  # Makes the table.
        _save(database, Run(
            name, label, job, run, "c", checksum, "start", "end", 0, False, problem,
            counted and not cut_short, len(calls), tuple(keys), "", counted, cut_short,
            result=result,
        ))  # fmt: skip

    def fill(self, apps=tuple(APPS), noise=0.1):
        """Every job on every version, a repeat, and PR-Agent's rehearsals."""
        rng = np.random.default_rng(0)
        for name in apps:
            app = APPS[name]
            again = grader.repeat_jobs(self.jobs[name], RULES)
            for job in self.jobs[name]:
                characters = int(rng.integers(2_000, 20_000))
                output = int(rng.integers(100, 400))
                for version in app.versions:
                    size = characters + 100 * (version == app.changes[0])
                    longer = 1.0 if version == "original" else 1.6
                    out = int(output * longer * rng.normal(1, noise))
                    result = '{"tests_pass": true}' if name == "gptme" else None
                    self.save(self.paths.main_db, name, version, job, [(size, size // 4, out)],
                              result=result)  # fmt: skip
                    if app.rehearsal:
                        self.save(self.paths.rehearsal_db, name, version, job,
                                  [(size, size // 4, 5)])  # fmt: skip
                if job in again:
                    self.save(self.paths.main_db, name, "original", job,
                              [(characters, characters // 4, output + 7 * len(job))], run=2)

    def done(self, **state):
        self.paths.progress.parent.mkdir(parents=True, exist_ok=True)
        self.paths.progress.write_text(json.dumps({"done": True} | state))

    def run(self, *arguments, repetitions=10):
        return grader.main(
            [*arguments, "--workers", "1"], project=self.folder, repetitions=repetitions
        )

    def result(self):
        return json.loads((self.paths.results / "three-apps-result.json").read_text())


@pytest.fixture
def world(tmp_path, monkeypatch):
    connect = sqlite3.connect

    def fast(*args, **options):  # These databases need not survive a power cut.
        db = connect(*args, **options)
        db.execute("PRAGMA synchronous = OFF")
        return db

    monkeypatch.setattr(sqlite3, "connect", fast)
    monkeypatch.setattr(ledger_module, "DEFAULT_PATH", tmp_path / "main.db")
    return World(tmp_path)


def test_all_three_are_graded_once_and_saved_before_shown(world, capsys):
    world.fill()
    world.done()
    before = world.paths.main_db.read_bytes()
    assert world.run("--grade") == 0
    assert world.paths.main_db.read_bytes() == before  # The main database is only read.
    text, saved = capsys.readouterr().out, world.result()
    assert "OVERALL RESULT" in text and "Claim about connection: yes" in text
    assert set(saved["apps"]) == set(APPS)
    for name, result in saved["apps"].items():
        official = result["seeds"]["0"]["results"]
        assert set(official) == set(APPS[name].changes)
        assert official[APPS[name].changes[0]]["methods"]["v2"]["jobs"] == 30
        assert len(result["repeat_costs"]) == 30 and result["chance"] > 0
        figures = result["version_figures"]["original"]
        assert figures["billed"] == figures["graded"] > 0
    assert saved["apps"]["gptme"]["version_figures"]["release"]["solved"] == 1.0
    rules = {e["rule"] for e in saved["apps"]["paper-qa"]["estimates"]["release"].values()}
    assert rules == {"original tokens"}
    assert world.run("--grade") == 2
    assert "already saved" in capsys.readouterr().err


def test_the_lists_hold_60_jobs_by_rank_or_in_a_random_order(world):
    by_rank = list(world.jobs["pr-agent"])
    assert [job.split("-")[1] for job in by_rank[:11]] == ["1"] * 10 + ["2"]
    assert {int(job.split("-")[1]) for job in by_rank} == set(range(1, 7))
    order = np.random.default_rng(0).permutation(100)
    assert list(world.jobs["gptme"])[:3] == [f"j{i // 10}-{i % 10 + 1}" for i in order[:3]]
    drawn = grader.check_jobs(world.jobs["gptme"], RULES)
    assert len(drawn) == 5 and set(drawn) <= set(world.jobs["gptme"])
    assert len(grader.repeat_jobs(world.jobs["gptme"], RULES)) == 30


def test_an_application_without_all_runs_has_no_result(world, capsys):
    world.fill(("pr-agent", "paper-qa"))
    world.done(done=False, limit_reached=True)
    assert world.run("--grade") == 0
    saved = world.result()
    assert saved["apps"]["gptme"]["no_result"] == "180 run(s) are not complete"
    assert not saved["passed"] and "seeds" in saved["apps"]["pr-agent"]
    assert "gptme: NO RESULT" in capsys.readouterr().out


def test_an_application_left_out_of_the_plan_is_not_read(world):
    world.plan(("pr-agent", "paper-qa"))
    world.fill(("pr-agent", "paper-qa"))
    world.done()
    assert world.run("--grade") == 0
    assert "left out" in world.result()["apps"]["gptme"]["no_result"]


@pytest.mark.parametrize("broken", ["not ended", "edited", "no rehearsal"])
def test_nothing_is_shown_if_it_cannot_be_graded(world, capsys, broken):
    world.fill(noise=0)
    if broken != "not ended":
        world.done()
    job = next(iter(world.jobs["pr-agent"]))
    if broken == "edited":
        with sqlite3.connect(world.paths.main_db) as db:
            db.execute("UPDATE app_runs SET input_hash = 'other' WHERE job_id = ?", (job,))
    if broken == "no rehearsal":
        world.paths.rehearsal_db.unlink()
    assert world.run("--grade") == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "$" not in captured.err
    assert not world.paths.results.exists() or not list(world.paths.results.glob("*result*"))


def test_check_shows_counts_and_no_cost(world, capsys):
    world.fill(("pr-agent",))
    assert world.run("--check") == 0
    out = capsys.readouterr().out
    assert "pr-agent original: 60 of 60 complete" in out
    assert "gptme release: 0 of 60 complete" in out and "$" not in out


def test_application_errors_do_not_include_limits_or_the_provider(world):
    job = next(iter(world.jobs["gptme"]))
    for problem, error in (
        ("the application exited with code 1", True),
        ("no model request reached the gateway", True),
        ("stopped by the limit of 50 requests", False),
        ("stopped by the time limit of 600 seconds", False),
        ("the provider answered HTTP 500", False),
        (None, False),
    ):
        world.save(world.paths.main_db, "gptme", "original", job, [(10, 5, 5)], problem=problem)
        runs = grader.read_runs(world.paths.main_db, world.configs["gptme"], "original", [job])
        assert grader.application_error(runs[job]) is error, problem


def test_chance_by_hand():
    class Saved:
        def __init__(self, cost):
            self.used_cost, self.counts = cost, True

    originals = {job: Saved(100) for job in "abc"}
    repeats = {"a": Saved(110), "b": Saved(90), "c": Saved(100)}
    # Differences 10, -10, 0 have standard deviation 10: 2 x sqrt(64) x 10.
    assert grader.chance(originals, repeats, 64) == pytest.approx(160)


def test_figures_by_hand():
    costs, sample = {"a": 60, "b": 30, "c": 10}, {"a": 60}
    found = grader.figures(costs, sample, 50, 45, 55)
    assert found["error"] == pytest.approx(0.10)
    assert found["unseen_error"] == pytest.approx(0.25)
    assert found["inside"] is False and found["below"] is True
    assert grader.figures(costs, sample, 50)["inside"] is False  # No range.


def test_simple_estimate_uses_the_measured_costs():
    keys = [("app", str(i)) for i in range(40)]
    jobs = tuple(JobEstimate("app", str(i), 100, 900 if i == 0 else 100, False) for i in range(40))
    costs = {key: 100 + i for i, key in enumerate(keys)}
    one = grader.Comparison("release", "app", jobs, jobs, costs, 30, 40, {}, {})
    found = grader.one_repetition(one, 0, 0)
    sample_cost = found["simple"]["share"] * sum(costs.values())
    unseen = found["simple"]["predicted"] - sample_cost
    # Ten jobs are not run, at 100 each, or 900 for the first if it is among them.
    assert round(unseen) in (1000, 1800)


def verdict(errors, accurate=(True, True), counted=60):
    app = APPS["gptme"]

    class One:
        estimates = [0] * counted

    results = {}
    for name, ok, error in zip(app.changes, accurate, errors):
        figures = {"repetitions": 100, "close": 80 if ok else 79, "inside": 85}
        results[name] = {"methods": {
            "v2": figures | {"error": error[0]}, "simple": {"error": error[1]},
            "average": {"error": error[1]},
        }}  # fmt: skip
    comparisons = dict.fromkeys(app.changes, One())
    versions = dict.fromkeys(app.versions, counted)
    return grader.judge(app, comparisons, results, versions, 60)


@pytest.mark.parametrize(
    ("errors", "passed"),
    [
        (((0.01, 0.05), (0.01, 0.05)), True),
        (((0.069, 0.05), (0.01, 0.09)), True),  # Under 2 points worse in one.
        (((0.071, 0.05), (0.01, 0.09)), False),  # More than 2 points worse.
        (((0.05, 0.05), (0.05, 0.05)), False),  # Not better on average.
    ],
)
def test_improvement_criterion(errors, passed):
    assert verdict(errors)["improved"] is passed


def test_both_changes_must_be_accurate_and_57_of_60_jobs_must_count():
    good = ((0.01, 0.05), (0.01, 0.05))
    assert verdict(good)["passed"]
    assert not verdict(good, accurate=(True, False))["passed"]
    assert verdict(good, counted=57)["connected"]
    assert not verdict(good, counted=56)["connected"]


def test_seed_zero_alone_decides(world, capsys, monkeypatch):
    world.fill()
    world.done()
    judge = grader.judge
    calls = []

    def fake(*args):
        calls.append(1)  # Seeds 0, 1 and 2 of each application, in that order.
        return judge(*args) | {"passed": len(calls) % 3 == 1}

    monkeypatch.setattr(grader, "judge", fake)
    assert world.run("--grade") == 0
    assert world.result()["passed"]


def test_the_shipped_entries_match_their_files():
    for app in APPS.values():
        project = grader.validation.PROJECT
        config = app_config.load(project / app.config)
        listed = json.loads((project / app.jobs_file).read_text())
        assert len(listed) == 100
        assert set(app.versions) <= set(config.versions)
        assert all(grader.model_of(app, config, v).startswith("claude-") for v in app.versions)
        assert config.rehearsal is app.rehearsal
        assert (config.sandbox_profile is not None) is app.confined


def test_criterion_3_fails_at_84_percent():
    app = APPS["gptme"]

    class One:
        estimates = [0] * 60

    def results(inside):
        figures = {"repetitions": 100, "close": 80, "inside": inside, "error": 0.01}
        methods = {"v2": figures, "simple": {"error": 0.05}, "average": {"error": 0.05}}
        return {name: {"methods": methods} for name in app.changes}

    for inside, met in ((85, True), (84, False)):
        found = grader.judge(app, dict.fromkeys(app.changes, One()), results(inside),
                             dict.fromkeys(app.versions, 60), 60)  # fmt: skip
        assert found["passed"] is met
        assert found["changes"]["release"]["honest"] is met


@pytest.mark.parametrize(("errors", "claim"), [(3, True), (4, False)])
def test_more_than_5_percent_application_errors_end_the_connection_claim(world, errors, claim):
    world.fill()
    world.done()
    for job in list(world.jobs["gptme"])[:errors]:
        world.save(world.paths.main_db, "gptme", "release", job, [(100, 25, 100)],
                   problem="the application exited with code 1")  # fmt: skip
    assert world.run("--grade", repetitions=5) == 0
    result = world.result()["apps"]["gptme"]
    assert result["version_figures"]["release"]["application_errors"] == errors
    assert result["connection_claim"] is claim


def test_a_job_left_out_of_one_comparison_and_chance_over_the_jobs_that_count(world, capsys):
    world.fill()
    world.done()
    jobs = list(world.jobs["gptme"])
    repeated = grader.repeat_jobs(world.jobs["gptme"], RULES)
    for job in jobs:  # The release costs what the original does.
        for version in ("original", "release"):
            world.save(world.paths.main_db, "gptme", version, job, [(100, 1_000, 100)])
    for number, job in enumerate(repeated):  # The repeat differs both ways.
        output = 150 if number % 2 else 50
        world.save(world.paths.main_db, "gptme", "original", job, [(100, 1_000, output)], run=2)
    left_out = next(job for job in jobs if job not in repeated)
    world.save(world.paths.main_db, "gptme", "release", left_out, [(100, 1_000, 100)],
               counted=False, problem="the provider answered HTTP 500")  # fmt: skip
    assert world.run("--grade", repetitions=5) == 0
    result = world.result()["apps"]["gptme"]
    assert len(result["estimates"]["release"]) == 59
    assert len(result["estimates"]["model-change"]) == 60
    differences = [500_000 if n % 2 else -500_000 for n in range(30)]
    assert result["chance"] == pytest.approx(2 * math.sqrt(59) * np.std(differences, ddof=1))
    assert result["code_change_effect"] == 0
    out = capsys.readouterr().out
    assert "The effect of release, $0.0000, is CANNOT be separated from chance." in out


def test_a_run_that_ended_at_the_limit_is_graded_and_an_unfinished_one_is_not(world, capsys):
    world.fill(("pr-agent",))
    world.done(done=False)
    assert world.run("--grade") == 2
    with pytest.raises(SystemExit):
        world.run("--grade", "--incomplete")
    world.done(done=False, limit_reached=True)
    assert world.run("--grade", repetitions=5) == 0


def test_both_plans_are_graded_together_and_without_a_repeat(world, capsys):
    world.plan(("pr-agent", "gptme"), extension=("paper-qa",), repeat=False)
    world.fill()
    world.done()
    assert world.run("--grade", repetitions=5) == 2  # The extension has not ended.
    world.paths.progress_2.write_text(json.dumps({"done": False, "limit_reached": True}))
    assert world.run("--grade", repetitions=5) == 0
    saved, out = world.result(), capsys.readouterr().out
    assert all("seeds" in saved["apps"][name] for name in APPS)
    assert all(saved["apps"][n]["chance"] is None for n in APPS)
    assert all(saved["apps"][n]["repeat_costs"] == {} for n in APPS)
    assert out.count("Chance: not measured") == 3


def test_no_grading_before_the_extension_is_decided(world, capsys):
    world.fill()
    world.done()
    world.paths.plan_2.unlink()
    assert world.run("--grade") == 2
    assert "not decided yet" in capsys.readouterr().err


def test_no_grading_while_a_run_holds_the_database(world, capsys):
    world.plan()
    world.fill()
    world.done(done=False, limit_reached=True)
    with database_lock(world.paths.main_db):
        assert world.run("--grade") == 2
    assert "Another Foresight command" in capsys.readouterr().err
    assert not (world.paths.results / "three-apps-result.json").exists()
