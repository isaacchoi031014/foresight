"""Tests of "foresight report": the comment's wording and the command. All replies are simulated."""

import functools
import json
from pathlib import Path

import anthropic
import pytest

from foresight import __main__ as command_line
from foresight import app_predict, check, check_explain, check_report, pr_report
from foresight import recorder as recorder_module
from foresight import ledger as ledger_module
from foresight.prices import format_dollars
from foresight.simulated import SimulatedClaude
from test_app_integration import (  # noqa: F401 (two are fixtures)
    APP,
    git,
    http_error,
    nothing_outside_the_test_folder,
    project,
    run_jobs,
    run_prediction,
    several_jobs,
)

DOLLAR = 1_000_000_000


@pytest.fixture(autouse=True)
def no_real_provider(monkeypatch):
    def forbidden(*_, **__):
        raise AssertionError("A test tried to create a real client.")

    monkeypatch.setattr(anthropic.Anthropic, "__init__", forbidden)


# The wording


def checked(verdict=check.CHANGED, **changes):
    counts = {check.CHANGED: 12, check.SAME: 0, check.UNDECIDABLE: 0, check.FAILED: 0}
    if verdict == check.NO_CHANGE:
        counts |= {check.CHANGED: 0, check.SAME: 12}
    return {
        "app": "tiny", "verdict": verdict, "counts": counts, "method": check.REHEARSAL,
        "sent_new": [], "sent_any": [],
        "original": {"name": "original", "commit": "a" * 40},
        "changed": {"name": "changed", "commit": "b" * 40},
        "jobs_in_list": 600, "jobs_tested": [f"{n}" for n in range(12)], "jobs": {
            f"{n}": {"verdict": check.CHANGED, "errors": [], "runs": 4} for n in range(12)
        },
        "changed_size": {"characters_before": 100, "characters_after": 200,
                         "requests_before": 12, "requests_after": 12},
        "differs_in": ["system"], "problem": None, "warnings": [],
    } | changes  # fmt: skip


def report(change=24, low=9, high=41, *, used=30, size=600, shows=True, **changes):
    """A prediction with these percentages. With shows, every job shows the change."""
    original = 10 * DOLLAR
    at = lambda percent: None if percent is None else round(original * (100 + percent) / 100)
    step = 1000 if change >= 0 else -1000
    pairs = [(10_000, 10_000 + step)] * used
    if not shows:
        pairs = [(10_000, 10_000)] * (used - 1) + [(10_000, 10_000 + 100 * step)]
    return {
        "original": "original", "changed": "changed",
        "jobs_in_list": size, "jobs_used": used, "pairs": pairs, "original_total": original,
        "predicted_total": at(change), "change_percent": change, "low": at(low),
        "high": at(high), "target_reached": False, "stop_reason": "job limit", "stopped": None,
        "jobs_run": [f"{n:03}" for n in range(used)],
        "jobs_measured": [f"{n:03}" for n in range(used)], "not_started": [], "failures": [],
        "not_covered": [], "application_problems": [], "repeated": [], "uncertain_requests": 0,
        "model_changes": {}, "analysis_cost": 71 * DOLLAR // 100,
        "original_runs_cost": 10 * DOLLAR,
    } | changes  # fmt: skip


def comment(*arguments, result=None, mode=pr_report.QUICK, **options):
    result = result or report(*arguments, **options)
    return pr_report.markdown(checked(), result, None, mode, spent=0)


def headline(*arguments, **options):
    return comment(*arguments, **options).splitlines()[0].replace("**", "")


def test_a_clear_increase():
    assert headline(24, 9, 41) == (
        "Clear increase: about +24% (likely range +9% to +41%). The measured jobs clearly point "
        "to a higher cost. How much higher is uncertain."
    )


def test_a_clear_decrease():
    assert headline(-18, -27, -8) == (
        "Clear decrease: about -18% (likely range -27% to -8%). A few expensive jobs that were "
        "not run could cancel this saving."
    )
    assert headline(-24, -24, -24, used=24, size=24) == (
        "Clear decrease: about -24%. The measured jobs clearly point to a lower cost. "
        "How much lower is uncertain.")


def test_a_possible_increase():
    assert headline(14, -3, 34, size=60) == (
        "Possible increase: about +14%, but the likely range (-3% to +34%) includes no change. "
        "This may be chance."
    )
    assert headline(14, -3, 34).endswith("This may be chance. The precise mode can tell more.")
    assert "precise mode" not in headline(14, -3, 34, size=61, mode=pr_report.PRECISE)
    assert "precise mode" in headline(14, -3, 34, size=61)


