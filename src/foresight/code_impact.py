"""Finds the code of an application that a change concerns, and groups jobs by the code they execute.

Steps 1 and 2 of docs/predictor/v6/method.md. Nothing here calls an API. The changed
code comes from Git, and the executed functions from a rehearsal with the recorder in
path_trace/. A function is written as (file, qualified name), as Python names it.
"""

import ast
import io
import json
import re
import tokenize
from collections import Counter
from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from foresight.versions import _git

Function = tuple[str, str]

MAX_CHARACTERS = 40_000  # Of changed code. If there is more, something is missing.
MAX_REFERENCES = 12_000  # Characters of code that refers to it, which is only a help.
MIN_NAME, MAX_MENTIONS = 4, 15  # Shorter or more common names say too little.
SHOWN_MENTIONS = 3  # Further functions that mention a name are only listed.
AROUND = 4  # Lines shown before and after a mention.
SHOWN_UNUSED = 40  # Changed functions that no job executes.
SAME_PATH = 0.70  # Groups that share this much of their functions are merged.
MAX_GROUPS = 12

_IGNORED_FOLDERS = {"tests", "test", "docs", "doc", ".github", ".git", "examples"}
_IGNORED_SUFFIXES = {".md", ".rst", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".lock", ".pdf"}
_DEPENDENCIES = {"pyproject.toml", "setup.py", "setup.cfg", "package.json", "uv.lock",
                 "poetry.lock", "package-lock.json"}  # fmt: skip
# Ignored files that may still hold a prompt, and root documents that hardly do.
# Text files of examples/ are ignored too, and may also hold one.
_MAY_HOLD_PROMPTS = {".md", ".rst", ".pdf"}
_TEST_AND_DOC_FOLDERS = {"tests", "test", "docs", "doc", ".github"}
_DOCUMENTS = re.compile(
    r"README|CHANGELOG|CHANGES|HISTORY|NEWS|CONTRIBUTING|CODE_OF_CONDUCT|SECURITY|SUPPORT"
    r"|LICEN[CS]E|NOTICE|AUTHORS", re.IGNORECASE,
)  # fmt: skip
_HUNK = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_SECTION = re.compile(r"\s*\[+\s*[\"']?([\w.\-]+)[\"']?\s*\]+\s*(?:#.*)?$")
_KEY = re.compile(r"\s*[\"']?([\w.\-]+)[\"']?\s*[=:]")


@dataclass(frozen=True)
class Change:
    """What a change concerns, reduced to the code that matters."""

    text: str  # The changed code and the references to it.
    functions: frozenset[Function]  # Changed functions, as named in the old version.
    module_files: frozenset[str]  # Python files changed outside functions, as in the old version.
    readers: frozenset[Function]  # Executed functions that mention a changed setting or text.
    unclear: bool  # A changed setting or text has only names that say too little.
    empty: bool  # No changed code can be reached, so nothing is left to judge.
    cut: bool  # The changed code was too long, so something is missing from it.
    all_lines: int  # Lines of code in the application, and in the text.
    kept_lines: int


@dataclass(frozen=True)
class _File:
    old: str | None  # Its path in each version, or None if it does not exist there.
    new: str | None
    diff: str
    old_lines: frozenset[int]  # The changed lines.
    new_lines: frozenset[int]


@dataclass(frozen=True)
class _Hunk:
    """One connected part of a file's difference."""

    file: _File
    text: str
    functions: frozenset[str]  # The functions it changes, in either version.


# --- Step 1: static analysis ---


