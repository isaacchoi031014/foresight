"""Static analysis on small Git repositories, and the grouping of jobs by execution path."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from foresight import code_impact
from foresight.code_impact import (
    changed_code,
    distinctive,
    group_jobs,
    read_path,
    statically_affected,
)

BASE = {
    "app/main.py": '''\
"""The entry."""
from app import review, describe

LIMIT = 3


def run(command, text):
    if command == "review":
        return review.start(text)
    return describe.start(text)
''',
    "app/review.py": """\
def start(text):
    return ask(prompt(text))


def prompt(text):
    return settings.review_prompt.system + text


def unused(text):
    return text
""",
    "app/describe.py": """\
def start(text):
    def shorten(part):
        return part[:10]

    return ask(shorten(text))
""",
    "app/settings/prompts.toml": '''\
[review_prompt]
system = """You review code.
title: a line that only looks like a setting
"""

[describe_prompt]
system = "You describe code."
''',
    "README.md": "Hello\n",
    "tests/test_app.py": "def test_run():\n    pass\n",
}
REVIEW = {("app/main.py", "run"), ("app/review.py", "start"), ("app/review.py", "prompt")}
DESCRIBE = {
    ("app/main.py", "run"), ("app/describe.py", "start"),
    ("app/describe.py", "start.<locals>.shorten"),
}  # fmt: skip
PATHS = {"r1": frozenset(REVIEW), "r2": frozenset(REVIEW), "d1": frozenset(DESCRIBE)}


@pytest.fixture
def commit(tmp_path):
    """Return a function that changes files and compares the result with the base."""

    def git(*arguments):
        env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "HOME": str(tmp_path)}
        for role in ("AUTHOR", "COMMITTER"):
            env |= {f"GIT_{role}_NAME": "t", f"GIT_{role}_EMAIL": "t@example.com"}
        done = subprocess.run(["git", "-C", str(tmp_path), *arguments], env=env, check=True,
                              capture_output=True, text=True)  # fmt: skip
        return done.stdout.strip()

    def save(files):
        for name, text in files.items():
            path = tmp_path / name
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        git("add", "-A")
        git("commit", "-q", "-m", "x")
        return git("rev-parse", "HEAD")

    git("init", "-q")
    base = save(BASE)

    def compare(files):
        new = save(files)
        return changed_code(tmp_path, base, new, frozenset().union(*PATHS.values()))

    return compare


def edit(name, old, new):
    assert BASE[name].count(old) >= 1
    return {name: BASE[name].replace(old, new, 1)}


def test_a_changed_function_affects_the_jobs_that_execute_it(commit):
    change = commit(edit("app/review.py", "ask(prompt(text))", "ask(prompt(text), 2)"))
    assert change.functions == {("app/review.py", "start")}
    assert not change.module_files and not change.empty and not change.cut
    assert statically_affected(change, PATHS) == {"r1", "r2"}
    assert "+    return ask(prompt(text), 2)" in change.text


def test_a_nested_function_has_pythons_name(commit):
    change = commit(edit("app/describe.py", "part[:10]", "part[:20]"))
    assert change.functions == {("app/describe.py", "start.<locals>.shorten")}
    assert statically_affected(change, PATHS) == {"d1"}


def test_code_outside_functions_affects_every_job_of_the_file(commit):
    change = commit(edit("app/main.py", "LIMIT = 3", "LIMIT = 4"))
    assert change.module_files == {"app/main.py"}
    assert statically_affected(change, PATHS) == set(PATHS)


def test_a_prompt_affects_the_functions_that_read_its_section(commit):
    change = commit(edit("app/settings/prompts.toml", "a line that", "another line that"))
    assert change.readers == {("app/review.py", "prompt")}
    assert statically_affected(change, PATHS) == {"r1", "r2"}
    # The place where the prompt is read is shown too.
    assert "prompt mentions review_prompt" in change.text
    assert "settings.review_prompt.system + text" in change.text


def test_ignored_files_leave_nothing(commit):
    change = commit({"README.md": "Bye\n", "tests/test_app.py": "x = 1\n"})
    assert change.empty and change.text == ""
    assert statically_affected(change, PATHS) == set()


def test_a_function_that_no_job_executes_is_only_named(commit):
    change = commit(edit("app/review.py", "def unused(text):\n    return text",
                         "def unused(text):\n    return text * 2"))  # fmt: skip
    assert change.empty
    assert "app/review.py: unused" in change.text and "text * 2" not in change.text


def test_a_new_method_that_can_replace_an_executed_one_is_kept(commit):
    base = "class Base:\n    def title(self):\n        return 1\n\n\nclass Child(Base):\n    pass\n"
    more = base.replace("    pass\n", "    def other_thing(self):\n        pass\n\n    def title(self):\n        return 2\n")
    old = code_impact._functions(more)
    assert ("Child.title", 10, 11) in old
    # The executed code calls start(). A second function of that name in the same file counts.
    name = "app/review.py"
    text = BASE[name] + "\n\nclass Other:\n    def start(self):\n        return 7\n"
    change = commit({name: text})
    assert not change.empty and "+        return 7" in change.text


def test_a_heading_inside_a_text_is_not_a_comment():
    source = 'def f():\n    return """\n# A heading\n"""\n\n# A comment\nx = 1  # Another\n'
    assert code_impact._comments(source) == {6}
    assert code_impact._touched(source, [3]) == ({"f"}, False)
    assert code_impact._touched(source, [6]) == (set(), False)