@pytest.mark.parametrize("pairs", [
    [(100, 200)],  # One job.
    [(100, 90)] * 30,  # The jobs point the other way.
    [(100, 100)] * 29 + [(100, 1100)],  # They differ too much.
])  # fmt: skip
def test_only_the_paired_condition_fails(pairs):
    assert headline(14, 3, 34, size=60, pairs=pairs) == (
        "Possible increase: about +14% (likely range +3% to +34%), but the measured jobs alone "
        "do not show this clearly enough."
    )


@pytest.mark.parametrize(("change", "low", "high", "ending"), [
    (4, -9, 19, "The likely range still includes an increase of 19%."),
    (4, -10, 10, "The likely range still includes a decrease of 10% and an increase of 10%."),
    (-8, -15, -2, "The likely range still includes a decrease of 15%."),
    (4, -9, 9, "The likely range stays below 10% in both directions."),
])  # fmt: skip
def test_no_clear_change(change, low, high, ending):
    text = headline(change, low, high)
    assert text.startswith(f"No clear change: about {change:+}% (likely range {low:+}% to {high:+}%).")
    assert text.endswith(f"This does not mean that the cost stays the same. {ending}")


def test_a_complete_list_with_a_small_change_says_nothing_about_a_range():
    assert headline(4, 4, 4, used=24, size=24) == (
        "No clear change: about +4%. This does not mean that the cost stays the same.")


@pytest.mark.parametrize(("percent", "shown"), [
    (0.3, "+0.3%"), (-0.4, "-0.4%"), (0.01, "0.0%"), (-0.01, "0.0%"), (1.4, "+1%"),
    (9.6, "+9.6%"), (-9.96, "-9.9%"), (-9.999999999999998, "-10%"),
])  # fmt: skip
def test_percentages(percent, shown):
    assert pr_report._percent(percent) == shown


def test_the_sentences_and_table_of_a_sample():
    text = comment()
    assert ("We ran 30 of 600 jobs once and compared them with one earlier run of each job. The "
            "same job can cost more or less each time, so part of the difference may be chance "
            "and not this pull request.") in text  # fmt: skip
    assert "If only a few of the 570 other jobs become much more expensive, this check can miss it." in text
    assert "In our tests, the actual cost was inside the likely range in about 8 to 9 of 10 cases." in text
    assert "| $10.0000 | $12.4000 | +$2.4000 (+24%) | $10.9000 to $14.1000 |" in text
    assert "<details><summary>" in text and "</details>" in text
    assert "Newly spent by this command: $0.0000" in text
    assert "including answers paid for earlier: $0.7100" in text
    assert "without a cache shared" not in text  # Both figures are the same.
    assert "without a cache shared" in comment(result=report(original_runs_cost=7 * DOLLAR))
    for absent in ("monthly", "target", "not reliable", "could still make up"):
        assert absent not in text
    assert "The target of 10% precision was not reached (job limit)." in comment(mode=pr_report.PRECISE)


def test_the_seed_and_the_recorded_version_are_shown():
    result = checked(method=check.REPLAY, recorded_version="original")
    text = pr_report.markdown(
        result, report(), None, pr_report.QUICK, spent=0, seed=7, seed_by_hand=True
    )
    assert "Seed of the sample: 7, set by hand" in text
    assert "replay of answers recorded from `original`" in text
    text = pr_report.markdown(result, report(), None, pr_report.QUICK, spent=0, seed=7)
    assert "7, derived from the changed version" in text


def test_all_jobs_run():
    text = comment(24, 24, 24, used=24, size=24)
    assert "All 24 jobs were run, so nothing was estimated. The difference can still be partly chance." in text
    assert "likely range +" not in text and "other jobs" not in text and "8 to 9" not in text
    assert "New cost" in text and "One run of the whole job list" in text


def test_jobs_without_an_original_run_are_never_counted_as_the_whole_list():
    uncovered = [{"job": f"x{n}.txt", "reason": "not run yet", "cost": 0} for n in range(40)]
    text = comment(24, 24, 24, used=60, size=60, not_covered=uncovered)
    assert "One run of the 60 jobs with a recorded original run (of 100 in the list)" in text
    assert "All 60 jobs with a recorded original run were run" in text
    assert "out of 60 jobs with a recorded original run (of 100 in the list)" in text
    assert "whole job list" not in text and "and 28 more" in text
    text = comment(not_covered=uncovered, size=60)
    assert "We ran 30 of the 60 jobs with a recorded original run once" in text


def test_fewer_than_two_measured_jobs_are_never_clear():
    assert headline(24, 24, 24, used=1, size=1).startswith("Possible increase")


def failed(*jobs):
    return [{"job": job, "problem": "exit code 1", "cost": 0} for job in jobs]