def changed_code(repository: Path, old: str, new: str, executed: Set[Function]) -> Change:
    """Reduce the difference between two commits to the code that the jobs can meet.

    executed holds the functions that any job executed on the old version.
    """
    ran_files = {file for file, _ in executed}
    files, dependencies = _files(repository, old, new)
    sources = {f: _show(repository, old, f) for f in sorted(ran_files) if f.endswith(".py")}
    bodies = {
        (path, name): (first, source.splitlines()[first - 1 : last])
        for path, source in sources.items()
        for name, first, last in _functions(source)
        if (path, name) in executed
    }

    known = "\n".join(line for _, lines in bodies.values() for line in lines)
    ran_names = {name.split(".")[-1] for _, name in executed}

    functions, modules, readers, unclear = set(), set(), set(), False
    names: dict[str, bool] = {}  # In order of appearance. True for a setting or text.
    hunks, waiting = [], []  # Hunks that matter, and those that perhaps do.
    for file in files:
        before = _show(repository, old, file.old) if file.old else ""
        after = _show(repository, new, file.new) if file.new else ""
        if not _is_python(file):
            own = _keys(before, file.old_lines) | _keys(after, file.new_lines)
            own |= {PurePosixPath(file.new or file.old).name: None}
            met = [_mentioning(name, bodies, setting=True) for name in own]
            readers |= {function for found in met for function in found or ()}
            unclear |= not any(met) and any(found is None for found in met)
            names |= dict.fromkeys(own, True)
            hunks += [_Hunk(file, text, frozenset()) for text, _, _ in _hunks(file.diff)]
            continue
        for text, removed, added in _hunks(file.diff):
            was, outside_old = _touched(before, removed)
            now, outside_new = _touched(after, added)
            touched = frozenset(was | now)
            if file.old:
                functions |= {(file.old, name) for name in touched}
            if outside_old or outside_new:
                modules |= {file.old} if file.old else set()
            hunk = _Hunk(file, text, touched)
            ran = any((file.old, name) in executed for name in touched)
            matters = ran or (
                file.old in ran_files
                # A new method can replace an inherited one that the jobs execute.
                and (outside_old or outside_new or _named(hunk, known) or _ends(hunk) & ran_names)
            )
            (hunks if matters else waiting).append(hunk)
    # Code that no job executes matters if the added lines of another kept part name it.
    found = True
    while found:
        added = "\n".join(_added(hunk.text) for hunk in hunks)
        found = [hunk for hunk in waiting if _named(hunk, added)]
        hunks += found
        waiting = [hunk for hunk in waiting if hunk not in found]
    for hunk in hunks:
        names |= dict.fromkeys((name.split(".")[-1] for name in sorted(hunk.functions)), False)

    # Settings and prompts come first: they are short, and changes there matter most.
    order = {file: number for number, file in enumerate(files)}
    hunks.sort(key=lambda h: (_is_python(h.file), h.file.old not in ran_files, order[h.file]))
    parts, last = [], None
    for hunk in hunks:
        if hunk.file is not last:
            last = hunk.file
            parts.append(f"--- {last.old or 'new file'}\n+++ {last.new or 'deleted'}")
        parts[-1] += "\n" + hunk.text
    unused = dict.fromkeys(
        f"{hunk.file.new or hunk.file.old}: {name}"
        for hunk in waiting
        for name in sorted(hunk.functions) or ["module level"]
    )
    if unused:
        listed = list(unused)
        more = f", and {len(listed) - SHOWN_UNUSED} more" if len(listed) > SHOWN_UNUSED else ""
        parts.append("Also changed, but not executed by any job and not named in the code above: "
                     + ", ".join(listed[:SHOWN_UNUSED]) + more)  # fmt: skip
    if dependencies:
        parts.append("Changed dependency files: " + ", ".join(dependencies))
    text = "\n\n".join(parts)
    cut = len(text) > MAX_CHARACTERS
    text = text[:MAX_CHARACTERS]
    references = _references(names, bodies)
    if references:
        text += (
            "\n\nFunctions that the jobs execute and that mention a changed name, "
            "as they were before the change:\n" + "\n".join(references)
        )
    return Change(
        text=text,
        functions=frozenset(functions),
        module_files=frozenset(modules),
        readers=frozenset(readers),
        unclear=unclear,
        empty=not hunks and not dependencies,
        cut=cut,
        all_lines=_code_lines(repository, old),
        kept_lines=text.count("\n") + 1,
    )


def tracked_files(repository: Path, commit: str) -> set[str]:
    """Return the files that Git holds at a commit, without those made by installing."""
    return set(_git(repository, "ls-tree", "-r", "-z", "--name-only", commit).split("\0"))


