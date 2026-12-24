"""The trace-only simple estimate: the same tokens at the new models' prices.

Unlike the estimate of the first experiment, nothing is run and no new input is
counted. Only the recorded traces of the original are used. It gives the
predictor its starting point for records that were made elsewhere.
"""

from collections.abc import Iterable, Mapping
from dataclasses import replace

from foresight.predictor import JobEstimate
from foresight.trace import Prices, Trace, cost_of_trace


def simple_estimate(original: Trace, model_changes: Mapping[str, str], prices: Prices) -> int:
    """Return the original's tokens at the changed version's prices, in nanodollars.

    model_changes maps an old model to the new one. A model that is not in it
    stays the same.
    """
    calls = tuple(
        replace(call, model=model_changes.get(call.model, call.model)) for call in original.calls
    )
    return cost_of_trace(replace(original, calls=calls), prices)


def job_estimates(
    originals: Iterable[Trace],
    model_changes: Mapping[str, str],
    prices: Prices,
    *,
    versions_identical: bool = False,
) -> list[JobEstimate]:
    """Return what the predictor needs to know about each job, from original traces.

    Give exactly one run of each job, all of the same version. Set
    versions_identical only if you know the changed version is the same as the
    original: records alone cannot prove that, even with no model change.
    """
    originals = list(originals)
    if len({trace.version for trace in originals}) > 1:
        raise ValueError("The original traces must all be of the same version.")
    if versions_identical and any(old != new for old, new in model_changes.items()):
        raise ValueError("The versions cannot be identical if a model changes.")
    used = {call.model for trace in originals for call in trace.calls}
    unused = set(model_changes) - used
    if originals and unused:
        # Probably a spelling mistake, which would silently change nothing.
        raise ValueError(f"Models to change that no original trace uses: {sorted(unused)}")

    estimates = {}
    for trace in originals:
        key = (trace.app, trace.job_id)
        if key in estimates:
            raise ValueError(f"Give one run for each job. Listed twice: {key}")
        estimate = simple_estimate(trace, model_changes, prices)
        if estimate <= 0:
            raise ValueError(f"The simple estimate of job {key} is zero, so it cannot be used.")
        estimates[key] = JobEstimate(
            app_type=trace.app,
            job_id=trace.job_id,
            original_cost=cost_of_trace(trace, prices),
            simple_estimate=estimate,
            unchanged=versions_identical,
        )
    return list(estimates.values())