@pytest.mark.parametrize(("changes", "expected"), [
    ({"predicted_total": None, "low": None, "failures": failed("029")},
     "No result: 1 of 30 jobs did not finish. This command newly spent $0.0000."),
    ({"low": None, "high": None},
     "No result: the likely range cannot be calculated. This command newly spent $0.0000."),
])  # fmt: skip
def test_no_result(changes, expected):
    result = report(**changes)
    assert headline(result=result) == expected
    assert "8 to 9" not in comment(result=result)


def test_a_run_that_stopped_early_warns_below_the_headline():
    result = report(failures=failed(*[f"j{n}" for n in range(15)]), not_started=["k", "l"])
    lines = comment(result=result).splitlines()
    assert lines[0].startswith("**Clear increase")
    assert lines[2] == ("> **Warning:** The run stopped early: `job limit`. The result uses only "
                        "the first 30 jobs. 15 jobs failed and 2 were not started.")  # fmt: skip
    above = "\n".join(lines).split("<details>")[0]
    assert "- `j0`: `exit code 1`" in above and "- and 3 more" in above and "j14" not in above


def trouble(*jobs, version="changed", problem="the application exited with code 1"):
    return [{"job": job, "version": version, "problem": problem} for job in jobs]


@pytest.mark.parametrize("change", [(-18, -27, -8), (-14, -34, 3)])
def test_a_crashing_application_is_never_a_decrease(change):
    result = report(*change, application_problems=trouble("000", "001"))
    assert pr_report.judged(result).result == "no result"
    text = comment(result=result)
    assert text.startswith(
        "**No result: the cost cannot be judged, because the changed version ended with errors.** "
        "2 of 30 measured jobs ended with an error on the changed version, so the cost may be "
        "wrong. An application that stops early looks cheap. This command newly spent $0.0000."
    )
    assert "Clear decrease" not in text and "Possible decrease" not in text
    assert "| $10.0000 |" in text  # The measured figures stay.
    assert "In our tests" not in text and "We ran 30 of" in text


@pytest.mark.parametrize("figures", [(4, -9, 19), (-4, -9, 3), (0, -1, 1)])
def test_a_crashing_application_hides_no_increase_behind_no_clear_change(figures):
    result = report(*figures, application_problems=trouble("000"))
    assert pr_report.judged(result).result == "no result"
    text = comment(result=result)
    assert text.startswith("**No result: the cost cannot be judged")
    assert "No clear change" not in text and "In our tests" not in text


@pytest.mark.parametrize("figures", [(24, 9, 41), (14, -3, 34)])
def test_an_increase_stays_although_the_application_crashes(figures):
    text = comment(result=report(*figures, application_problems=trouble("000")))
    assert text.startswith(("**Clear increase", "**Possible increase")) and "In our tests" in text


def test_problems_of_the_original_only_are_a_warning():
    warning = "The original ended early in 2 of these jobs, so its recorded cost may be too low."
    original = trouble("000", "001", "not measured", version="original")
    assert warning in comment(result=report(application_problems=original))
    assert "The original ended early" not in comment(
        result=report(application_problems=original[:1] + trouble("000"))
    )


def test_errors_are_named_in_the_headline_of_another_result():
    text = headline(application_problems=trouble("000"))
    assert text.startswith("Clear increase") and "1 of 30 measured jobs ended with an error" in text


def test_the_same_problem_on_the_original_does_not_count():
    both = trouble("000") + trouble("000", version="original",
                                    problem="the application exited with code 2")  # fmt: skip
    result = report(-18, -27, -8, application_problems=both)
    assert pr_report.judged(result).result == "clear decrease"
    assert "ended with an error on" not in comment(result=result)
    other = trouble("000") + trouble("000", version="original", problem="stopped by the time limit")
    assert pr_report.crashed(report(application_problems=other)) == ["000"]
    assert pr_report.crashed(report(application_problems=trouble("not measured"))) == []


@pytest.mark.parametrize(("job", "expected"), [
    ({"verdict": check.FAILED, "errors": ["changed: exit 1"], "unrecorded": False}, True),
    ({"verdict": check.FAILED, "errors": ["original: exit 1", "changed: exit 1"],
      "unrecorded": False}, False),
    ({"verdict": check.FAILED, "errors": ["changed: exit 1"], "unrecorded": True}, False),
    ({"verdict": check.UNDECIDABLE, "errors": ["changed: exit 1"], "unrecorded": False}, False),
])  # fmt: skip
def test_which_checks_show_a_version_that_always_fails(job, expected):
    assert pr_report.changed_always_fails(checked(jobs={"a": job, "b": job})) is expected
    assert not pr_report.changed_always_fails(checked(jobs={}))