def whole_change(repository: Path, old: str, new: str) -> Change:
    """The whole difference, for when it is not known which functions the jobs execute."""
    text = _git(repository, "diff", "--no-color", "--no-ext-diff", "-M", old, new)
    return Change(
        text=text[:MAX_CHARACTERS],
        functions=frozenset(),
        module_files=frozenset(),
        readers=frozenset(),
        unclear=True,  # So that every job counts as reached.
        empty=not text,
        cut=len(text) > MAX_CHARACTERS,
        all_lines=0,
        kept_lines=text[:MAX_CHARACTERS].count("\n") + 1,
    )


def ignored_changes(repository: Path, old: str, new: str) -> tuple[list[str], str]:
    """Return the changed files that changed_code() leaves out, but that may matter.

    Some applications read prompts from such files. Also returns their difference.
    """
    listed = _git(repository, "diff", "--numstat", "--no-renames", "-z", old, new)
    files = []
    for entry in filter(None, listed.split("\0")):
        added, _, name = entry.split("\t", 2)  # Git counts no lines in a binary file.
        path = PurePosixPath(name)
        if _TEST_AND_DOC_FOLDERS & set(path.parts[:-1]):
            continue
        suffix = path.suffix.lower()
        example = (
            "examples" in path.parts[:-1]
            and added != "-"
            and suffix not in _IGNORED_SUFFIXES
            and path.name not in _DEPENDENCIES
        )
        document = len(path.parts) == 1 and _DOCUMENTS.fullmatch(path.stem)
        if example or (suffix in _MAY_HOLD_PROMPTS and not document):
            files.append(name)
    if not files:
        return [], ""
    diff = _git(repository, "--literal-pathspecs", "diff", "--no-color", "--no-ext-diff",
                "--no-renames", old, new, "--", *files)  # fmt: skip
    return files, diff


def statically_affected(change: Change, paths: Mapping[str, Set[Function]]) -> set[str]:
    """Return the jobs that execute changed code or read a changed setting. No AI is asked."""
    if change.unclear or change.cut:
        return set(paths)
    return {
        job
        for job, path in paths.items()
        if path & change.functions
        or path & change.readers
        or any(file in change.module_files for file, _ in path)
    }


def _files(repository: Path, old: str, new: str) -> tuple[list[_File], list[str]]:
    listed = _git(repository, "diff", "--name-status", "-M", "-z", old, new).split("\0")
    files, dependencies = [], []
    entries = iter(listed)
    for status in entries:
        if not status:
            continue
        first = next(entries)
        second = next(entries) if status[0] in "RC" else first
        before = None if status[0] == "A" else first
        after = None if status[0] == "D" else second
        path = PurePosixPath(second)
        if path.name in _DEPENDENCIES:
            dependencies.append(second)
            continue
        if (
            _IGNORED_FOLDERS & set(path.parts[:-1])
            or path.suffix.lower() in _IGNORED_SUFFIXES
            or path.name.startswith("test_")
            or status[:4] == "R100"
        ):
            continue
        paths = [p for p in dict.fromkeys((first, second))]
        diff = _git(repository, "diff", "--no-color", "--no-ext-diff", "-M", old, new, "--", *paths)
        if "\n@@ " not in diff:  # Binary, or only its permissions changed.
            continue
        changed = _hunks(diff.rstrip("\n"))
        removed = frozenset(line for _, lines, _ in changed for line in lines)
        added = frozenset(line for _, _, lines in changed for line in lines)
        files.append(_File(before, after, diff.rstrip("\n"), removed, added))
    return files, dependencies


def _hunks(diff: str) -> list[tuple[str, frozenset[int], frozenset[int]]]:
    """Return the text of each hunk, and its changed lines in the old and the new file."""
    found, text = [], None
    for line in diff.split("\n"):
        start = _HUNK.match(line)
        if start:
            text, removed, added = [line], set(), set()
            before, after = int(start[1]), int(start[2])
            found.append((text, removed, added))
        elif text is not None:
            text.append(line)
            if line[:1] == "-":
                removed.add(before)
            if line[:1] == "+":
                added.add(after)
            before += line[:1] in ("-", " ")
            after += line[:1] in ("+", " ")
    return [("\n".join(text), frozenset(old), frozenset(new)) for text, old, new in found]


