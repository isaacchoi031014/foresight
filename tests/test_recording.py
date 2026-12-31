"""Tests of recorded costs: "foresight record" and "foresight report --recorded".

The application, its configuration and its jobs are in one repository, as for the
GitHub Action. All replies are simulated.
"""

import json
import sqlite3
import sys
import threading
import time
from pathlib import Path

import anthropic
import pytest

from foresight import __main__ as command_line
from foresight import check, confine, gateway, pr_report, recording
from foresight import runner as runner_module
from foresight import ledger as ledger_module
from foresight.app_config import load
from foresight.prices import PRICES_CHECKED_ON, from_dollars
from foresight.simulated import SimulatedClaude
from test_app_integration import APP, git, http_error
from test_app_integration import nothing_outside_the_test_folder  # noqa: F401
from test_report import no_real_provider, pay  # noqa: F401

# What a version of the application may add to its system text, for one job or all.
SYSTEM = '"system": SYSTEM,'
SHORT = "Review the change."
LONG = "Review the change and offer a fix. " * 20


class Repository:
    def __init__(self, folder, jobs=4):
        self.folder, self.root = folder, folder / "repo"
        (self.root / "jobs").mkdir(parents=True)
        git(self.root, "init", "--quiet")
        for number in range(jobs):
            self.add_job(number)
        self.write_config()
        self.client = SimulatedClaude()

    def add_job(self, number, extra=""):
        text = f"alpha{number} beta{number} gamma{number} delta{number} " * (3 + number)
        (self.root / "jobs" / f"j{number:02}.txt").write_text(text + extra)

    def write_config(self, model="claude-sonnet-5-5", top=""):
        run = json.dumps([sys.executable, "{source}/app.py", "{input}", "{output_dir}/child"])
        (self.root / "foresight.toml").write_text(f"""
name = "tiny"
repository = "."
install = [{json.dumps(sys.executable)}, "-c", "pass"]
run = {run}
time_limit_seconds = 30
{top}
[jobs]
folder = "jobs"
pattern = "*.txt"
[env]
MODEL = "{model}"
""")

    def commit(self, system=SHORT, added="", after="", note=""):
        """Commit everything. added is an expression that follows the system text."""
        source = APP.replace(SYSTEM, f'"system": SYSTEM{added},') if added else APP
        if after:
            source = source.replace("urllib.request.urlopen(request).read()",
                                    f"urllib.request.urlopen(request).read()\n        {after}")  # fmt: skip
        (self.root / "app.py").write_text(f"SYSTEM = {system!r}\n# {note}\n{source}")
        git(self.root, "add", "-A")
        git(self.root, "commit", "--quiet", "--allow-empty", "-m", "version")
        return git(self.root, "rev-parse", "HEAD")

    def record(self, monkeypatch, commit, dollars="1", *options):
        if not ledger_module.DEFAULT_PATH.exists():
            options = (*options, "--new-database")
        arguments = pay(monkeypatch, self.client, dollars)
        arguments[-1] = "record"
        return command_line.main(
            ["record", "--config", str(self.root / "foresight.toml"), "--commit", commit,
             *arguments, *options],
            apps_root=self.folder / "apps",
        )  # fmt: skip

    def report(self, monkeypatch, head, merge_base, *options, paid=True):
        arguments = pay(monkeypatch, self.client) if paid else []
        return command_line.main(
            ["report", "--config", str(self.root / "foresight.toml"), "--recorded",
             "--head", head, "--merge-base", merge_base, "--seed", "5",
             "--check-db", str(self.folder / "check.db"),
             "--rehearsal-db", str(self.folder / "rehearsal.db"),
             "--json", str(self.folder / "out.json"), "--markdown", str(self.folder / "out.md"),
             *arguments, *options],
            apps_root=self.folder / "apps",
        )  # fmt: skip

    def found(self):
        return json.loads((self.folder / "out.json").read_text())

    def comment(self):
        return (self.folder / "out.md").read_text()


def ledger_rows():
    if not ledger_module.DEFAULT_PATH.exists():
        return []
    with sqlite3.connect(ledger_module.DEFAULT_PATH) as db:
        return db.execute("SELECT * FROM requests ORDER BY id").fetchall()


def refused(repo, monkeypatch, head, merge_base, *options):
    """A paid report that must predict nothing and pay nothing. Returns its first line."""
    rows, sent = ledger_rows(), len(repo.client.requests)
    assert repo.report(monkeypatch, head, merge_base, *options) == 1
    assert ledger_rows() == rows and len(repo.client.requests) == sent
    found = repo.found()
    assert found["result"] == "no result" and found["newly_spent"] == 0 and found["cost"] is None
    first = repo.comment().splitlines()[0]
    assert first.startswith("**What is sent to the model changes in ")
    assert "The cost was not predicted, because " in first
    return first


@pytest.fixture
def repo(tmp_path):
    return Repository(tmp_path)


def test_a_record_gives_a_prediction_that_names_it(repo, monkeypatch, capsys):
    recorded = repo.commit()
    assert repo.record(monkeypatch, recorded) == 0
    out = capsys.readouterr().out
    assert f"Recorded at {recorded}: 4 of 4 jobs have a usable cost." in out
    assert "A new" not in out and "STOPPED" not in out
    merge_base = repo.commit(note="unrelated")
    head = repo.commit(LONG)
    assert repo.report(monkeypatch, head, merge_base) == 0
    found, text = repo.found(), repo.comment()
    assert found["result"].endswith("increase") and found["cost"]["original"] == "recorded"
    info = found["recorded"]
    assert info["commit"] == recorded and info["refusal"] is None
    assert info["tested"] == found["cost"]["jobs_run"] and len(info["tested"]) == 4
    assert info["changed"] == info["undecided"] == info["sends_other_than_recorded"] == []
    assert found["check"]["original"] == {"name": "merge-base", "commit": merge_base}
    assert found["check"]["method"] == "replay"
    assert (f"Compared with costs recorded on {info['recorded_on']} (0 days ago) at commit "
            f"`{recorded[:8]}`. In all 4 jobs tested for free, including every job we ran, "
            f"`{recorded[:8]}` sends the same to the model as `{merge_base[:8]}`, where this "
            "pull request starts.") in text  # fmt: skip
    assert "The same recording is used for every pull request." in text
    assert "were not tested" not in text and "> **Warning:**" not in text
    assert "`MODEL`" in text  # The settings line.
    assert f"All costs use the prices checked on {PRICES_CHECKED_ON}." in text
    # The estimates come from rehearsals of the merge base, not of the recorded commit.
    with sqlite3.connect(repo.folder / "rehearsal.db") as db:
        names = {row[0].split("@")[0] for row in db.execute("SELECT version FROM app_runs")}
    assert names == {"merge-base", "head"}


