"""Writes the free check and the cost prediction as one comment on a pull request.

The reader is a developer without statistics. The sentences follow
docs/predictor/v2/quick-mode.md. Money is that of one run of the job list, never
of a month. Untrusted text appears only as code (check_report.quoted).
"""

import re

from foresight import check, check_report, verdict
from foresight.check_report import SHOWN_JOBS, quoted
from foresight.prices import format_dollars
from foresight.redact import without_secrets

QUICK, PRECISE = "quick", "precise"
QUICK_JOBS = 30
# The precise mode adds little to a shorter list.
PRECISE_WORTH_IT = 60


def judged(report: dict) -> verdict.Verdict:
    found = verdict.judge(
        report["original_total"], report["predicted_total"], report["low"], report["high"],
        report["pairs"],
    )  # fmt: skip
    increase = found.result in (verdict.CLEAR_INCREASE, verdict.POSSIBLE_INCREASE)
    # An application that stops early looks cheap, and could hide a large increase.
    if crashed(report) and not increase:
        return verdict.Verdict(verdict.NO_RESULT)
    return found


def crashed(report: dict) -> list[str]:
    """Return the measured jobs that had a problem on the changed version only."""
    before, after = (_problems(report, side) for side in ("original", "changed"))
    return [job for job in report["jobs_measured"]
            if job in after and before.get(job) != after[job]]  # fmt: skip


def _problems(report: dict, side: str) -> dict[str, str]:
    """Return the kind of problem of each job of one version that had one."""
    # Without figures, so that another exit code or limit is the same kind of problem.
    return {p["job"]: re.sub(r"\d+", "", p["problem"])
            for p in report["application_problems"] if p["version"] == report[side]}  # fmt: skip


def changed_always_fails(checked: dict) -> bool:
    """Say whether the changed version failed in every tested job, whatever it was answered.

    A changed version may fail only because it cannot read the answer that the check
    gave it. That is ruled out if it sent no request at all, or if answers recorded
    from the real model were replayed and it sent nothing that the original had not
    sent too. A simulated answer can be unsuitable even for the same request. A job
    whose replay ran out of recorded answers does not count either.
    """
    jobs = checked["jobs"].values()
    unanswered = not checked["sent_any"]
    real_answers = checked["method"] == check.REPLAY and not checked["sent_new"]
    return bool(jobs) and (unanswered or real_answers) and all(
        job["verdict"] == check.FAILED
        and not job["unrecorded"]
        and job["errors"]
        and all(error.startswith("changed: ") for error in job["errors"])
        for job in jobs
    )


def markdown(
    checked: dict,
    report: dict | None,
    problem: str | None,
    mode: str,
    *,
    spent: int,
    seed: int | None = None,
    seed_by_hand: bool = False,
) -> str:
    """Write the comment. report is None if no sample ran, problem says why if it should have.

    spent is what this command newly paid, in nanodollars.
    """
    checked, report, problem = cleaned(checked), cleaned(report), cleaned(problem)
    lines = [_headline(checked, report, problem, mode, spent), ""]
    if report:
        lines += _stopped_early(report)
    lines += [
        f"{quoted(checked['app'])}: {quoted(checked['original']['name'])} -> "
        f"{quoted(checked['changed']['name'])}",
        "",
    ]
    if report and report["predicted_total"] is not None:
        lines += _table(report) + [""]
        if report["low"] is not None:
            caveats = _caveats(report)
            estimated = not _complete(report)
            if estimated and crashed(report) and judged(report).result == verdict.NO_RESULT:
                caveats = caveats[:-1]  # No figure here to trust as far as in the tests.
            lines += [" ".join(caveats), ""]

    lines += [f"**What is sent to the model:** {_sent(checked)}", ""]
    if checked["counts"][check.CHANGED]:
        lines += [f"Input of the changed jobs: {check_report.size_text(checked)}", ""]
    lines += _findings(checked)

    lines += [f"> **Warning:** {text}\n" for text in _warnings(checked, report)]
    lines += [f"Newly spent by this command: {_money(spent)}", ""]
    lines += _details(checked, report, mode, seed, seed_by_hand)
    return "\n".join(lines) + "\n"


def unfinished(config_name: str, original: str, changed: str, problem: str, spent: int) -> str:
    """The comment of a command that ended before the check had a result."""
    return cleaned(
        f"**No result: the command did not finish.** {quoted(cleaned(problem))} "
        f"This command newly spent {_money(spent)}.\n\n"
        f"{quoted(config_name)}: {quoted(original)} -> {quoted(changed)}\n"
    )