def _added(text: str) -> str:
    return "\n".join(line[1:] for line in text.split("\n") if line[:1] == "+")


def _named(hunk: _Hunk, text: str) -> bool:
    """Say whether a text names what a hunk changes. Names that say too little count as named."""
    if not hunk.functions:
        return _mentions(PurePosixPath(hunk.file.new or hunk.file.old).stem, text)
    return any(len(end) < MIN_NAME or _mentions(end, text) for end in _ends(hunk))


def _ends(hunk: _Hunk) -> set[str]:
    """Return the names by which other code can call what a hunk changes."""
    ends = set()
    for name in hunk.functions:
        *outer, end = name.split(".")
        # Python calls __init__ and the like through the class. Short names say too little.
        special = end[:2] == "__" or len(end) < MIN_NAME
        ends.add(outer[-1] if special and outer and outer[-1] != "<locals>" else end)
    return ends


def _is_python(file: _File) -> bool:
    return (file.new or file.old).endswith(".py")


def _show(repository: Path, commit: str, path: str) -> str:
    return _git(repository, "show", f"{commit}:{path}")


def _functions(source: str) -> list[tuple[str, int, int]]:
    """Return the name, first and last line of each function, outer ones first."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    found = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
                found.append((prefix + child.name, first, child.end_lineno))
                visit(child, f"{prefix}{child.name}.<locals>.")
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    return found


def _touched(source: str, lines: Iterable[int]) -> tuple[set[str], bool]:
    """Return the innermost functions of the lines, and whether a line is outside all of them.

    Empty lines and comments change nothing.
    """
    functions, text, comments = _functions(source), source.splitlines(), _comments(source)
    touched, outside = set(), False
    for number in lines:
        content = text[number - 1].strip() if number <= len(text) else ""
        if not content or number in comments:
            continue
        inside = [(last - first, name) for name, first, last in functions if first <= number <= last]
        if inside:
            touched.add(min(inside)[1])
        else:
            outside = True
    return touched, outside


def _comments(source: str) -> set[int]:
    """Return the lines that hold only a comment. A # inside a text is not one."""
    found, text = set(), source.splitlines()
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            number = token.start[0]
            if token.type == tokenize.COMMENT and text[number - 1].strip().startswith("#"):
                found.add(number)
    except (tokenize.TokenError, SyntaxError):
        pass  # The lines after the error count as code.
    return found


def _keys(source: str, lines: Iterable[int]) -> dict[str, None]:
    """Return the sections and keys of a settings or prompt file that hold the lines."""
    places, section, key, inside = [], None, None, None
    for line in source.splitlines():
        if inside is None:
            if header := _SECTION.match(line):
                section, key = header[1], None
            elif match := _KEY.match(line):
                key = match[1]
                for mark in ('"""', "'''"):  # A text of several lines starts here.
                    inside = mark if line.count(mark) % 2 else inside
        elif inside in line:
            inside = None
        places.append((section, key))
    found = {}
    for number in sorted(lines):
        if number <= len(places) and source.splitlines()[number - 1].strip():
            found |= {part.split(".")[-1]: None for part in places[number - 1] if part}
    return found


def _mentions(name: str, text: str, *, setting: bool = False) -> bool:
    """Say whether a text contains a name. A setting is read as .name, "name" or [name."""
    if len(name) < MIN_NAME:
        return False
    before = r"(?<=[.\"'\[/])" if setting else r"\b"
    return bool(re.search(before + re.escape(name) + r"\b", text, re.IGNORECASE))


def _mentioning(name: str, bodies: dict, *, setting: bool = False) -> list[Function] | None:
    """Return the executed functions that mention a name, or None if the name says too little."""
    if len(name) < MIN_NAME:
        return None
    found = [
        f for f, (_, lines) in bodies.items() if _mentions(name, "\n".join(lines), setting=setting)
    ]
    return found if len(found) <= MAX_MENTIONS else None


