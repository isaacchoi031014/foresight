"""Compares what two versions of an application sent to the model.

Two runs of the same version already differ a little: each has its own folders,
dates and ids. Those parts are replaced by placeholders first. A job can then be
compared only if two runs of each version agree with each other.
"""

import re
from dataclasses import dataclass, field

Rules = tuple[tuple[re.Pattern, str], ...]

# Foresight's own folders. A tool can show such a name cut short, as foresight-1a2b3c...
_OWN = ((r"foresight-[0-9a-f]{1,16}(?![0-9a-z_])", "foresight-<run>"),)
# Ids that are usually random. A prompt can also hold a fixed one (check.py).
_IDS = (
    (r"\btmp[a-z0-9_]{8}\b", "tmp<random>"),
    (r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<uuid>"),
)  # fmt: skip
# Values of the clock. A prompt can hold such a value too, so that a change of
# only these must not count as no change (check.py).
_CLOCK = (
    (r"\d{4}-\d\d-\d\d", "<date>"),
    # As ls -l writes times.
    (r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d (\d\d:\d\d| \d{4})",
     "<ls-time>"),
    (r"\b\d\d:\d\d:\d\d(\.\d+)?", "<time>"),
    (r"\b(in|took|after|elapsed:?) \d+(\.\d+)? ?(s|ms|seconds?)\b", r"\1 <duration>"),
)  # fmt: skip


def rules(apps_folder: str, *, clock: bool = True, ids: bool = True) -> Rules:
    """Return the rules. apps_folder holds the checkouts, as apps_folder/<app>/<commit>.

    Without clock, dates, times and durations are left as they are, and without ids,
    ids are.
    """
    # The folder of the version's own checkout, also if it is reached through a link.
    source = r"[^\s\"'`:=()]*" + re.escape(apps_folder) + r"/[\w.-]+/[0-9a-f]{40}"
    found = ((source, "<source>"), *_OWN, *(_IDS if ids else ()), *(_CLOCK if clock else ()))
    return tuple((re.compile(pattern), replacement) for pattern, replacement in found)


def take_values(value: object, found: list[str]) -> object:
    """Replace the ids and values of the clock in a request, and add each one to found."""
    if isinstance(value, str):
        for pattern, replacement in (*_IDS, *_CLOCK):
            def keep(match: re.Match, replacement: str = replacement) -> str:
                found.append(match[0])
                return match.expand(replacement)

            value = re.sub(pattern, keep, value)
        return value
    if isinstance(value, list):
        return [take_values(part, found) for part in value]
    if isinstance(value, dict):
        return {name: take_values(part, found) for name, part in value.items()}
    return value


def normalize_text(text: str, using: Rules) -> str:
    for pattern, replacement in using:
        text = pattern.sub(replacement, text)
    return text


def normalized(value: object, using: Rules) -> object:
    """Remove from every text of a request what differs between two equal runs."""
    if isinstance(value, str):
        return normalize_text(value, using)
    if isinstance(value, list):
        return [normalized(part, using) for part in value]
    if isinstance(value, dict):
        return {name: normalized(part, using) for name, part in value.items()}
    return value


@dataclass(frozen=True)
class Outcome:
    """What the jobs of one version sent in one run."""

    requests: dict[str, tuple[str, ...]]  # Job -> what it sent, normalized and sorted.
    results: dict[str, str | None]  # Job -> the saved execution path.
    broken: dict[str, str]  # Jobs with a request that was not answered -> why.
    problems: dict[str, str] = field(default_factory=dict)  # Every run that went wrong.
    # The rest is filled by check.py only.
    # Job -> for each request its text, and the ids and clock values taken out of it.
    clocks: dict[str, tuple] = field(default_factory=dict)
    silent: frozenset[str] = frozenset()  # Ended without an error and without a request.
    unrecorded: frozenset[str] = frozenset()  # Asked for more than a replay holds.


def unusable(one: Outcome | None, jobs: list[str]) -> str | None:
    """Say why a run of a version cannot be compared, or None if it can."""
    if one is None or set(jobs) - set(one.requests):
        return "missing"
    silent = [job for job in jobs if not one.requests[job]]
    if silent:
        why = one.problems.get(silent[0], "")[:150]
        return f"no request in {len(silent)} of {len(jobs)} jobs ({why})"
    if broken := [job for job in jobs if job in one.broken]:
        return f"a request was not answered: {one.broken[broken[0]][:150]}"
    return None


def differs(before: Outcome, after: Outcome, jobs: list[str]) -> list[str]:
    return [job for job in jobs if before.requests[job] != after.requests[job]]


def compare(before: list, after: list, jobs: list[str]) -> tuple[list[str], list[str]]:
    """Compare two runs of each version. Return the differing and the undecidable jobs.

    A job is undecidable if the two runs of one version differ in it.
    """
    unstable = sorted(set(differs(*before, jobs)) | set(differs(*after, jobs)))
    return [j for j in differs(before[0], after[0], jobs) if j not in unstable], unstable
