"""Run the validation on independent data: uv run python -m validation

It reads the records in data/external/, makes no API calls and costs nothing.
"""

import argparse
import hashlib
import json
import os
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from foresight import evaluate, predictor, stress
from foresight.list_prices import LIST_PRICES, LIST_PRICES_CHECKED_ON
from validation import report
from validation.comparisons import COMPARISONS
from validation.load import load

PROJECT = Path(__file__).resolve().parents[2]

# The revision of the Exgentic records named in docs/experiments/02-exgentic-tau2/protocol.md.
EXGENTIC_REVISION = "a66623128fe567c67c3cc467642c671a465f8fc2"

# The predictor tagged predictor-v1. docs/experiments/02-exgentic-tau2/protocol.md says to use it unchanged.
PREDICTOR_V1_SHA256 = "7c4bb32498e5eb46feb3fc840c663e0e530f892afe288b35949a3bf890cfce96"


def main(
    argv: list[str] | None = None,
    *,
    listed=COMPARISONS,
    data: Path = PROJECT / "data",
    repetitions: int = evaluate.REPETITIONS,
    draws: int = evaluate.DRAWS,
    list_repetitions: int = stress.LIST_REPETITIONS,
) -> int:
    """listed, data and the three counts can be changed by the tests only."""
    parser = argparse.ArgumentParser(prog="validation", description=__doc__)
    parser.add_argument("--seed", type=int, default=evaluate.SEED, help="only seed 0 is official")
    parser.add_argument("--skip-leave-one-out", action="store_true")
    parser.add_argument("--stress", action="store_true", help="run only the stress tests")
    parser.add_argument("--check", action="store_true", help="only load and check the records")
    parser.add_argument(
        "--partial",
        action="store_true",
        help="grade the others although some comparisons cannot be graded (no overall result)",
    )
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    args = parser.parse_args(argv)

    if hashlib.sha256(Path(predictor.__file__).read_bytes()).hexdigest() != PREDICTOR_V1_SHA256:
        print("Stopped: predictor.py is not the version tagged predictor-v1.", file=sys.stderr)
        return 1
    # One thread for NumPy in each worker process, so they do not get in each other's way.
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ.setdefault(name, "1")

    listed = list(listed)
    names = [item.name for item in listed]
    # Stress tests and other seeds would show the official figures early.
    early = args.stress or args.seed != evaluate.SEED
    if early and not args.check and not _official_result_saved(data / "results", names):
        _say("Stopped: first save the official result (run without --stress and --seed).")
        return 1
    if any(item.source == "exgentic" for item in listed):
        revision = data / "external" / "exgentic-v2" / "REVISION"
        found = revision.read_text(encoding="utf-8").strip() if revision.is_file() else None
        if found != EXGENTIC_REVISION:
            _say(f"Stopped: {revision} must hold {EXGENTIC_REVISION}, but has {found}.")
            return 1

    _say("Loading the records...")
    comparisons, records = load(data / "external", listed)
    _say("Checking that they are complete...")
    ready, problems = evaluate.prepare_all(comparisons, LIST_PRICES)
    if args.check:
        print(report.check_report(comparisons, ready, problems, records))
        return 1 if problems else 0
    if problems and not (args.stress or args.partial):
        # Stop before anything is graded, so that no partial result is seen.
        print("Nothing was graded. These comparisons cannot be graded:")
        print("\n".join(f"  {name}: {why}" for name, why in problems.items()))
        print("To grade the others anyway, with no overall result, add --partial.")
        return 1

    settings = {"repetitions": repetitions, "draws": draws, "workers": args.workers}
    meta = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "seed": args.seed,
        "repetitions": repetitions,
        "draws": draws,
        "list_prices_checked_on": LIST_PRICES_CHECKED_ON,
        "sources": _sources(data / "external", listed),
    }
    if args.stress:
        cases, left_out = _stress_cases(comparisons, records)
        cases |= ready
        left_out |= problems
        found = stress.stress_test(
            cases,
            seed=args.seed,
            list_repetitions=list_repetitions,
            progress=_progress("Stress tests"),
            **settings,
        )
        text = report.stress_report(
            found, seed=args.seed, repetitions=repetitions, list_repetitions=list_repetitions
        )
        if left_out:
            text += "\n\nLeft out, because they cannot be graded:\n" + "\n".join(
                f"  {name}: {why}" for name, why in left_out.items()
            )
        _save(data / "results", "stress", meta | {"stress": [asdict(s) for s in found]}, text)
        print(text)
        return 0

    results = evaluate.evaluate(
        comparisons, ready, problems, seed=args.seed, progress=_progress("Grading"), **settings
    )
    overall = evaluate.judge(results)

    other_seeds = {}
    if args.seed == evaluate.SEED:
        for seed in evaluate.OTHER_SEEDS:
            other = evaluate.evaluate(
                comparisons,
                ready,
                problems,
                seed=seed,
                sizes=(evaluate.MAIN_SIZE,),
                pairings=False,
                progress=_progress(f"Seed {seed}"),
                **settings,
            )
            other_seeds[seed] = (other, evaluate.judge(other))

    left_out = None
    if not args.skip_leave_one_out:
        left_out = evaluate.leave_one_out(
            results, ready, seed=args.seed, progress=_progress("Leave-one-out"), **settings
        )

    text = report.official_report(
        results,
        overall,
        records,
        seed=args.seed,
        repetitions=repetitions,
        leave_one_out=left_out,
        other_seeds=other_seeds,
    )
    complete = meta | {
        # Only a full run with seed 0 unlocks the stress tests and other seeds.
        "official": (args.seed, repetitions, draws)
        == (evaluate.SEED, evaluate.REPETITIONS, evaluate.DRAWS),
        "comparison_names": names,
        "overall": asdict(overall),
        "comparisons": [asdict(r) for r in results],
        "records": records,
        "failure_cases": evaluate.failure_cases(results),
        "leave_one_out": asdict(left_out) if left_out else None,
        "other_seeds": {
            seed: {"overall": asdict(o), "comparisons": [asdict(r) for r in found]}
            for seed, (found, o) in other_seeds.items()
        },
    }
    _save(data / "results", "validation", complete, text)
    print(text)
    return 0


