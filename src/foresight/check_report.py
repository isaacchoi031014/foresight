"""Writes the result of the check as warnings, plain text and Markdown.

The Markdown is meant as a comment on a pull request. Job names, errors and the
AI's text are untrusted. They appear only as code, where Markdown makes no links,
mentions, images or HTML.
"""

import re

from foresight import check, check_explain
from foresight.prices import format_dollars

_HEADLINES = {
    check.CHANGED: "the change alters what is sent to the model",
    check.NO_CHANGE: "no change found in what is sent to the model",
    check.PARTLY: "no change found in {same} of {tested} jobs; the others could not be compared",
    check.NOT_CHECKED: "the change could not be checked",
}
SHOWN_JOBS = 12


def warnings(result: dict) -> list[str]:
    """Return what a reader must know before trusting the verdict. No untrusted text."""
    found = []
    counts, tested = result["counts"], len(result["jobs_tested"])
    kind = "replay" if result["method"] == check.REPLAY else "rehearsal"
    if result["jobs_with_errors"]:
        found.append(
            f"The {kind} ended with an error in {result['jobs_with_errors']} of {tested} jobs. "
            "A run that stops early can look like no change."
        )
    not_compared = counts[check.UNDECIDABLE] + counts[check.FAILED]
    if not_compared:
        found.append(f"{not_compared} of {tested} jobs could not be compared.")
    silent = sum(bool(job.get("one_side_silent")) for job in result["jobs"].values())
    if silent:
        found.append(
            f"In {silent} of {tested} jobs one version sent no request at all, while the other "
            "did. This can be a real change."
        )
    short = sum(job["verdict"] == check.CHANGED and job.get("unrecorded", False)
                for job in result["jobs"].values())  # fmt: skip
    if short:
        found.append(
            f"In {short} changed jobs the recorded answers end before the application does. "
            "Later steps were not checked."
        )
    if result.get("capped_output"):
        found.append(
            "Some requests ask for at least the configured limit of output tokens. A change "
            "of that setting above the limit is not seen."
        )
    if result["method"] == check.REHEARSAL and result.get("offers_tools"):
        found.append(
            "The application offers tools, which this rehearsal never calls. "
            "Later steps were not checked."
        )
    ai = result.get("ai")
    if ai is None:
        return found
    if ai["status"] == check_explain.FAILED:
        found.append("The AI step failed. The result comes from the free check alone.")
        return found
    if not ai["paths_recorded"]:
        found.append(
            "The executed functions could not be recorded, so the whole change was treated "
            "as reachable."
        )
    if ai["cut"]:
        found.append("The changed code was too long, so the AI saw only part of it.")
    if ai["expects_change"] and result["verdict"] != check.CHANGED:
        where = " in the jobs that it could compare" if result["verdict"] == check.PARTLY else ""
        found.append(f"The AI expects a change that the free check did not show{where}.")
    if ai["expects_change"] is False and result["verdict"] == check.CHANGED:
        if ai["status"] == check_explain.NOT_NEEDED:
            found.append(
                "The free check showed a change, although the change reaches no code "
                "that was seen to run."
            )
        else:
            found.append("The free check showed a change that the AI did not expect.")
    return found


def headline(result: dict) -> str:
    return _HEADLINES[result["verdict"]].format(
        same=result["counts"][check.SAME], tested=len(result["jobs_tested"])
    )


def limits(result: dict) -> str:
    same, tested = result["counts"][check.SAME], len(result["jobs_tested"])
    if result["verdict"] == check.NO_CHANGE:
        return (f"No change was found in the {same} tested jobs, with simulated or recorded "
                "answers. Other inputs could behave differently.")  # fmt: skip
    if result["verdict"] == check.PARTLY:
        return (f"No change was found in {same} of {tested} tested jobs, with simulated or "
                "recorded answers. Nothing is known about the others, or about other inputs.")  # fmt: skip
    if result["verdict"] == check.CHANGED:
        runs = min(job["runs"] for job in result["jobs"].values()
                   if job["verdict"] == check.CHANGED)  # fmt: skip
        return (f"{tested} of {result['jobs_in_list']} jobs were tested, with simulated or "
                f"recorded answers, and each changed job {runs} times on each version. "
                "Other inputs could behave differently.")  # fmt: skip
    return "No job could be compared, so nothing is known about this change."


def method_text(result: dict) -> str:
    if result["method"] == check.REPLAY:
        return f"replay of answers recorded from {result['recorded_version']}"
    if result["method"] == check.TOOLS:
        return f"rehearsal with tool calls, {check.TOOL_ORDERS} orders"
    return "rehearsal"


def size_text(result: dict) -> str:
    """Say how the requests of the changed jobs grew or shrank."""
    if not result["counts"][check.CHANGED]:
        return "-"
    size = result["changed_size"]
    before, after = size["characters_before"], size["characters_after"]
    percent = f" ({100 * (after / before - 1):+.1f}%)" if before else ""
    parts = result.get("differs_in")
    return (f"{before:,} -> {after:,} characters{percent}, "
            f"{size['requests_before']} -> {size['requests_after']} requests"
            + (f"; differs in {', '.join(map(_part, parts))}" if parts else ""))  # fmt: skip


def _part(name: str) -> str:
    """Name a part of a request. Its names are checked by the gateway."""
    return name.replace("_", " ")