def test_a_prediction_that_could_not_start_keeps_the_checks_part():
    problem = "ValueError: no `saved` run"
    text = pr_report.markdown(checked(), None, problem, pr_report.QUICK, spent=0)
    assert text.startswith("**No result: the cost could not be predicted.**")
    assert "What is sent to the model" in text and "Input of the changed jobs" in text


def test_a_check_that_compared_nothing_speaks_only_of_what_is_sent():
    counts = {check.CHANGED: 0, check.SAME: 0, check.UNDECIDABLE: 12, check.FAILED: 0}
    result = checked(check.NOT_CHECKED, counts=counts, jobs={})
    text = pr_report.markdown(result, report(), None, pr_report.QUICK, spent=0)
    assert "so it is not known how the change affects what is sent to the model." in text
    assert "nothing is known about this change" not in text
    assert "nothing is known about this change" in check_report.limits(result)  # `check` itself.


def test_missing_and_troubled_jobs_are_named():
    text = comment(result=report(
        not_covered=[{"job": "x.txt", "reason": "not run yet", "cost": 0}],
        application_problems=trouble("007", problem="exit code 1"),
    ))  # fmt: skip
    assert "1 of 601 jobs in the list have no recorded original run" in text
    assert "Counted although the application had a problem: `007` (`changed`): `exit code 1`" in text


def test_passwords_and_the_home_folder_are_not_shown():
    secret = f"cannot reach https://user:hunter2@example.com from {Path.home()}/x " + "y" * 300
    result = report(failures=[{"job": "a", "problem": secret, "cost": 0}], stopped=secret)
    text = pr_report.markdown(checked(problem=secret), result, None, pr_report.QUICK, spent=0)
    text += pr_report.unfinished("tiny", "original", "changed", secret, 0)
    assert "hunter2" not in text and str(Path.home()) not in text
    assert "https://example.com from ~/x" in text


def test_a_huge_report_stays_short_enough_for_a_comment():
    names = [f"a-very-long-job-name-{n:03}-" + "x" * 80 for n in range(500)]
    long = "a long problem " * 60
    result = report(
        used=500, size=1000, jobs_run=names, jobs_measured=names, not_started=names,
        stopped=long, failures=[{"job": n, "problem": long, "cost": 1} for n in names],
        not_covered=[{"job": n, "reason": n + long, "cost": 0} for n in names],
        application_problems=trouble(*names, problem=long),
    )  # fmt: skip
    jobs = {n: {"verdict": check.CHANGED, "errors": [long + n], "runs": 4} for n in names}
    ai = {"status": "answered", "summary": long, "cost": 0, "expects_change": True,
          "groups": [{"jobs": [n], "effect": "more", "reason": long} for n in names]}  # fmt: skip
    text = pr_report.markdown(
        checked(jobs=jobs, ai=ai, problem=long, jobs_tested=names), result, None, pr_report.QUICK,
        spent=0,
    )
    assert len(text) < 65_000 and "and 488 more" in text


def test_untrusted_text_appears_only_as_code():
    bad = "@someone [link](https://example.com) <img src=x> ` **bold**"
    result = report(
        predicted_total=None, low=None, stopped=bad, jobs_run=[bad], not_started=[bad],
        failures=[{"job": bad, "problem": bad, "cost": 0}],
        not_covered=[{"job": bad, "reason": bad, "cost": 0}],
        application_problems=[{"job": bad, "version": "changed", "problem": bad}],
    )  # fmt: skip
    for text in (comment(result=result),
                 pr_report.markdown(checked(problem=bad), None, bad, pr_report.QUICK, spent=0),
                 pr_report.unfinished("tiny", "original", "changed", bad, 0)):  # fmt: skip
        stripped = text
        while "``" in stripped:
            start = stripped.index("``")
            stripped = stripped[:start] + stripped[stripped.index("``", start + 2) + 2 :]
        assert "@someone" not in stripped and "<img" not in stripped and "](http" not in stripped


# The prediction


def test_the_report_holds_the_pairs_of_the_jobs_used(project):
    several_jobs(project)
    found = run_prediction(project, SimulatedClaude(), "changed")
    assert len(found["pairs"]) == found["jobs_used"] == 6
    assert sum(old for old, _ in found["pairs"]) == found["original_total"]
    assert sum(new for _, new in found["pairs"]) == found["predicted_total"]
    assert len(found["jobs_measured"]) == 6


def test_max_jobs_limits_the_sample(project, monkeypatch):
    several_jobs(project, 40)
    predict = app_predict.predict
    monkeypatch.setattr(
        "test_app_integration.predict", lambda *a, **k: predict(*a, **k, max_jobs=30)
    )
    found = run_prediction(project, SimulatedClaude(), "changed")
    assert len(found["jobs_run"]) == found["jobs_used"] == len(found["pairs"]) == 30


# The command