def test_unused_code_is_shown_if_the_changed_code_calls_it(commit):
    files = edit("app/review.py", "ask(prompt(text))", "helper_function(text)")
    change = commit(files | {"app/extra.py": "def helper_function(text):\n    return ask(text)\n"})
    assert "+    return ask(text)" in change.text
    # A chain of new functions is followed.
    files["app/extra.py"] = "def helper_function(text):\n    return second_helper(text)\n"
    change = commit(files | {"app/more.py": "def second_helper(text):\n    return 5\n"})
    assert "+    return 5" in change.text


def test_a_new_file_that_nothing_uses(commit):
    change = commit({"app/new.py": "def fresh_thing():\n    pass\n"})
    assert change.empty and "app/new.py: fresh_thing" in change.text


def test_a_deleted_file(commit):
    change = commit({"app/describe.py": None})
    assert ("app/describe.py", "start") in change.functions
    assert "+++ deleted" in change.text
    assert statically_affected(change, PATHS) == {"d1"}


def test_a_renamed_file_keeps_its_old_name_for_the_paths(commit):
    renamed = BASE["app/describe.py"].replace("part[:10]", "part[:11]")
    change = commit({"app/describe.py": None, "app/new_name.py": renamed})
    assert "--- app/describe.py\n+++ app/new_name.py" in change.text
    assert statically_affected(change, PATHS) == {"d1"}


def test_comments_change_nothing(commit):
    change = commit(edit("app/main.py", "LIMIT = 3", "LIMIT = 3\n# A remark\n"))
    assert not change.module_files and statically_affected(change, PATHS) == set()


def test_a_changed_dependency_is_named(commit):
    change = commit({"pyproject.toml": "[project]\nname = 'x'\n"})
    assert not change.empty and "Changed dependency files: pyproject.toml" in change.text


def test_too_much_code_counts_as_affecting_everything(commit, monkeypatch):
    monkeypatch.setattr(code_impact, "MAX_CHARACTERS", 50)
    change = commit(edit("app/review.py", "ask(prompt(text))", "ask(prompt(text), 2)"))
    assert change.cut and change.text.index("Functions that the jobs") == 52
    assert statically_affected(change, PATHS) == set(PATHS)


def test_too_many_references_are_only_left_out(commit, monkeypatch):
    monkeypatch.setattr(code_impact, "MAX_REFERENCES", 50)
    change = commit(edit("app/review.py", "return settings", "return  settings"))
    assert not change.cut and "# Further places are left out." in change.text


def test_the_lines_of_the_application_are_counted(commit):
    change = commit(edit("app/main.py", "LIMIT = 3", "LIMIT = 4"))
    code = sum(t.count("\n") for f, t in BASE.items() if f.startswith("app/"))
    assert change.all_lines == code
    assert 0 < change.kept_lines < code


# --- Groups ---


def test_jobs_with_the_same_path_form_a_group():
    assert group_jobs(PATHS) == [["d1"], ["r1", "r2"]]
    assert group_jobs({}) == []
    assert group_jobs({"a": frozenset(), "b": frozenset()}) == [["a", "b"]]


def test_similar_paths_are_merged_and_different_ones_are_not():
    common = {("f", str(i)) for i in range(10)}
    paths = {
        "a": frozenset(common),
        "b": frozenset(common | {("f", "x")}),
        "c": frozenset({("g", str(i)) for i in range(10)}),
    }
    assert group_jobs(paths) == [["a", "b"], ["c"]]
    assert group_jobs(dict(reversed(paths.items()))) == [["a", "b"], ["c"]]


def test_there_are_never_too_many_groups():
    paths = {f"j{i:02}": frozenset({("f", str(i))}) for i in range(20)}
    groups = group_jobs(paths)
    assert len(groups) == code_impact.MAX_GROUPS
    assert sorted(job for group in groups for job in group) == sorted(paths)


def test_the_functions_that_distinguish_a_group():
    groups = group_jobs(PATHS)
    assert distinctive(groups, PATHS)[1] == [("app/review.py", "prompt"), ("app/review.py", "start")]


def test_a_missing_path_is_refused():
    with pytest.raises(ValueError, match="No execution path"):
        read_path(None)


# --- The recorder of execution paths ---


def test_the_recorder_lists_the_executed_functions(tmp_path):
    source, work = tmp_path / "source", tmp_path / "work"
    (source / "app").mkdir(parents=True)
    (source / ".venv").mkdir()
    (work / "output").mkdir(parents=True)
    (work / "tmp").mkdir()
    (source / ".venv" / "library.py").write_text("def inside():\n    pass\n")
    (source / "app" / "main.py").write_text(
        "import sys\nsys.path.append(sys.argv[1])\nimport library\n"
        "class A:\n    def used(self):\n        library.inside()\n    def unused(self):\n        pass\n"
        "A().used()\n"
    )
    folder = Path(code_impact.__file__).parent / "path_trace"
    env = {"PYTHONPATH": str(folder), "FORESIGHT_TRACE_ROOT": str(source), "TMPDIR": str(work / "tmp")}
    command = [sys.executable, str(source / "app" / "main.py"), str(source / ".venv")]
    subprocess.run(command, env=env, check=True)
    path = read_path((work / "output" / "result.json").read_text())
    assert ("app/main.py", "A.used") in path
    assert ("app/main.py", "A.unused") not in path
    assert not any("library" in file for file, _ in path)
    # Without the setting, nothing is recorded.
    (work / "output" / "result.json").unlink()
    del env["FORESIGHT_TRACE_ROOT"]
    subprocess.run(command, env=env, check=True)
    assert not (work / "output" / "result.json").exists()


def test_a_path_survives_the_result_file(tmp_path):
    assert read_path(json.dumps([["a.py", "f"]])) == {("a.py", "f")}