def _official_result_saved(folder: Path, names: list[str]) -> bool:
    """Say whether a seed-0 result of exactly these comparisons has been saved."""
    for path in folder.glob("validation-seed0-*.json"):
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("official") is True and saved.get("comparison_names") == names:
            return True
    return False


def _sources(external: Path, listed: list) -> dict:
    """Return which records were used: the revision and a fingerprint of each file."""
    files = {
        external / "tau2" / name
        for item in listed
        if item.source == "tau2"
        for name in (item.original, item.changed)
    }
    revision = None
    if any(item.source == "exgentic" for item in listed):
        files |= set((external / "exgentic-v2").glob("*.parquet"))
        revision = EXGENTIC_REVISION
    hashes = {}
    for path in sorted(files):
        if path.is_file():
            with path.open("rb") as file:
                digest = hashlib.file_digest(file, "sha256").hexdigest()
            hashes[str(path.relative_to(external))] = digest
    return {"exgentic_revision": revision, "sha256": hashes}


def _stress_cases(comparisons: list, records: dict) -> tuple[dict, dict]:
    """Return each unchanged application's jobs, and why any of them is left out."""
    cases, left_out = {}, {}
    for comparison in sorted(comparisons, key=lambda c: c.app):
        name = f"unchanged {comparison.app}"
        if name in cases or name in left_out:
            continue
        # Only the original matters here; a bad changed version does not.
        problem = records[comparison.name].get("original_problem")
        if not problem and not comparison.original:
            problem = comparison.problem
        if not problem:
            try:
                cases[name] = stress.unchanged_application(comparison, LIST_PRICES)
                continue
            except evaluate.Ungradable as error:
                problem = str(error)
        left_out[name] = problem
    return cases, left_out


def _save(folder: Path, name: str, complete: dict, text: str) -> None:
    """Write the results as JSON and text. Earlier results are not overwritten."""
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = folder / f"{name}-seed{complete['seed']}-{stamp}"
    path.with_suffix(".json").write_text(json.dumps(complete, indent=1), encoding="utf-8")
    path.with_suffix(".txt").write_text(text + "\n", encoding="utf-8")
    _say(f"Saved {path}.json and .txt")


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _progress(what: str):
    """Report every tenth of the way on stderr."""

    def report_progress(done: int, total: int) -> None:
        if done == total or done * 10 // total != (done - 1) * 10 // total:
            _say(f"{what}: {done}/{total}")

    return report_progress


if __name__ == "__main__":
    sys.exit(main())