def _references(names: Mapping[str, bool], bodies: dict) -> list[str]:
    """Show where executed functions mention the names, given with whether each is a setting."""
    parts, shown, size = [], set(), 0
    for name, setting in names.items():
        found = [
            f for f in _mentioning(name, bodies, setting=setting) or []
            if f[1].split(".")[-1] != name and f not in shown
        ]  # fmt: skip
        for function in found[:SHOWN_MENTIONS]:
            shown.add(function)
            first, lines = bodies[function]
            start = len(parts)
            keep = {
                near
                for number, line in enumerate(lines)
                if _mentions(name, line, setting=setting)
                for near in range(number - AROUND, number + AROUND + 1)
                if 0 <= near < len(lines)
            }
            parts.append(f"# {function[0]}, line {first}: {function[1]} mentions {name}")
            previous = None
            for number in sorted(keep):
                if previous is not None and number != previous + 1:
                    parts.append("    ...")
                parts.append(lines[number])
                previous = number
            size += sum(len(part) + 1 for part in parts[start:])
            if size > MAX_REFERENCES:
                return [*parts[:start], "# Further places are left out."]
        if found[SHOWN_MENTIONS:]:
            parts.append(f"# {name} is also mentioned by: "
                         + ", ".join(f[1] for f in found[SHOWN_MENTIONS:]))  # fmt: skip
    return parts


def _code_lines(repository: Path, commit: str) -> int:
    """Count the lines of the application's text files, without the ignored ones."""
    listed = _git(repository, "grep", "-I", "-c", "", commit, "--", ".")
    total = 0
    for line in listed.splitlines():
        path, _, count = line.removeprefix(f"{commit}:").rpartition(":")
        path = PurePosixPath(path)
        if (
            not _IGNORED_FOLDERS & set(path.parts[:-1])
            and path.suffix.lower() not in _IGNORED_SUFFIXES
        ):
            total += int(count)
    return total


# --- Step 2: execution paths ---


def read_path(result: str | None) -> frozenset[Function]:
    """Read the functions that the recorder saved for a job."""
    if not result:
        raise ValueError("No execution path was recorded for a job.")
    return frozenset((file, name) for file, name in json.loads(result))


def group_jobs(paths: Mapping[str, Set[Function]]) -> list[list[str]]:
    """Put jobs with similar execution paths together. The order of the jobs does not matter."""
    if not paths:
        return []
    shared = frozenset.intersection(*map(frozenset, paths.values()))
    same: dict[frozenset, list[str]] = {}
    for job in sorted(paths):
        same.setdefault(frozenset(paths[job] - shared), []).append(job)
    groups = sorted(((own, jobs) for own, jobs in same.items()), key=lambda group: group[1])
    while len(groups) > 1:
        best, first, second = max(
            (_similarity(a[0], b[0]), -i, -j)
            for i, a in enumerate(groups)
            for j, b in enumerate(groups[i + 1 :], i + 1)
        )
        if best < SAME_PATH and len(groups) <= MAX_GROUPS:
            break
        b, a = groups.pop(-second), groups.pop(-first)
        groups.append((a[0] | b[0], sorted(a[1] + b[1])))
        groups.sort(key=lambda group: group[1])
    return [jobs for _, jobs in groups]


def _similarity(a: Set, b: Set) -> float:
    return len(a & b) / len(a | b) if a | b else 1.0


def distinctive(
    groups: list[list[str]], paths: Mapping[str, Set[Function]], limit: int = 25
) -> list[list[Function]]:
    """For each group, return the functions that the fewest other groups execute."""
    unions = [frozenset().union(*(paths[job] for job in group)) for group in groups]
    counts = Counter(function for union in unions for function in union)
    return [
        sorted((f for f in union if counts[f] < len(groups) and f[1] != "<module>"),
               key=lambda f: (counts[f], f))[:limit]
        for union in unions
    ]  # fmt: skip