def record(project, *versions, client=None):
    """Run versions "for real" (simulated here) into the main database, as `predict` would."""
    project.database = ledger_module.DEFAULT_PATH
    for version in versions:
        run_jobs(project, client or SimulatedClaude(), version)


def command(project, *arguments, changed="changed"):
    folder = project.folder
    return command_line.main(
        ["report", "--config", str(folder / "app.toml"), "--original", "original",
         "--changed", changed, "--check-db", str(folder / "check.db"),
         "--rehearsal-db", str(folder / "rehearsal.db"), "--json", str(folder / "out.json"),
         "--markdown", str(folder / "out.md"), *arguments],
        apps_root=project.apps,
    )  # fmt: skip


def written(project):
    return json.loads((project.folder / "out.json").read_text())


def pay(monkeypatch, client, dollars="1"):
    """Let --paid reach a simulated provider instead of the real one."""
    class Provider:  # A class, because rehearse() checks types against it.
        def __new__(cls):
            return client

    monkeypatch.setattr(anthropic, "Anthropic", Provider)
    monkeypatch.setattr(recorder_module, "DEFAULT_PATH", ledger_module.DEFAULT_PATH)
    return ["--paid", "--approved-dollars", dollars, "--experiment", "report"]  # Not record()'s.


def test_saved_runs_give_a_result_without_paying(project):
    project.config()
    several_jobs(project)
    record(project, "original", "changed")
    used = _spending()
    assert command(project) == 0
    found = written(project)
    assert found["result"] == "clear increase" and found["cost"]["jobs_used"] == 6
    assert (project.folder / "out.md").read_text().startswith("**Clear increase: about +")
    assert found["newly_spent"] == 0
    assert _spending() == used


def test_a_missing_run_is_no_result_and_never_a_payment(project):
    project.config()
    record(project, "original")
    used = _spending()
    assert command(project) == 1
    text = (project.folder / "out.md").read_text()
    assert text.startswith("**No result: 1 of 1 jobs did not finish")
    assert "This command newly spent $0.0000." in text.splitlines()[0]
    assert "What is sent to the model" in text and "paid calls are off" in text
    assert _spending() == used


def test_no_sample_runs_if_the_check_finds_no_change(project, monkeypatch):
    project.config()
    record(project, "original")
    monkeypatch.setattr(command_line, "predict", lambda *a, **k: pytest.fail("a sample ran"))
    assert command(project, changed="same") == 0
    assert written(project)["result"] == check.NO_CHANGE and written(project)["cost"] is None
    text = (project.folder / "out.md").read_text()
    assert text.startswith("**No change found in what is sent to the model.** No jobs were run")


def test_no_original_runs_still_reports_the_check(project):
    project.config()
    record(project)  # Nothing.
    ledger_module.Ledger(ledger_module.DEFAULT_PATH).close()
    assert command(project) == 1
    found = written(project)
    assert found["result"] == "no result" and found["check"]["verdict"] == check.CHANGED
    assert "original version first" in found["problem"]


def test_a_failed_job_is_no_result(project, monkeypatch):
    project.config()
    several_jobs(project, 3)
    record(project, "original")
    client = SimulatedClaude()
    client.errors = [http_error(anthropic.BadRequestError, 400)]
    assert command(project, *pay(monkeypatch, client)) == 1
    assert "No result: 1 of 3 jobs did not finish" in (project.folder / "out.md").read_text()


def test_an_exceeded_budget_is_no_result(project, monkeypatch):
    project.config()
    record(project, "original")
    client = SimulatedClaude()
    assert command(project, *pay(monkeypatch, client, "0.000001")) == 1
    text = (project.folder / "out.md").read_text()
    assert text.startswith("**No result: 1 of 1 jobs did not finish (`blocked")
    assert not client.requests


def test_the_seed_belongs_to_the_change(project):
    project.config()
    record(project, "original")
    command(project)
    first = written(project)["seed"]
    command(project)
    assert written(project)["seed"] == first
    command(project, changed="opus")
    assert written(project)["seed"] != first
    command(project, "--seed", "7")
    assert written(project)["seed"] == 7


@pytest.mark.parametrize("arguments", [
    ["--paid"], ["--paid", "--approved-dollars", "1"], ["--simulated"], ["--db", "x"],
    ["--workers", "9"], ["--jobs", "0"], ["--seed", "-1"], ["--mode", "other"], ["--approved-dollars", "abc"],
])  # fmt: skip
def test_usage_errors(project, arguments):
    project.config()
    record(project, "original")
    if arguments[0] == "--mode":
        with pytest.raises(SystemExit) as stopped:
            command(project, *arguments)
        assert stopped.value.code == 2
    else:
        assert command(project, *arguments) == 2