def screen_text(result: dict) -> str:
    counts = result["counts"]
    lines = [
        f"Check of {result['app']}: {_side(result, 'original')} -> {_side(result, 'changed')}",
        f"Verdict: {result['verdict'].upper()}"
        + (f" ({headline(result)})" if result["verdict"] == check.PARTLY else ""),
        f"Method:  {method_text(result)}",
        f"Jobs:    {len(result['jobs_tested'])} of {result['jobs_in_list']} tested: "
        f"{counts['changed']} changed, {counts['same']} same, "
        f"{counts['undecidable']} undecidable, {counts['failed']} failed",
    ]
    if counts["changed"]:
        lines.append(f"Input of the changed jobs: {size_text(result)}")
    if result["problem"]:
        lines.append(f"Problem: {_plain(result['problem'])}")
    for name, job in result["jobs"].items():
        if job["verdict"] in (check.FAILED, check.UNDECIDABLE):
            why = "; ".join([job["reason"], *job["errors"]])
            lines.append(f"  {_plain(name)}: {job['verdict']} ({_plain(why)})")
    ai = result.get("ai")
    if ai:
        if ai["status"] == check_explain.ANSWERED:
            lines.append(f"Reason (written by AI): {_plain(ai['summary'])}")
            lines += [f"  {len(g['jobs'])} job(s), effect {g['effect']}: {_plain(g['reason'])}"
                      for g in ai["groups"]]  # fmt: skip
        elif ai["status"] == check_explain.NOT_NEEDED:
            lines.append("AI: not asked, because no executed code is reachable by the change.")
        else:
            lines.append(f"AI step failed: {_plain(ai['problem'])}")
        if ai.get("other_files"):
            lines.append(f"Changed files that are not code: {_plain(', '.join(ai['other_files']))}")
        lines.append(f"Cost of the AI step: {format_dollars(ai['cost'])}")
    lines += [f"Warning: {text}" for text in result["warnings"]]
    lines.append(limits(result))
    return "\n".join(lines)


def markdown(result: dict) -> str:
    counts = result["counts"]
    sides = " -> ".join(
        f"{result[side]['name']} `{result[side]['commit'][:8]}`" for side in ("original", "changed")
    )
    lines = [
        f"**Foresight: {headline(result)}**",
        "",
        "| What was checked | Method | Changed | Same | Undecidable | Failed "
        "| Input of changed jobs |",
        "|---|---|---|---|---|---|---|",
        f"| {result['app']}: {sides}, {len(result['jobs_tested'])} of {result['jobs_in_list']} "
        f"jobs | {method_text(result)} | {counts['changed']} | {counts['same']} "
        f"| {counts['undecidable']} | {counts['failed']} | {size_text(result)} |",
        "",
    ]
    lines += findings(result)
    if result["warnings"]:
        lines += [f"> **Warning:** {text}\n" for text in result["warnings"]]
    lines.append(f"*{limits(result)}*")
    return "\n".join(lines) + "\n"


def findings(result: dict) -> list[str]:
    """Return the lines on problems, the jobs that differ and the AI's reason."""
    lines = []
    if result["problem"]:
        lines += [f"Problem: {quoted(result['problem'])}", ""]
    listing = []
    for verdict in (check.CHANGED, check.UNDECIDABLE, check.FAILED):
        names = [name for name, job in result["jobs"].items() if job["verdict"] == verdict]
        if names:
            more = f" and {len(names) - SHOWN_JOBS} more" if len(names) > SHOWN_JOBS else ""
            listed = ", ".join(quoted(name, 100) for name in names[:SHOWN_JOBS])
            listing.append(f"- {verdict.capitalize()} jobs: {listed}{more}")
    errors = list(dict.fromkeys(e for job in result["jobs"].values() for e in job["errors"]))
    if errors:
        listing.append(f"- Errors: {', '.join(quoted(e, 200) for e in errors[:3])}")
    if listing:
        lines += [*listing, ""]
    ai = result.get("ai")
    if ai and ai["status"] == check_explain.ANSWERED:
        lines.append(f"**Reason (written by AI):** {quoted(ai['summary'])}")
        lines += [""] + [
            f"- {len(g['jobs'])} job(s), effect {g['effect']}: {quoted(g['reason'])}"
            for g in ai["groups"]
        ] + [""]  # fmt: skip
    elif ai and ai["status"] == check_explain.NOT_NEEDED:
        lines += ["The AI was not asked, because no executed code is reachable by the change.", ""]
    elif ai:
        lines += [f"Problem of the AI step: {quoted(ai['problem'])}", ""]
    if ai and ai.get("other_files"):
        listed = ", ".join(quoted(name, 100) for name in ai["other_files"][:SHOWN_JOBS])
        lines += [f"Changed files that are not code: {listed}", ""]
    return lines


def quoted(text: object, limit: int = 600) -> str:
    """Show untrusted text as code on one line, which Markdown does not interpret."""
    text = _plain(text)
    if len(text) > limit:
        text = text[:limit] + "..."
    # The fence is longer than any run of backticks inside, so the text cannot end it.
    fence = "`" * (1 + max((len(run) for run in re.findall("`+", text)), default=0))
    pad = " " if not text or text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _plain(text: object) -> str:
    """Put text on one line, without control or invisible characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())


def _side(result: dict, side: str) -> str:
    return f"{result[side]['name']} ({result[side]['commit'][:8]})"