def test_the_recorded_commit_can_be_the_merge_base(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    head = repo.commit(LONG)
    assert repo.report(monkeypatch, head, recorded) == 0
    text = repo.comment()
    assert f"at commit `{recorded[:8]}`, where this pull request starts. All costs use " in text
    assert "tested for free" not in text


def test_no_change_needs_no_record_and_a_change_does(repo, monkeypatch):
    merge_base = repo.commit()
    head = repo.commit(LONG)
    rows = ledger_rows()
    assert repo.report(monkeypatch, merge_base, merge_base) == 0  # No database at all.
    assert repo.found()["result"] == "no change found"
    first = refused(repo, monkeypatch, head, merge_base)
    assert first.endswith("because no costs have been recorded yet.** A person must start the "
                          "recording workflow.")  # fmt: skip
    assert rows == [] and not ledger_module.DEFAULT_PATH.exists()
    ledger_module.Ledger(ledger_module.DEFAULT_PATH).close()  # A database without a record.
    assert "no costs have been recorded yet" in refused(repo, monkeypatch, head, merge_base)


def test_a_model_that_the_pull_request_sets_is_measured(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    merge_base = repo.commit(note="unrelated")
    repo.write_config("claude-opus-5-5")
    head = repo.commit()
    assert repo.report(monkeypatch, head, merge_base) == 0
    found, text = repo.found(), repo.comment()
    assert found["recorded"]["refusal"] is None
    assert found["cost"]["model_changes"] == {"claude-sonnet-5-5": "claude-opus-5-5"}
    assert found["result"] == "clear increase" and found["check"]["differs_in"] == ["model"]
    assert found["pull_request"]["changed_files"] == []
    assert "> **Warning:**" not in text
    assert "This pull request changes the settings `MODEL`. Their effect is included." in text
    assert "Model change: claude-sonnet-5-5 -> claude-opus-5-5" in text


@pytest.mark.parametrize("by_the_pull_request", [True, False])
def test_changed_settings(repo, monkeypatch, by_the_pull_request):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    if by_the_pull_request:
        merge_base = repo.commit(note="unrelated")
        repo.write_config(top="max_output_tokens = 4000")
    else:
        repo.write_config("claude-opus-5-5")
        merge_base = repo.commit(note="the model changes on the default branch")
    head = repo.commit(LONG)
    first = refused(repo, monkeypatch, head, merge_base)
    if by_the_pull_request:
        assert first.endswith(
            "because this pull request changes the settings that the recording was made with.** "
            "A new recording on the default branch does not help before this is merged.")
        assert ("This pull request changes `foresight.toml`. The effect of these changes was "
                "not measured.") in repo.comment()  # fmt: skip
    else:
        assert ("because the settings have changed since the recording.** A person must start "
                "a new recording. The last one cost $") in first  # fmt: skip
        assert first.endswith("for 4 jobs.")


def test_a_record_that_is_newer_than_the_branch_asks_for_an_update(repo, monkeypatch):
    merge_base = repo.commit()
    head = repo.commit(LONG)
    git(repo.root, "checkout", "--quiet", "--detach", merge_base)
    repo.write_config("claude-opus-5-5")
    later = repo.commit()
    repo.record(monkeypatch, later)
    git(repo.root, "checkout", "--quiet", "--detach", head)
    first = refused(repo, monkeypatch, head, merge_base)
    assert first.endswith(
        "because the settings differ from those of the recording.** Bringing this branch up to "
        "date with the default branch may help.")
    assert "new recording" not in repo.comment()


def test_an_earlier_merged_change_makes_the_record_out_of_date(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    merge_base = repo.commit(added=' + " Be brief."')
    head = repo.commit(LONG)
    first = refused(repo, monkeypatch, head, merge_base)
    day = repo.found()["recorded"]["recorded_on"]
    assert ("because the recorded costs are out of date.** Since they were recorded on "
            f"{day} at `{recorded[:8]}`, other merged changes altered what is sent to the model "
            "in 4 of 4 tested jobs. This pull request did not cause that. A person must start a "
            "new recording. The last one cost $") in first  # fmt: skip
    assert repo.found()["recorded"]["changed"] == [f"j0{n}.txt" for n in range(4)]


def test_a_record_of_a_later_commit_is_not_called_old(repo, monkeypatch):
    merge_base = repo.commit()
    head = repo.commit(LONG)
    git(repo.root, "checkout", "--quiet", "--detach", merge_base)
    later = repo.commit(added=' + " Be brief."')
    repo.record(monkeypatch, later)
    first = refused(repo, monkeypatch, head, merge_base)
    assert "do not come from a commit before the one where this pull request starts" in first
    assert first.endswith("Bringing this branch up to date with the default branch may help.")
    assert "did not cause" not in repo.comment() and "new recording" not in repo.comment()


def test_only_tested_jobs_show_an_earlier_change(tmp_path, monkeypatch):
    repo = Repository(tmp_path, jobs=45)
    recorded = repo.commit()
    assert repo.record(monkeypatch, recorded) == 0
    head = repo.commit(LONG)
    assert repo.report(monkeypatch, head, recorded) in (0, 1)
    info = repo.found()["recorded"]
    ran = repo.found()["cost"]["jobs_run"]
    # The jobs tested are the sample and ten more, and the sample is what was paid for.
    assert len(ran) == 30 and set(ran) < set(info["tested"]) and len(info["tested"]) == 40
    others = sorted(set(info["tested"]) - set(ran))
    assert len(others) == 10
    untested = sorted({f"j{n:02}.txt" for n in range(45)} - set(info["tested"]))

    # A change in a job that was not tested is not seen. This is the stated limit.
    git(repo.root, "checkout", "--quiet", "--detach", recorded)
    number = int(untested[-1][1:3])
    merge_base = repo.commit(added=f' + (" x" if "alpha{number} " in job else "")')
    head = repo.commit(LONG, added=f' + (" x" if "alpha{number} " in job else "")')
    assert repo.report(monkeypatch, head, merge_base) in (0, 1)
    found = repo.found()
    assert found["recorded"]["refusal"] is None and found["recorded"]["tested"] == info["tested"]
    assert found["cost"]["jobs_run"] == ran
    assert ("The other 5 jobs were not tested, so the current cost in the table may be out of "
            "date.") in repo.comment()  # fmt: skip

    # One in a job of the sample is seen, before anything is paid.
    git(repo.root, "checkout", "--quiet", "--detach", recorded)
    merge_base = repo.commit(added=f' + (" y" if "alpha{int(ran[0][1:3])} " in job else "")')
    head = repo.commit(LONG)
    first = refused(repo, monkeypatch, head, merge_base)
    assert "altered what is sent to the model in 1 of 40 tested jobs" in first

    # Precise mode tests every job.
    repo.report(monkeypatch, repo.commit(LONG, note="again"), recorded, "--mode", "precise",
                paid=False)  # fmt: skip
    info = repo.found()["recorded"]
    assert len(info["tested"]) == 45


def counter(tmp_path, job, suffix):
    """Code that adds to one job's system text a value that depends on how often it ran."""
    file = tmp_path / "count"
    return (f' + (str({suffix}) if "alpha{job} " in job and '
            f'(n := len(open({str(file)!r}, "a+").write("x") * "x" + '
            f'open({str(file)!r}).read()) - 2) >= 0 else "")')  # fmt: skip


def test_a_job_that_varies_by_itself_counts_as_the_same(repo, monkeypatch, tmp_path):
    # Three values in turn: the runs of one version differ, and one of each is the same.
    added = counter(tmp_path, 1, "n % 3")
    recorded = repo.commit(added=added)
    repo.record(monkeypatch, recorded)
    merge_base = repo.commit(added=added, note="unrelated")
    head = repo.commit(LONG, added=added)
    assert repo.report(monkeypatch, head, merge_base) == 0
    info = repo.found()["recorded"]
    assert info["self_varying"] == ["j01.txt"] and info["undecided"] == []
    assert ("1 of these jobs sends different requests from run to run. For it, one run of each "
            "commit was the same.") in repo.comment()  # fmt: skip


@pytest.mark.parametrize(("jobs", "confirmed"), [(4, False), (16, True)])
def test_undecided_jobs_are_named_unless_they_cost_too_much(tmp_path, monkeypatch, jobs, confirmed):
    repo = Repository(tmp_path, jobs=jobs)
    added = counter(tmp_path, 1, "n")  # Never the same twice.
    recorded = repo.commit(added=added)
    repo.record(monkeypatch, recorded)
    merge_base = repo.commit(added=added, note="unrelated")
    head = repo.commit(LONG, added=added)
    if confirmed:
        assert repo.report(monkeypatch, head, merge_base) in (0, 1)
        assert repo.found()["recorded"]["undecided"] == ["j01.txt"]
        text = repo.comment()
        assert "In 15 of 16 jobs tested for free, `" in text
        assert "Whether it does in `j01.txt` could not be told." in text
    else:
        first = refused(repo, monkeypatch, head, merge_base)
        assert first.endswith(
            "because it could not be confirmed that the recorded costs still apply: 1 of 4 "
            "tested jobs could not be compared.** A new recording would help only until the "
            "next merge.")


def test_a_job_that_fails_the_same_way_everywhere_counts_as_the_same(repo, monkeypatch):
    fails = 'sys.exit(3 if "alpha2 " in job else 0)'
    recorded = repo.commit(after=fails)
    assert repo.record(monkeypatch, recorded) == 0
    merge_base = repo.commit(after=fails, note="unrelated")
    head = repo.commit(LONG, after=fails)
    repo.report(monkeypatch, head, merge_base)
    info = repo.found()["recorded"]
    assert info["failing_alike"] == ["j02.txt"] and info["undecided"] == []
    assert repo.found()["cost"] is not None


def test_changed_packages_are_a_warning_and_no_refusal(repo, monkeypatch, tmp_path):
    package = tmp_path / "package.txt"
    package.write_text("1")
    added = f" + open({str(package)!r}).read()"
    recorded = repo.commit(added=added)
    repo.record(monkeypatch, recorded)
    package.write_text("2")
    merge_base = repo.commit(added=added, note="unrelated")
    head = repo.commit(LONG, added=added)
    assert repo.report(monkeypatch, head, merge_base) == 0
    assert (f"> **Warning:** `{recorded[:8]}` no longer sends what it sent when it was recorded, "
            "in 4 of 4 tested jobs. Installed packages, or files that run the jobs, may have "
            "changed. Part of the difference may not come from this pull request.") in repo.comment()


def test_a_stopped_recording_is_resumed_and_pays_only_for_missing_jobs(repo, monkeypatch, capsys):
    recorded = repo.commit()
    # Enough for some of the jobs only: a request is reserved at its highest possible cost.
    assert repo.record(monkeypatch, recorded, "0.006", "--workers", "1") == 1
    first = len(repo.client.requests)
    assert 0 < first < 4 and "THE RECORDING STOPPED EARLY" in capsys.readouterr().out
    merge_base = repo.commit(note="unrelated")
    head = repo.commit(LONG)
    line = refused(repo, monkeypatch, head, merge_base)
    assert line.endswith(
        f"because the recording is incomplete: {first} of 4 jobs {'has' if first == 1 else 'have'} a usable cost.** Start it "
        f"again for commit `{recorded}`. Only the missing jobs are paid for.")
    assert repo.record(monkeypatch, recorded) == 0
    assert len(repo.client.requests) == 4
    assert repo.report(monkeypatch, head, merge_base) == 0


@pytest.mark.parametrize("by_the_pull_request", [True, False])
def test_a_changed_job_list(repo, monkeypatch, by_the_pull_request):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    if by_the_pull_request:
        merge_base = repo.commit(note="unrelated")
    for number in (7, 8):
        repo.add_job(number)
    if not by_the_pull_request:
        merge_base = repo.commit(note="the jobs are added on the default branch")
    head = repo.commit(LONG)
    first = refused(repo, monkeypatch, head, merge_base)
    day = repo.found()["recorded"]["recorded_on"]
    assert f"because 2 of 6 jobs were added or changed since the recording on {day}.** " in first
    if by_the_pull_request:
        assert first.endswith("A new recording helps only after this is merged.")
    else:
        assert "A person must start a new recording. The last one cost $" in first


def test_from_80_to_90_percent_the_headline_names_the_jobs(tmp_path, monkeypatch):
    repo = Repository(tmp_path, jobs=7)
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    repo.add_job(9)
    merge_base = repo.commit()
    head = repo.commit(LONG)
    assert repo.report(monkeypatch, head, merge_base) == 0
    assert repo.comment().splitlines()[0].endswith("This covers 7 of the 8 jobs in the list.")
    assert len(repo.found()["recorded"]["tested"]) == 7
    assert "not tested" not in repo.comment()


def test_the_newest_record_that_passes_is_used(repo, monkeypatch):
    first = repo.commit()
    repo.record(monkeypatch, first)
    second = repo.commit(note="second")
    repo.record(monkeypatch, second)
    third = repo.commit(note="third")
    assert repo.record(monkeypatch, third, "0.004", "--workers", "1") == 1  # Incomplete.
    head = repo.commit(LONG)
    assert repo.report(monkeypatch, head, third) == 0
    info = repo.found()["recorded"]
    assert info["commit"] == second and info["records"] == 3


def test_a_new_database_is_only_for_record_and_never_replaces_one(repo, monkeypatch, capsys):
    recorded = repo.commit()
    assert command_line.main(
        ["record", "--config", str(repo.root / "foresight.toml"), "--commit", recorded,
         *pay(monkeypatch, repo.client)], apps_root=repo.folder / "apps",
    ) == 2  # fmt: skip
    assert "The main database is missing" in capsys.readouterr().out
    assert not ledger_module.DEFAULT_PATH.exists()
    assert repo.record(monkeypatch, recorded) == 0
    rows = ledger_rows()
    capsys.readouterr()
    assert repo.record(monkeypatch, recorded, "1", "--new-database") == 2
    assert "--new-database is refused" in capsys.readouterr().out and ledger_rows() == rows


def test_the_recorded_name_is_reserved(repo, monkeypatch, capsys):
    recorded = repo.commit()
    with open(repo.root / "foresight.toml", "a") as file:
        file.write(f'[versions.recorded]\ncommit = "{recorded}"\n')
    assert repo.record(monkeypatch, recorded) == 2
    assert "reserved" in capsys.readouterr().out
    assert recording.RECORDED == "recorded" and not ledger_module.DEFAULT_PATH.exists()


@pytest.mark.parametrize("arguments", [
    ["--recorded", "--changed", "x"],  # No head.
    ["--recorded", "--head", "a" * 40],  # No merge base.
    ["--recorded", "--original", "x", "--head", "a" * 40, "--merge-base", "a" * 40],
    ["--head", "a" * 40],  # No original.
])  # fmt: skip
def test_usage_errors(repo, arguments):
    assert command_line.main(["report", "--config", str(repo.root / "foresight.toml"),
                              *arguments]) == 2  # fmt: skip


def test_a_merge_base_without_the_file_uses_the_settings_of_the_pull_request(repo, monkeypatch):
    (repo.root / "foresight.toml").rename(repo.folder / "kept.toml")
    merge_base = repo.commit(note="before the configuration")
    (repo.folder / "kept.toml").rename(repo.root / "foresight.toml")
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    repo.write_config("claude-opus-5-5")
    head = repo.commit(LONG)
    first = refused(repo, monkeypatch, head, merge_base)
    assert first.endswith(
        "because the settings differ from those of the recording.** It could not be checked "
        "whether this pull request changed them.")
    assert repo.found()["check"]["differs_in"] == ["system"]  # Both ran the pull request's model.
    assert ("This pull request changes `foresight.toml`. The effect of these changes was not "
            "measured.") in repo.comment()  # fmt: skip


def test_settings_that_both_sides_change_ask_for_no_recording(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    repo.write_config(top="max_output_tokens = 4000")
    merge_base = repo.commit(note="the default branch changes a limit")
    repo.write_config(top="max_output_tokens = 3000")
    head = repo.commit(LONG)
    first = refused(repo, monkeypatch, head, merge_base)
    assert first.endswith(
        "because the settings differ from those of the recording, and this pull request also "
        "changes them.** A new recording on the default branch does not help before this is "
        "merged.")


@pytest.mark.parametrize(("jobs", "by_main", "by_the_pull_request"), [
    (4, (), range(4)),  # Every job.
    (10, (5, 6), range(5)),  # Both.
])  # fmt: skip
def test_no_recording_is_asked_for_that_cannot_help(
    tmp_path, monkeypatch, jobs, by_main, by_the_pull_request
):
    repo = Repository(tmp_path, jobs=jobs)
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    for number in by_main:
        repo.add_job(number, "changed on the default branch")
    merge_base = repo.commit(note="unrelated")
    for number in by_the_pull_request:
        repo.add_job(number, "changed by the pull request")
    head = repo.commit(LONG)
    assert repo.report(monkeypatch, head, merge_base) == 1
    assert repo.found()["newly_spent"] == 0
    first = repo.comment().splitlines()[0]
    assert first.endswith("A new recording helps only after this is merged.")
    assert "must start" not in repo.comment()


def test_a_moved_job_list_names_no_cause(repo, monkeypatch):
    for number in range(4):
        (repo.root / "jobs" / f"j{number:02}.json").write_text(f"other{number} " * 9)
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    merge_base = repo.commit(note="unrelated")
    config = repo.root / "foresight.toml"
    config.write_text(config.read_text().replace('"*.txt"', '"*.json"'))
    head = repo.commit(LONG)
    assert repo.report(monkeypatch, head, merge_base) == 1
    assert repo.found()["recorded"]["by_pull_request"] is None
    assert "It could not be checked whether this pull request changed them." in repo.comment()
    assert "must start" not in repo.comment()


@pytest.mark.parametrize(("value", "shown"), [
    ("anthropic/claude-new-9", "no price is listed for the model `anthropic/claude-new-9`, which "
                               "this pull request sets in `MODEL`"),
    ("hunter2", "this pull request sets `MODEL` to something other than a model with a listed "
                "price"),
])  # fmt: skip
def test_a_new_model_without_a_price(repo, monkeypatch, value, shown):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    repo.write_config(value)
    head = repo.commit()
    rows, sent = ledger_rows(), len(repo.client.requests)
    assert repo.report(monkeypatch, head, recorded, "--explain") == 1
    assert ledger_rows() == rows and len(repo.client.requests) == sent
    assert repo.found()["result"] == "no result" and repo.found()["newly_spent"] == 0
    first = repo.comment().splitlines()[0]
    assert first.endswith(f"The cost was not predicted, because {shown}.**")
    assert "failed in all" not in repo.comment() and "hunter2" not in repo.comment()


@pytest.mark.parametrize(("then", "env"), [
    ('[env]\nMODEL = "a"\nEXTRA = "b"\n', {"MODEL": "a", "EXTRA": "b"}),  # Other names.
    ("", {}),
    ("not = [valid", None),
])  # fmt: skip
def test_reading_the_settings_of_the_merge_base(repo, then, env):
    folder = repo.root / "settings"
    folder.mkdir()
    file = folder / "foresight.toml"
    now = (repo.root / "foresight.toml").read_text().replace('"jobs"', '"../jobs"')
    now = now.replace('repository = "."', 'repository = ".."')
    file.write_text(now.split("[env]")[0] + then)
    merge_base = repo.commit()
    file.write_text(now)
    found = recording.at_commit(load(file, versions_required=False), file, merge_base)
    assert found.env == env and not found.jobs_moved
    assert found.only_settings_differ == (env is not None)


@pytest.mark.parametrize(("refusal", "before", "cause", "expected"), [
    ("settings", True, False, "settings have changed since the recording. A person"),
    ("settings", False, False, "differ from those of the recording. Bringing this branch"),
    ("settings", None, False, "differ from those of the recording."),
    ("settings", False, True, "this pull request changes the settings"),
    ("list", True, False, "2 of 9 jobs were added or changed since the recording on D. A person"),
    ("list", False, False, "2 of 9 jobs were not in the recording of D as they are now. Bringing"),
    ("list", None, False, "2 of 9 jobs were not in the recording of D as they are now."),
    ("list", True, True, "A new recording helps only after this is merged."),
    ("list", True, None, "It could not be checked whether this pull request changed them."),
    ("outdated", True, None, "This pull request did not cause that. A person"),
    ("outdated", False, None, "Bringing this branch up to date"),
    ("outdated", None, None, "were made with other requests to the model than where"),
])  # fmt: skip
def test_reasons_claim_only_what_is_known(refusal, before, cause, expected):
    info = {"refusal": refusal, "commit": "a" * 40, "recorded_on": "D", "spent": 1,
            "jobs_recorded": 9, "jobs": 9, "added_or_changed": 2, "changed": ["x"],
            "tested": ["x"], "recorded_before_merge_base": before, "by_pull_request": cause}  # fmt: skip
    text = ". ".join(pr_report._why_no_prediction(info))
    assert expected in text.replace("..", ".")
    if before is not True:
        assert "new recording." not in text and "did not cause" not in text


def test_one_deleted_job_and_many_added_ones(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    merge_base = repo.commit(note="unrelated")
    (repo.root / "jobs" / "j00.txt").unlink()
    for number in range(4, 8):
        repo.add_job(number)
    head = repo.commit(LONG)
    first = refused(repo, monkeypatch, head, merge_base)
    assert "because 4 of 7 jobs were added or changed since the recording" in first
    assert first.endswith("A new recording helps only after this is merged.")


def test_the_recorded_commit_as_merge_base_is_never_refused(repo, monkeypatch, tmp_path):
    added = counter(tmp_path, 1, "n")  # Never the same twice.
    recorded = repo.commit(added=added)
    repo.record(monkeypatch, recorded)
    head = repo.commit(LONG, added=added)
    assert repo.report(monkeypatch, head, recorded) in (0, 1)
    info = repo.found()["recorded"]
    assert info["refusal"] is None and info["undecided"] == []
    assert info["sends_other_than_recorded"] == []  # A job that varies says nothing.
    assert repo.found()["cost"] is not None


def test_undecided_jobs_of_the_sample_count_by_themselves(tmp_path, monkeypatch):
    repo = Repository(tmp_path, jobs=40)
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    head = repo.commit(LONG)
    merge_base = repo.commit(note="unrelated")
    git(repo.root, "checkout", "--quiet", "--detach", head)
    assert repo.report(monkeypatch, head, merge_base, paid=False) in (0, 1)
    info = repo.found()["recorded"]
    config = recording.with_recorded(
        load(repo.root / "foresight.toml", versions_required=False), recorded)  # fmt: skip
    runs = check.recorded_runs(config, "recorded", ledger_module.DEFAULT_PATH)
    costs = {job: run.used_cost for job, run in runs.items()}
    # Just over 10% of the sample, which is less than 10% of all 40 jobs.
    chosen, sample = [], sum(costs[job] for job in info["sample"])
    for job in sorted(info["sample"], key=costs.get):
        chosen.append(job)
        if 10 * sum(costs[one] for one in chosen) > sample:
            break
    assert 10 * sum(costs[one] for one in chosen) <= sum(costs.values())
    judge = check.judge

    def unclear(before, after, job):
        found = judge(before, after, job)
        return found | {"verdict": check.UNDECIDABLE, "reason": "test"} if job in chosen else found

    monkeypatch.setattr(check, "judge", unclear)
    first = refused(repo, monkeypatch, head, merge_base)
    assert f"{len(chosen)} of 40 tested jobs could not be compared" in first


def test_the_ai_is_not_paid_without_a_prediction(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    unrelated = repo.commit(note="unrelated")
    changed = repo.commit(added=' + " Be brief."')
    head = repo.commit(LONG)
    # Refused by the test of the jobs.
    refused(repo, monkeypatch, head, changed, "--explain")
    # Refused before it: the settings differ.
    repo.write_config(top="max_output_tokens = 4000")
    limited = repo.commit(LONG)
    refused(repo, monkeypatch, limited, unrelated, "--explain")
    # Nothing that is sent changes, and the record cannot be used.
    later = repo.commit(LONG, note="only a comment")
    rows, sent = ledger_rows(), len(repo.client.requests)
    assert repo.report(monkeypatch, later, limited, "--explain") == 0
    assert repo.found()["result"] == "no change found"
    assert ledger_rows() == rows and len(repo.client.requests) == sent


def test_an_error_in_the_test_of_the_jobs_is_a_refusal(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    head = repo.commit(LONG)
    run = check._run

    def breaks(config, names, *arguments, **options):
        if names[0] == "recorded":
            raise RuntimeError(f"boom at {Path.home()}/secret")
        return run(config, names, *arguments, **options)

    monkeypatch.setattr(check, "_run", breaks)
    first = refused(repo, monkeypatch, head, recorded)
    assert ("because it could not be confirmed that the recorded costs still apply: the test "
            "could not be completed.** Problem: `RuntimeError: boom at ~/secret`") in first
    assert "until the next merge" not in repo.comment()


def test_an_input_edited_after_the_test_is_not_paid_for(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    head = repo.commit(LONG)
    confirm = recording.confirm

    def edits(*arguments, **options):
        found = confirm(*arguments, **options)
        repo.add_job(1, "edited")
        return found

    monkeypatch.setattr(recording, "confirm", edits)
    rows = ledger_rows()
    assert repo.report(monkeypatch, head, recorded) == 1
    assert "inputs changed since the original run" in repo.found()["problem"]
    assert ledger_rows() == rows and repo.found()["newly_spent"] == 0


def test_recording_and_paid_runs_fix_the_order_of_sets(repo, monkeypatch):
    added = ' + " seed=" + str(os.environ.get("PYTHONHASHSEED"))'
    recorded = repo.commit(added=added)
    repo.record(monkeypatch, recorded)
    head = repo.commit(LONG, added=added)
    repo.report(monkeypatch, head, recorded)
    with sqlite3.connect(ledger_module.DEFAULT_PATH) as db:
        sent = db.execute("SELECT app_version, request_json FROM requests").fetchall()
    assert {row[0].split("@")[0] for row in sent} == {"recorded", "head"}
    assert all(json.loads(row[1])["system"].endswith(" seed=0") for row in sent)


def test_a_damaged_database_is_a_message(repo, monkeypatch, capsys):
    head = repo.commit()
    ledger_module.DEFAULT_PATH.write_bytes(b"not a database" * 100)
    assert repo.report(monkeypatch, head, head) == 1
    assert "Error: a database cannot be read or used" in capsys.readouterr().out


def test_a_recorded_model_without_a_price_is_a_refusal(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    with sqlite3.connect(ledger_module.DEFAULT_PATH) as db:
        db.execute("UPDATE requests SET request_model = 'old-model', cache_read_tokens = 5")
    head = repo.commit(LONG)
    first = refused(repo, monkeypatch, head, recorded)
    assert first.endswith("because no price is listed for the model `old-model` of the "
                          "recording.**")  # fmt: skip


@pytest.mark.parametrize("command", [
    ["run", "--version", "x"], ["predict", "--original", "x", "--changed", "y"],
    ["report", "--original", "x", "--changed", "y"],
    ["report", "--recorded", "--head", "a" * 40, "--merge-base", "a" * 40],
    ["check", "--original", "x", "--changed", "y"],
    ["rehearse", "--version", "x"],
])  # fmt: skip
def test_no_other_command_starts_a_database(repo, capsys, command):
    arguments = [*command, "--config", str(repo.root / "foresight.toml"), "--new-database"]
    with pytest.raises(SystemExit):
        command_line.main(arguments)
    assert "unrecognized arguments: --new-database" in capsys.readouterr().err
    assert not ledger_module.DEFAULT_PATH.exists()


def test_a_new_database_is_not_left_without_a_word(repo, monkeypatch, capsys):
    recorded = repo.commit()
    (repo.root / "profile.sb").write_text("(version 1)")
    repo.write_config(top='sandbox_profile = "profile.sb"')
    monkeypatch.setattr(confine, "available", lambda: False)
    assert repo.record(monkeypatch, recorded) == 2
    assert "sandbox-exec is missing" in capsys.readouterr().out
    assert not ledger_module.DEFAULT_PATH.exists()
    repo.write_config()

    def breaks(*_, **__):
        raise RuntimeError("boom")

    monkeypatch.setattr(recording, "record", breaks)
    with pytest.raises(RuntimeError):
        repo.record(monkeypatch, recorded)
    assert "No request was sent." in capsys.readouterr().out


def busy(monkeypatch, client, error, *, after):
    """Let the provider answer after requests, and then refuse every one with error."""
    create, left, lock = client.create, [after], threading.Lock()

    def refusing(**request):
        with lock:
            left[0] -= 1
            answered = left[0] >= 0
        if answered:
            return create(**request)
        raise error

    monkeypatch.setattr(client, "create", refusing)


@pytest.mark.parametrize(("error", "status"), [
    (anthropic.RateLimitError, 429), (anthropic.InternalServerError, 529),
])  # fmt: skip
def test_a_busy_provider_stops_a_recording_that_can_be_completed(
    repo, monkeypatch, tmp_path, capsys, error, status
):
    monkeypatch.setitem(gateway.LIVE, "pauses", (0, 0, 0))
    monkeypatch.setitem(gateway.LIVE, "hold", 0)
    # The jobs that failed once are still waiting for their repeat when paying stops.
    monkeypatch.setattr(runner_module, "RETRY_WAIT", 1)
    recorded = repo.commit()
    with monkeypatch.context() as outage:
        busy(outage, repo.client, http_error(error, status), after=1)
        assert repo.record(monkeypatch, recorded) == 1
    out = capsys.readouterr().out
    assert "THE RECORDING STOPPED EARLY" in out and str(status) in out
    assert "To continue, start again with the same commit." in out and "Starting again cannot" not in out
    assert len(repo.client.requests) == 1
    assert repo.record(monkeypatch, recorded) == 0
    # Only the three jobs without an answer were paid for.
    sent = [request["messages"][0]["content"] for request in repo.client.requests]
    assert len(sent) == len(set(sent)) == 4


def test_the_summary_says_when_starting_again_cannot_help(repo, monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(gateway.LIVE, "pauses", (0, 0, 0))
    recorded = repo.commit()
    summary = tmp_path / "summary.md"
    # One job at a time: two of them fail twice each before the third stops the paying.
    busy(monkeypatch, repo.client, http_error(anthropic.RateLimitError, 429), after=1)
    assert repo.record(monkeypatch, recorded, "1", "--workers", "1",
                       "--summary", str(summary)) == 1  # fmt: skip
    text = summary.read_text()
    assert "- 2 of 4 jobs ended without a usable cost" in text
    assert "- Starting again cannot make this recording usable." in text
    assert "record a newer commit of the default branch" in text and "To continue" not in text


def test_a_small_limit_stops_jobs_that_run_at_once(repo, monkeypatch, tmp_path, capsys):
    create = repo.client.create

    def slow(**request):  # So that the reservations of all jobs are held together.
        time.sleep(0.5)
        return create(**request)

    monkeypatch.setattr(repo.client, "create", slow)
    recorded = repo.commit()
    summary = tmp_path / "summary.md"
    assert repo.record(monkeypatch, recorded, "0.012", "--summary", str(summary)) == 1
    first = len(repo.client.requests)
    text = summary.read_text()
    assert 0 < first < 4 and "of $0.0120\n" in text and "- Used of the dollar limit: $0.00" in text
    assert "every request first reserves its highest possible price" in text
    assert "Starting again with the same limit can go on" in text
    # The same limit goes further, as the summary says. It may stop again.
    repo.record(monkeypatch, recorded, "0.012")
    assert len(repo.client.requests) > first


@pytest.mark.parametrize(("stopped", "counted", "expected"), [
    ("experiment", 100, "can go on"),
    ("experiment", 9_000_000, "must be at least $0.0141."),
    ("experiment", 4_999_990, "is not known"),
    ("total", 100, "A higher dollar limit alone does not help."),
])  # fmt: skip
def test_what_a_stop_by_the_limit_means(stopped, counted, expected):
    name = "total" if stopped == "total" else "'record-x'"
    reason = (f"{gateway.BLOCKED}: Request blocked by the {name} limit of $0.0100: $0.0090 is used "
              "or reserved, and this request could cost up to $0.0050.")  # fmt: skip
    assert expected in command_line._money_limit(reason, counted, 10_000_000, 10_000_000)[-1]
    assert command_line._money_limit("interrupted", counted, 10_000_000, 10_000_000) == []


def test_a_setting_that_only_looks_like_a_model_is_no_refusal(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    path = repo.root / "foresight.toml"
    path.write_text(path.read_text() + 'PROMPT_FILE = "claude-review-v2.md"\n')  # In [env].
    head = repo.commit(LONG)
    assert repo.report(monkeypatch, head, recorded) == 0
    assert repo.found()["recorded"]["refusal"] is None and repo.found()["cost"] is not None
    assert "no price is listed" not in repo.comment()


def test_a_newer_expired_record_is_noted_and_refuses_nothing(repo, monkeypatch):
    recorded = repo.commit()
    repo.record(monkeypatch, recorded)
    head = repo.commit(LONG)
    assert repo.report(monkeypatch, head, recorded, "--newer-record-expired") == 0
    assert "> **Warning:** A newer recording has expired on GitHub" in repo.comment()


def test_starting_again_is_not_advised_at_the_total_limit():
    total = "blocked by the spending limit: the request is not sent by the total limit of $75.00"
    assert command_line._again(3, 10, 0, total) == []
    assert command_line._again(3, 10, 0, "blocked by the spending limit")[0].startswith("To continue")
    # Jobs that sent nothing are not finished either, and would fail in the same way again.
    assert command_line._again(3, 10, 0, None)[0].startswith("If the log names a problem")


def spent_elsewhere(dollars):
    """Add a row of an earlier, costly experiment to the database."""
    ledger = ledger_module.Ledger(ledger_module.DEFAULT_PATH, total_limit=from_dollars(1000))
    ledger.reserve(
        amount=from_dollars(dollars), experiment="earlier", experiment_limit=from_dollars(1000),
        app_type="single_turn", job_id="job", app_version="original", run_number=1, step=1,
        request_key="earlier", request_model="claude-sonnet-5-5", request_json="{}",
    )  # fmt: skip
    ledger.close()


@pytest.mark.parametrize("options", [
    ["--total-limit", "100"],
    ["--total-limit", "0"], ["--total-limit=-1"], ["--total-limit", "nan"],
    ["--total-limit", "inf"], ["--total-limit", "1e3"], ["--total-limit", "0.0000000001"],
    ["--total-limit", "a lot"], ["--total-limit", ""],
])  # fmt: skip
def test_a_total_limit_that_is_refused(repo, monkeypatch, capsys, options):
    if options == ["--total-limit", "100"]:  # A good value, outside GitHub Actions.
        because = "only for GitHub Actions"
    else:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        because = "above zero"
    commit = repo.commit()
    assert repo.record(monkeypatch, commit, "1", *options) == 2
    assert because in capsys.readouterr().out
    assert repo.report(monkeypatch, commit, commit, *options) == 2
    assert because in capsys.readouterr().out
    assert not ledger_rows() and not (repo.folder / "apps").exists()  # Nothing ran.


def test_the_total_limit_needs_a_paid_run_with_recorded_costs(repo, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    commit = repo.commit()
    assert repo.report(monkeypatch, commit, commit, "--total-limit", "100", paid=False) == 2
    assert "needs --paid" in capsys.readouterr().out
    assert command_line.main(
        ["report", "--config", str(repo.root / "foresight.toml"), "--original", "a",
         "--changed", "b", "--total-limit", "100"]) == 2  # fmt: skip
    assert "only for --recorded" in capsys.readouterr().out
    for command in (["run", "--version", "a"], ["predict", "--original", "a", "--changed", "b"],
                    ["check"]):  # fmt: skip
        with pytest.raises(SystemExit):
            command_line._parser().parse_args(
                [*command, "--config", "x", "--total-limit", "100"])  # fmt: skip
        assert "unrecognized arguments: --total-limit" in capsys.readouterr().err


def test_beyond_seventy_five_dollars_only_with_the_option(repo, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    first = repo.commit()
    assert repo.record(monkeypatch, first) == 0
    spent_elsewhere(80)
    second = repo.commit(LONG)
    rows, sent = len(ledger_rows()), len(repo.client.requests)
    capsys.readouterr()

    summary = tmp_path / "summary.md"
    assert repo.record(monkeypatch, second, "90", "--summary", str(summary)) == 1
    assert (len(ledger_rows()), len(repo.client.requests)) == (rows, sent)
    for text in (capsys.readouterr().out, summary.read_text()):
        assert "It was the $75.0000 limit of the whole database." in text
        assert "raise total-dollars in the recording workflow" in text

    # A pull request: the database already used the total, so nothing is paid.
    assert repo.report(monkeypatch, second, first) == 1
    assert (len(ledger_rows()), len(repo.client.requests)) == (rows, sent)
    said = repo.comment().splitlines()[0]
    assert "The $75.0000 limit of the whole database was already used before this run." in said
    assert "raise total-dollars in the pull request workflow" in said
    assert "already used, plus max-dollars ($1.0000)" in said
    assert repo.found()["newly_spent"] == 0

    # Also with the AI step: the guard blocks it, and nothing is paid.
    assert repo.report(monkeypatch, second, first, "--explain") == 1
    assert (len(ledger_rows()), len(repo.client.requests)) == (rows, sent)
    assert "was already used before this run." in repo.comment().splitlines()[0]
    assert repo.found()["newly_spent"] == 0

    assert repo.report(monkeypatch, second, first, "--total-limit", "100") == 0
    assert repo.found()["newly_spent"] > 0

    third = repo.commit(LONG + LONG)
    sent = len(repo.client.requests)
    assert repo.record(monkeypatch, third, "90", "--total-limit", "100") == 0
    assert len(repo.client.requests) == sent + 4

    # Room for less than one request: the run is stopped, and the comment names the limit.
    spent = ledger_module.Ledger(ledger_module.DEFAULT_PATH)
    total = f"{(spent.amount_used() + 1000) / 1e9:.9f}"
    spent.close()
    fourth = repo.commit(LONG + SHORT)
    sent = len(repo.client.requests)
    assert repo.report(monkeypatch, fourth, third, "--total-limit", total) == 1
    assert len(repo.client.requests) == sent
    text = repo.comment()
    assert f"limit of the whole database" in text and "$75" not in text
    assert "raise total-dollars in the pull request workflow" in text


@pytest.mark.parametrize(("actions", "stopped", "completable", "expected", "absent"), [
    (True, "total", True, "max-dollars must be raised too, to at least $0.0141.", "new recording"),
    (True, "total", False, "A new recording needs a higher total-dollars", "same commit"),
    (False, "total", False, "A higher dollar limit alone does not help.", "total-dollars"),
    (True, "record-x", False, "A new recording may need a higher max-dollars.", "same"),
])  # fmt: skip
def test_the_advice_does_not_contradict_itself(
    monkeypatch, actions, stopped, completable, expected, absent
):
    if actions:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
    name = stopped if stopped == "total" else f"'{stopped}'"
    reason = (f"{gateway.BLOCKED}: Request blocked by the {name} limit of $0.0100: $0.0090 is used "
              "or reserved, and this request could cost up to $0.0050.")  # fmt: skip
    lines = command_line._money_limit(
        reason, 9_000_000, 10_000_000, 10_000_000, completable=completable
    )  # fmt: skip
    text = " ".join(lines[1:])
    assert expected in text and absent not in text
    # With room under max-dollars, only total-dollars needs to be raised.
    roomy = command_line._money_limit(reason, 100, 10_000_000, 10_000_000)
    assert "max-dollars must be raised too" not in " ".join(roomy)