@pytest.mark.parametrize("option", ["--json", "--markdown"])
@pytest.mark.parametrize("target", ["main", "check.db", "rehearsal.db", "other database", "other report"])
def test_outputs_never_overwrite_a_database(project, option, target):
    project.config()
    record(project, "original")
    ledger_module.Ledger(project.folder / "other database").close()
    other = "out.md" if option == "--json" else "out.json"
    path = {"main": ledger_module.DEFAULT_PATH, "other report": project.folder / other}.get(
        target, project.folder / target
    )
    before = ledger_module.DEFAULT_PATH.read_bytes()
    assert command(project, option, str(path)) == 2
    assert ledger_module.DEFAULT_PATH.read_bytes() == before


def test_quick_mode_never_runs_more_than_30_jobs_on_a_longer_list(project):
    project.config()
    several_jobs(project, 70)  # Without the limit, the sample would grow past 30.
    record(project, "original", "changed")
    assert command(project) == 0
    cost = written(project)["cost"]
    assert cost["jobs_in_list"] == 70
    assert len(cost["jobs_run"]) == cost["jobs_used"] == 30


def assert_spending_is_reported(project, before):
    found = written(project)
    spent = _spending() - before
    assert found["newly_spent"] == spent > 0
    assert f"spent {format_dollars(spent)}" in (project.folder / "out.md").read_text().replace(
        "Newly spent by this command: ", "spent ")  # fmt: skip
    return found


def test_a_paid_run_reports_what_it_newly_spent(project, monkeypatch):
    project.config()
    several_jobs(project)
    record(project, "original")
    before = _spending()
    client = SimulatedClaude()
    assert command(project, *pay(monkeypatch, client)) == 0
    found = assert_spending_is_reported(project, before)
    assert found["newly_spent"] == found["cost"]["analysis_cost"]
    # The same again pays nothing.
    assert command(project, *pay(monkeypatch, client)) == 0
    assert written(project)["newly_spent"] == 0


def test_a_budget_that_runs_out_in_the_middle(project, monkeypatch):
    project.config()
    several_jobs(project)
    record(project, "original")
    before = _spending()
    options = pay(monkeypatch, SimulatedClaude(), "0.012")
    assert command(project, "--workers", "1", *options) == 1
    found = assert_spending_is_reported(project, before)
    assert 0 < len(found["cost"]["jobs_run"]) < 6 and "blocked" in found["cost"]["stopped"]
    headline_line = (project.folder / "out.md").read_text().splitlines()[0]
    assert headline_line.startswith("**No result") and "newly spent $0.0" in headline_line


class FailsLater(SimulatedClaude):
    def create(self, **request):
        if len(self.requests) == 34:
            self.requests.append(request)
            raise http_error(anthropic.BadRequestError, 400)
        return super().create(**request)


def test_a_precise_run_that_fails_in_its_second_step(project, monkeypatch):
    project.config()
    several_jobs(project, 70)
    record(project, "original")
    before = _spending()
    command(project, "--mode", "precise", "--workers", "1", *pay(monkeypatch, FailsLater()))
    found = assert_spending_is_reported(project, before)
    assert found["cost"]["jobs_used"] == 30 and len(found["cost"]["failures"]) == 1
    text = (project.folder / "out.md").read_text()
    assert "The run stopped early: `incomplete step`. The result uses only the first 30 jobs" in text


@pytest.mark.parametrize(("error", "code"), [
    (TypeError("broken"), None), (RuntimeError("broken"), 1), (KeyboardInterrupt(), 130),
])  # fmt: skip
def test_an_error_after_payment_keeps_the_amount(project, monkeypatch, capsys, error, code):
    project.config()
    record(project, "original")
    before = _spending()
    predict = command_line.predict

    def pays_then_fails(*arguments, **options):
        predict(*arguments, **options)
        raise error

    monkeypatch.setattr(command_line, "predict", pays_then_fails)
    options = pay(monkeypatch, SimulatedClaude())
    if code is None:
        with pytest.raises(TypeError):
            command(project, *options)
    else:
        assert command(project, *options) == code
    found = assert_spending_is_reported(project, before)
    assert found["result"] == "no result" and type(error).__name__ in found["problem"]
    assert "**No result" in capsys.readouterr().out


def test_an_interrupted_check_still_writes_the_amount(project, monkeypatch):
    project.config()
    record(project, "original")

    def interrupted(*_, **__):
        raise KeyboardInterrupt

    monkeypatch.setattr(command_line, "check", interrupted)
    assert command(project) == 130
    assert written(project)["newly_spent"] == 0
    assert (project.folder / "out.md").read_text().startswith("**No result: the command did not")


def test_explain_in_a_report_that_cannot_pay_leaves_the_result(project):
    project.config()
    record(project, "original", "changed")
    command(project, "--explain")
    assert written(project)["check"]["ai"]["status"] == "failed"
    assert written(project)["cost"] and written(project)["newly_spent"] == 0