def cleaned(value):
    """Remove names and passwords from addresses, and the home folder from paths."""
    if isinstance(value, str):
        return without_secrets(value)
    if isinstance(value, dict):
        return {key: cleaned(one) for key, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [cleaned(one) for one in value]
    return value


def _sent(checked: dict) -> str:
    """Say what the check found. It is about the requests only, never about the cost."""
    if checked["verdict"] == check.NOT_CHECKED:
        return ("no job could be compared, so it is not known how the change affects what is "
                "sent to the model.")  # fmt: skip
    return f"{check_report.headline(checked)}. {check_report.limits(checked)}"


def _findings(checked: dict) -> list[str]:
    """The check's findings, with no more of the AI's groups than of anything else."""
    ai = checked.get("ai")
    if not ai or len(ai.get("groups", ())) <= SHOWN_JOBS:
        return check_report.findings(checked)
    shorter = checked | {"ai": ai | {"groups": ai["groups"][:SHOWN_JOBS]}}
    more = len(ai["groups"]) - SHOWN_JOBS
    return check_report.findings(shorter) + [f"The AI gave {more} more groups of jobs.", ""]


def _headline(
    checked: dict, report: dict | None, problem: str | None, mode: str, spent: int
) -> str:
    paid = f"This command newly spent {_money(spent)}."
    if report is None:
        if problem:
            return (f"**No result: the cost could not be predicted.** {quoted(problem)} "
                    f"The check found: {check_report.headline(checked)}. {paid}")  # fmt: skip
        if changed_always_fails(checked):
            return (f"**No result: the changed version failed in all {len(checked['jobs'])} "
                    f"tested jobs.** No sample was run. {paid}")  # fmt: skip
        return (f"**{_capital(check_report.headline(checked))}.** "
                "No jobs were run to measure the cost.")  # fmt: skip
    errors = ""
    if failed := len(crashed(report)):
        errors = (f"{failed} of {len(report['jobs_measured'])} measured jobs ended with an error "
                  "on the changed version, so the cost may be wrong. An application that stops "
                  "early looks cheap.")  # fmt: skip
    found = judged(report)
    if found.result == verdict.NO_RESULT:
        if errors and report["predicted_total"] is not None and report["low"] is not None:
            return ("**No result: the cost cannot be judged, because the changed version ended "
                    f"with errors.** {errors} {paid}")  # fmt: skip
        return f"**No result: {_reason(report)}.** {errors + ' ' if errors else ''}{paid}"
    text = _result(report, found, mode)
    return f"{text} {errors}" if errors else text


def _result(report: dict, found: verdict.Verdict, mode: str) -> str:
    original = report["original_total"]
    percent = _percent(report["change_percent"])
    low, high = (100 * (report[end] / original - 1) for end in ("low", "high"))
    complete = _complete(report)
    span = "" if complete else f"likely range {_percent(low)} to {_percent(high)}"
    start = f"**{_capital(found.result)}: about {percent}"
    shown = f" ({span})" if span else ""

    if found.result in (verdict.CLEAR_INCREASE, verdict.CLEAR_DECREASE):
        more = "higher" if found.result == verdict.CLEAR_INCREASE else "lower"
        if found.result == verdict.CLEAR_DECREASE and not complete:
            return f"{start}{shown}.** A few expensive jobs that were not run could cancel this saving."
        return (f"{start}{shown}.** The measured jobs clearly point to a {more} cost. "
                f"How much {more} is uncertain.")  # fmt: skip

    if found.result == verdict.NO_CLEAR_CHANGE:
        text = f"{start}{shown}.** This does not mean that the cost stays the same."
        reached = [
            f"{'an increase' if end > original else 'a decrease'} of "
            f"{_percent(100 * (end / original - 1)).lstrip('+-')}"
            for end in (report["low"], report["high"])
            if verdict.is_large(end - original, original)
        ]
        if reached:
            return f"{text} The likely range still includes {' and '.join(reached)}."
        if complete:
            return text
        return f"{text} The likely range stays below 10% in both directions."

    if found.failed == verdict.RANGE:
        text = (f"{start}**, but the likely range ({_percent(low)} to {_percent(high)}) "
                "includes no change. This may be chance.")  # fmt: skip
    else:
        text = f"{start}**{shown}, but the measured jobs alone do not show this clearly enough."
    if mode == QUICK and report["jobs_in_list"] > PRECISE_WORTH_IT:
        text += " The precise mode can tell more."
    return text


def _reason(report: dict) -> str:
    """Say why a sample gave no result."""
    unfinished = len(report["failures"]) + len(report["not_started"])
    if unfinished:
        asked = len(set(report["jobs_run"]) | set(report["not_started"]))
        why = f" ({quoted(report['stopped'], 200)})" if report["stopped"] else ""
        return f"{unfinished} of {asked} jobs did not finish{why}"
    return "the likely range cannot be calculated"  # Every job asked for finished.


def _stopped_early(report: dict) -> list[str]:
    """Warn that a run did not go as planned, and name the failed jobs."""
    failures, waiting = report["failures"], report["not_started"]
    lines = []
    if report["predicted_total"] is not None and (failures or waiting or report["stopped"]):
        why = quoted(report["stopped"] or report["stop_reason"], 200)
        lines += [
            f"> **Warning:** The run stopped early: {why}. The result uses only the first "
            f"{report['jobs_used']} jobs. {len(failures)} jobs failed and {len(waiting)} were "
            "not started.",
            "",
        ]
    if failures:
        lines.append("Failed jobs on the changed version:")
        lines += [
            f"- {quoted(f['job'], 100)}: {quoted(f['problem'], 200)}" for f in failures[:SHOWN_JOBS]
        ]
        if len(failures) > SHOWN_JOBS:
            lines.append(f"- and {len(failures) - SHOWN_JOBS} more")
        lines.append("")
    return lines


def _table(report: dict) -> list[str]:
    original, new = report["original_total"], report["predicted_total"]
    if _complete(report):
        heading, span = "New cost", "none, all jobs were run"
    else:
        heading = "Predicted cost"
        span = "not known"
        if report["low"] is not None:
            span = f"{_money(report['low'])} to {_money(report['high'])}"
    sign = "-" if new < original else "+"
    listed = "the whole job list"
    if report["not_covered"]:
        listed = (f"the {report['jobs_in_list']} jobs with a recorded original run "
                  f"(of {_all_jobs(report)} in the list)")  # fmt: skip
    return [
        f"One run of {listed}:",
        "",
        f"| Current cost | {heading} | Change | Likely range |",
        "|---|---|---|---|",
        f"| {_money(original)} | {_money(new)} "
        f"| {sign}{_money(abs(new - original))} ({_percent(report['change_percent'])}) | {span} |",
    ]


def _caveats(report: dict) -> list[str]:
    """What a reader must know about any result of a sample."""
    used, size = report["jobs_used"], report["jobs_in_list"]
    recorded = " with a recorded original run" if report["not_covered"] else ""
    if _complete(report):
        return [f"All {size} jobs{recorded} were run, so nothing was estimated. "
                "The difference can still be partly chance."]  # fmt: skip
    jobs = f"the {size} jobs{recorded}" if recorded else f"{size} jobs"
    return [
        f"We ran {used} of {jobs} once and compared them with one earlier run of each job. "
        "The same job can cost more or less each time, so part of the difference may be chance "
        "and not this pull request.",
        f"If only a few of the {size - used} other jobs become much more expensive, this check "
        "can miss it.",
        "In our tests, the actual cost was inside the likely range in about 8 to 9 of 10 cases.",
    ]


def _warnings(checked: dict, report: dict | None) -> list[str]:
    found = list(checked["warnings"])
    if report is None:
        return found
    if missing := len(report["not_covered"]):
        found.append(
            f"{missing} of {_all_jobs(report)} jobs in the list have no recorded original run "
            "that counts. They are not in the figures."
        )
    if problems := report["application_problems"]:
        listed = "; ".join(
            f"{quoted(p['job'], 100)} ({quoted(p['version'])}): {quoted(p['problem'], 200)}"
            for p in problems[:SHOWN_JOBS]
        )
        more = f"; and {len(problems) - SHOWN_JOBS} more" if len(problems) > SHOWN_JOBS else ""
        found.append(f"Counted although the application had a problem: {listed}{more}")
    original_only = _problems(report, "original").keys() - _problems(report, "changed").keys()
    if early := len(original_only & set(report["jobs_measured"])):
        found.append(
            f"The original ended early in {early} of these jobs, so its recorded cost may be "
            "too low."
        )
    if report["uncertain_requests"]:
        found.append(
            f"{report['uncertain_requests']} requests have an uncertain cost. They are counted "
            "at their highest possible cost."
        )
    return found


def _details(
    checked: dict, report: dict | None, mode: str, seed: int | None, seed_by_hand: bool
) -> list[str]:
    method = checked
    if checked.get("recorded_version"):
        method = checked | {"recorded_version": quoted(checked["recorded_version"])}
    lines = [
        "<details><summary>Jobs, method and cost of this analysis</summary>",
        "",
        f"- Check: {len(checked['jobs_tested'])} of {checked['jobs_in_list']} jobs in the list, "
        f"{check_report.method_text(method)}",
    ]
    if ai := checked.get("ai"):
        lines.append(f"- Newly spent on the AI step: {_money(ai['cost'])}")
    if report is None:
        return lines + ["", "</details>"]

    out_of = f"{report['jobs_in_list']}"
    if report["not_covered"]:
        out_of += f" jobs with a recorded original run (of {_all_jobs(report)} in the list)"
    lines.append(
        f"- Prediction: {mode} mode, {len(report['jobs_run'])} jobs run on the changed version, "
        f"{report['jobs_used']} used, out of {out_of}"
    )
    if seed is not None:
        how = "set by hand" if seed_by_hand else "derived from the changed version"
        lines.append(f"- Seed of the sample: {seed}, {how}")
    if mode == PRECISE and report["predicted_total"] is not None and not _complete(report):
        outcome = "was reached" if report["target_reached"] else (
            f"was not reached ({report['stop_reason']})")  # fmt: skip
        lines.append(f"- The target of 10% precision {outcome}.")
    if report["model_changes"]:
        changes = ", ".join(f"{a} -> {b}" for a, b in report["model_changes"].items())
        lines.append(f"- Model change: {changes}")
    if report["jobs_run"]:
        lines.append(f"- Jobs run: {_names(report['jobs_run'])}")
    if failures := report["failures"]:
        cost = sum(f["cost"] for f in failures)
        lines.append(f"- Failed jobs on the changed version: {len(failures)} (cost {_money(cost)})")
    if report["not_started"]:
        lines.append(f"- Jobs not started: {_names(report['not_started'])}")
    if report["not_covered"]:
        reasons: dict[str, list[str]] = {}
        for entry in report["not_covered"]:  # A long list of jobs often shares one reason.
            reasons.setdefault(entry["reason"], []).append(entry["job"])
        lines.append("- Jobs without a recorded original run:")
        lines += [
            f"  - {quoted(reason, 200)}: {_names(jobs)}"
            for reason, jobs in list(reasons.items())[:SHOWN_JOBS]
        ]
        if len(reasons) > SHOWN_JOBS:
            lines.append(f"  - and {len(reasons) - SHOWN_JOBS} more reasons")
    if report["repeated"]:
        lines.append(f"- Jobs repeated after a temporary failure: {len(report['repeated'])}")
    lines.append(
        "- Cost of these runs, including answers paid for earlier: "
        f"{_money(report['analysis_cost'])}"
    )
    recorded = _money(report["original_runs_cost"])
    lines.append(f"- Cost of the recorded original runs: {recorded}")
    if recorded != _money(report["original_total"]):
        lines.append(
            "- The table prices each job as if it ran alone, without a cache shared with other "
            "jobs, so it can differ from the cost of the recorded runs."
        )
    return lines + ["", "</details>"]


def _names(jobs: list[str]) -> str:
    listed = ", ".join(quoted(job, 100) for job in jobs[:SHOWN_JOBS])
    return listed + (f" and {len(jobs) - SHOWN_JOBS} more" if len(jobs) > SHOWN_JOBS else "")


def _all_jobs(report: dict) -> int:
    return report["jobs_in_list"] + len(report["not_covered"])


def _complete(report: dict) -> bool:
    return report["jobs_used"] == report["jobs_in_list"]


def _money(nanodollars: float) -> str:
    return format_dollars(round(nanodollars))


def _percent(percent: float) -> str:
    """A whole number, unless that would hide how small or how close to 10% a change is."""
    percent = round(percent, 6)  # So that -9.999999999 is the -10 that it stands for.
    if abs(percent) < 1:
        return f"{percent:+.1f}%" if round(percent, 1) else "0.0%"
    if abs(percent) < 10 <= round(abs(percent)):
        return f"{int(percent * 10) / 10:+.1f}%"
    return f"{percent:+.0f}%"


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]
