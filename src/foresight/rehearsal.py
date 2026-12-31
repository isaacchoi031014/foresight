"""Runs jobs against a simulated provider, to see what a version would send.

A rehearsal costs nothing. Two of them, of the original and of the changed
version, show how much longer or shorter each request has become, which gives
a better simple estimate than the original's tokens alone. It says nothing about
the length of real answers, so the simulated answers are never used.

Rehearsals are kept in their own database, never in the main one.
"""

from collections.abc import Mapping
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from foresight import ledger as ledger_module
from foresight import versions
from foresight.app_config import AppConfig
from foresight.baseline import job_estimates
from foresight.gateway import Gateway
from foresight.ledger import Ledger
from foresight.predictor import JobEstimate
from foresight.prices import NANODOLLARS_PER_DOLLAR, cached_input_cost, from_dollars
from foresight.recorded import RecordedClaude
from foresight.recorder import Recorder
from foresight.runner import (
    INTERRUPTED,
    MAX_WORKERS,
    Runner,
    SavedRun,
    database_lock,
    is_main_database,
    saved_run,
)
from foresight.simulated import SimulatedClaude
from foresight.trace import Call, Prices, all_input, price_of

REHEARSED = "rehearsal"  # The two rules for a job's simple estimate.
BASELINE = "original tokens"
# A rehearsal counts simulated dollars only, in its own database, so this is no
# spending limit. It is set so high that a long list of large jobs never reaches
# it. It never applies to paid requests.
SIMULATED_LIMIT = from_dollars(1_000_000)


def default_database() -> Path:
    return ledger_module.DEFAULT_PATH.parent / "rehearsal.db"


def rehearse(
    config: AppConfig,
    version_names: list[str],
    job_ids: list[str],
    *,
    database: Path | str | None = None,
    apps_root: Path | str = versions.DEFAULT_ROOT,
    workers: int = MAX_WORKERS,
    input_hashes: Mapping[str, str] | None = None,
    client: object | None = None,
    run_number: int = 1,
    trace: bool = False,
    env_defaults: Mapping[str, str] | None = None,
) -> dict[str, dict[str, SavedRun]]:
    """Run jobs on versions with a simulated provider. Finished rehearsals are reused.

    client answers instead of the simulated provider, for example RecordedClaude.
    It must cost nothing. run_number keeps runs with different clients apart in one
    database. With trace, each run's result holds the functions it executed.
    Returns, for each version, the saved rehearsal of each job.
    """
    # Only the two stand-ins are accepted, so that a rehearsal can never pay. With
    # SIMULATED_LIMIT, a real client would be all but unlimited.
    if client is not None and not isinstance(client, (SimulatedClaude, RecordedClaude)):
        raise ValueError("A rehearsal cannot use a real client: it would pay.")
    database = Path(database or default_database()).resolve()
    if is_main_database(database):
        raise ValueError("Rehearsals cannot use the main database.")
    ledger = Ledger(database, total_limit=SIMULATED_LIMIT)
    try:
        recorder = Recorder(
            ledger,
            experiment="rehearsal",
            allow_paid_calls=True,  # "Paid" to the simulated provider only.
            approved_dollars=SIMULATED_LIMIT / NANODOLLARS_PER_DOLLAR,
            client=client or SimulatedClaude(reply=config.simulated_reply),
        )
        found = {}
        with database_lock(database), Gateway(recorder) as gateway:
            runner = Runner(config, gateway, database, apps_root=apps_root,
                            trace=trace, env_defaults=env_defaults)
            for name in dict.fromkeys(version_names):
                batch = runner.run_jobs(
                    name, job_ids, run_number=run_number, workers=workers,
                    input_hashes=input_hashes,
                )
                if batch.stopped == INTERRUPTED:
                    raise KeyboardInterrupt
                if batch.not_started:
                    raise ValueError(
                        f"The rehearsal stopped: {batch.stopped}. The simulated costs in "
                        f"{database} count against the limit; move the file away to start afresh."
                    )
                found[name] = {job: saved_run(database, run) for job, run in batch.runs.items()}
        return found
    finally:
        ledger.close()


def request_size(request: dict) -> int:
    """Count the characters of a request's system and message text."""
    texts = [request.get("system", "")]
    texts += [message.get("content", "") for message in request.get("messages", [])]
    return sum(_characters(text) for text in texts)


def _characters(content: object) -> int:
    """Count the text in a string or a list of blocks, including tool results."""
    if isinstance(content, str):
        return len(content)
    total = 0
    for block in content if isinstance(content, list) else []:
        if block.get("type") == "text":
            total += len(block.get("text", ""))
        elif block.get("type") == "tool_result":
            total += _characters(block.get("content", ""))
    return total


def simple_estimates(
    originals: Mapping[str, SavedRun],
    old: Mapping[str, SavedRun],
    new: Mapping[str, SavedRun],
    model_changes: Mapping[str, str],
    prices: Prices,
) -> tuple[list[JobEstimate], dict[str, str]]:
    """Give each job its simple estimate, and say which rule was used.

    originals holds the real runs of the original, and old and new the
    rehearsals of both versions, all by job id. A rehearsal is used for a job if
    both rehearsals sent as many requests as the real run. Each request is then
    estimated as its real input, stretched by how much the rehearsed text grew,
    with its real output. Other jobs keep the original's tokens at the new
    model's price. No job is marked as unchanged.
    """
    used = {call.model for saved in originals.values() for call in saved.trace.calls}
    model_changes = {a: b for a, b in model_changes.items() if a in used}
    plain = job_estimates([s.trace for s in originals.values()], model_changes, prices)
    estimates, rules = [], {}
    for job in plain:
        calls = originals[job.job_id].trace.calls
        estimate = _rehearsed(calls, old.get(job.job_id), new.get(job.job_id), prices)
        rules[job.job_id] = BASELINE if estimate is None else REHEARSED
        if estimate is not None:
            job = replace(job, simple_estimate=estimate)
        estimates.append(job)
    return estimates, rules


def _rehearsed(
    calls: tuple[Call, ...], old: SavedRun | None, new: SavedRun | None, prices: Prices
) -> int | None:
    """Return the estimate from two rehearsals, or None if they cannot be used."""
    if old is None or new is None or not (old.counts and new.counts):
        return None
    if not len(old.requests) == len(new.requests) == len(calls):
        return None
    total = Fraction(0)  # Exact, so that rounding happens only once, at the end.
    for call, before, after in zip(calls, old.requests, new.requests):
        size = request_size(before)
        if not size:
            return None
        grown = Fraction(request_size(after), size)
        input_price, output_price = price_of(
            after["model"], prices, round(all_input(call) * grown)
        )
        # Each kind of input grows alike and has its own price.
        total += grown * (
            call.input_tokens * input_price
            + cached_input_cost(
                input_price, call.cache_read_tokens,
                call.cache_write_5m_tokens, call.cache_write_1h_tokens,
            )
        ) + call.output_tokens * output_price
    return round(total) or None