def test_the_cost_of_the_ai_step_is_newly_spent(project, monkeypatch):
    project.config()
    record(project, "original")
    before = _spending()
    command(project, "--explain", *pay(monkeypatch, SimulatedClaude()))
    found = assert_spending_is_reported(project, before)
    assert found["check"]["ai"]["cost"] > 0
    assert found["newly_spent"] == found["check"]["ai"]["cost"] + found["cost"]["analysis_cost"]


@pytest.mark.parametrize(("expects", "sampled"), [(True, True), (False, False), (None, False)])
def test_a_change_that_the_ai_expects_is_measured(project, monkeypatch, expects, sampled):
    project.config()
    record(project, "original", "same")

    def answer(*_):
        return {"status": "answered", "expects_change": expects, "summary": "x", "groups": [],
                "cost": 0, "problem": None, "cut": False, "paths_recorded": True}  # fmt: skip

    monkeypatch.setattr(command_line, "explain", answer)
    assert command(project, "--explain", changed="same") == 0
    found = written(project)
    assert (found["cost"] is not None) == sampled
    assert (found["result"] != check.NO_CHANGE) == sampled


def test_a_changed_version_that_always_fails_costs_nothing(project, monkeypatch):
    repository = project.folder / "repository"
    (repository / "app.py").write_text(f"import sys\nsys.exit(3)\n")
    git(repository, "add", "app.py")
    git(repository, "commit", "--quiet", "-m", "broken")
    broken = git(repository, "rev-parse", "HEAD")
    add_version(project, "broken", broken)
    record(project, "original")
    before = _spending()
    monkeypatch.setattr(command_line, "predict", lambda *a, **k: pytest.fail("a sample ran"))
    monkeypatch.setattr(command_line, "explain", lambda *a, **k: pytest.fail("the AI was asked"))
    options = pay(monkeypatch, SimulatedClaude())
    assert command(project, "--explain", *options, changed="broken") == 1
    text = (project.folder / "out.md").read_text()
    assert text.startswith("**No result: the changed version failed in all 1 tested jobs.** "
                           "No sample was run. This command newly spent $0.0000.")  # fmt: skip
    assert written(project)["result"] == "no result" and _spending() == before


def test_a_crash_after_some_jobs_is_not_a_saving(project):
    """The changed version fails on the long jobs only, after their request was paid."""
    repository = project.folder / "repository"
    short = APP.replace('"max_tokens": 500', '"max_tokens": 50')
    crash = "if len(job) > 1000:\n    sys.exit(3)\n"
    (repository / "app.py").write_text(f"SYSTEM = 'x'\n{short}{crash}")
    git(repository, "add", "app.py")
    git(repository, "commit", "--quiet", "-m", "crashes")
    commit = git(repository, "rev-parse", "HEAD")
    add_version(project, "crashes", commit)
    several_jobs(project, 7)
    record(project, "original", "crashes")
    assert command(project, "--jobs", "1", changed="crashes") == 1
    found = written(project)
    assert found["result"] == "no result" and found["cost"]["change_percent"] < -10
    assert "because the changed version ended with errors" in (project.folder / "out.md").read_text()


def test_paid_mode_without_any_original_run_is_refused_before_paying(project, monkeypatch):
    project.config()
    record(project, "changed")  # A ledger with requests, but none of the original.
    before = _spending()
    client = SimulatedClaude()
    assert command(project, "--explain", *pay(monkeypatch, client)) == 2
    assert not client.requests and _spending() == before
    assert not (project.folder / "out.md").exists()


def test_an_output_that_cannot_be_written_is_refused_before_paying(project, monkeypatch):
    project.config()
    record(project, "original")
    (project.folder / "a file").write_text("x")
    client = SimulatedClaude()
    options = pay(monkeypatch, client)
    assert command(project, *options, "--markdown", str(project.folder / "a file" / "r.md")) == 2
    assert not client.requests


def committed(project, name, source):
    """Commit an application and name it as one more version."""
    repository = project.folder / "repository"
    (repository / "app.py").write_text(source)
    git(repository, "add", "app.py")
    git(repository, "commit", "--quiet", "-m", name)
    add_version(project, name, git(repository, "rev-parse", "HEAD"))


@pytest.mark.parametrize(("system", "after", "sampled"), [
    ("Answer as V2.", 'assert b"V2" in answer', True),  # Cannot read the old version's answer.
    ("Review the change.", "sys.exit(3)", False),  # The original's request, then a crash.
])  # fmt: skip
def test_a_crash_counts_only_if_no_answer_can_explain_it(project, system, after, sampled):
    source = APP.replace("urllib.request.urlopen(request).read()",
                         f"answer = urllib.request.urlopen(request).read()\n        {after}")  # fmt: skip
    committed(project, "other", f"SYSTEM = {system!r}\n{source}")
    record(project, "original", client=SimulatedClaude(reply="V1"))
    assert command(project, changed="other") == 1
    found = written(project)
    assert found["check"]["sent_new"] == (["a.txt"] if sampled else [])
    assert (found["cost"] is not None) == sampled
    assert "new_requests" not in found["check"]["jobs"]["a.txt"]


def test_a_simulated_answer_can_explain_a_crash_after_the_same_request(project):
    source = APP.replace("urllib.request.urlopen(request).read()",
                         'assert b"V1" in urllib.request.urlopen(request).read()')  # fmt: skip
    committed(project, "other", f"SYSTEM = 'Review the change.'\n{source}")
    record(project, "original", "other", client=SimulatedClaude(reply="V1"))
    project.add_job("b.txt", "no recorded run " * 20)  # So the check must rehearse.
    command(project, changed="other")
    found = written(project)
    assert found["check"]["method"] == check.REHEARSAL and found["check"]["sent_new"] == []
    assert len(found["check"]["sent_any"]) == 2
    assert found["cost"]["jobs_used"] == 1  # The real answer could be read.


def test_spending_of_another_command_is_not_counted(project, monkeypatch):
    project.config()
    record(project, "original")
    predict = command_line.predict

    def meanwhile(*arguments, **options):
        found = predict(*arguments, **options)
        record(project, "same")  # Recorded under another experiment.
        return found

    monkeypatch.setattr(command_line, "predict", meanwhile)
    before = _spending()
    assert command(project, *pay(monkeypatch, SimulatedClaude())) in (0, 1)
    found = written(project)
    assert 0 < found["newly_spent"] == found["cost"]["analysis_cost"] < _spending() - before


def unencodable(*_):
    raise UnicodeEncodeError("ascii", "\u2192", 0, 1, "ordinal not in range")


@pytest.mark.parametrize("error", [OSError("screen is gone"), None])
def test_a_failing_screen_does_not_decide_the_exit_code(project, monkeypatch, error):
    project.config()
    record(project, "original", "changed")

    def fails_on_the_comment(text="", *_, **__):
        if str(text).startswith("**"):
            if error:
                raise error
            unencodable()

    monkeypatch.setattr(command_line, "print", fails_on_the_comment, raising=False)
    assert command(project) == 0
    assert written(project)["result"] and (project.folder / "out.md").read_text()


@pytest.mark.parametrize("error", [OSError("disk is full"), None])
def test_a_failing_file_is_named_and_is_not_wrong_use(project, monkeypatch, capsys, error):
    project.config()
    record(project, "original", "changed")
    write = Path.write_text

    def fails_on_the_json(file, *arguments, **options):
        if file.name == "out.json":
            if error:
                raise error
            unencodable()
        return write(file, *arguments, **options)

    monkeypatch.setattr(Path, "write_text", fails_on_the_json)
    assert command(project) == 1
    shown = capsys.readouterr()
    assert (project.folder / "out.md").read_text() in shown.out
    assert f"Written: {project.folder / 'out.md'}\n" in shown.out
    assert "Not written: " in shown.err and "out.json" in shown.err

    # Also if an earlier error is being raised.
    def broken(*_, **__):
        raise TypeError("broken")

    monkeypatch.setattr(command_line, "predict", broken)
    with pytest.raises(TypeError):
        command(project)
    shown = capsys.readouterr()
    assert "Not written: " in shown.err and f"Written: {project.folder / 'out.md'}\n" in shown.out


@pytest.mark.parametrize("where", ["predict", "analyse"])
def test_a_login_cut_in_the_middle_is_not_shown(project, monkeypatch, where):
    project.config()
    record(project, "original", "changed")
    limit = 500 if where == "predict" else 300
    start = "x" * (limit - 20) + " https://user:hunter2"  # The cut falls before the "@".

    def fails(*_, **__):
        raise RuntimeError(start + "hunter2" * 5 + "@example.com/path")

    monkeypatch.setattr(command_line if where == "predict" else check_explain, where, fails)
    command(project, "--explain")
    for file in ("out.json", "out.md"):
        assert "hunter" not in (project.folder / file).read_text()


def add_version(project, name, commit):
    """Name one more version, also for later rewrites of the configuration."""
    project.config = functools.partial(project.config, extra=f'[versions.{name}]\ncommit = "{commit}"\n')
    project.config()


def _spending():
    ledger = ledger_module.Ledger(ledger_module.DEFAULT_PATH)
    try:
        return ledger.amount_used()
    finally:
        ledger.close()
