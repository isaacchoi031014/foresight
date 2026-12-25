"""Reads the records of mini-SWE-agent on SWE-bench Verified (docs/experiments/04-swe-bench/protocol.md).

One folder per version holds one file per job, <job id>.traj.json. Each version
is read into a small table of token counts, saved as JSON with the SHA-256 of
every source file, so that the large raw files can be deleted. Traces are made
from the table. Stored cost figures are never read.
"""

import hashlib
import json
import mmap
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from foresight.locked import check_unlocked
from foresight.trace import Call, Trace

APP = "swebench-verified"  # Must not be changed: it is part of the seed and of LOCKED_APPS.
FINISHED = "Submitted"  # Any other exit status means that the job ended early.
FORMAT = 2
MAX_WORKERS = 4
LARGE_FILE = 200 * 2**20  # Bytes. Larger files are shortened before they are read.
LONG_TEXT = 2**20  # Bytes of one text. No setting, name or token count is this long.
JSON_TEXT = re.compile(rb'"[^"\\]*+(?:\\.[^"\\]*+)*+"', re.DOTALL)

# Problems counted for each job. The first three make a comparison ungradable.
MISSING = ("missing_id", "missing_usage", "zero_input")
VIOLATIONS = ("total_differs", "cache_above_input", "reasoning_above_output")
SETTINGS = ("system_template", "instance_template", "step_limit", "cost_limit", "mini_version",
            "model_settings")  # fmt: skip


def read_job(path: Path) -> dict:
    """Return the table entry of one file: its requests and counts."""
    data, sha256 = _load(path)
    job_id = data["instance_id"]
    if path.name != f"{job_id}.traj.json":
        raise ValueError("The file is named for another job.")
    info = data["info"]
    entry = {
        "file": path.name,
        "sha256": sha256,
        "exit_status": str(info.get("exit_status")),
        "api_calls": info["model_stats"]["api_calls"],
        "requests": [],  # [input tokens, output tokens, model, order]
        "stored": 0,  # Requests found, with or without usable token counts.
        "rejected": 0,
        # Assistant messages with no response stored. A rejected answer is a user
        # message, so it is never counted here as well.
        "missing_response": 0,
        "failed": 0,  # Failed requests without token counts. They are free.
        **dict.fromkeys((*MISSING, *VIOLATIONS), 0),
        "settings": _settings(info),
    }
    for message in data["messages"]:
        extra = message.get("extra") or {}
        if message.get("role") == "user" and extra.get("interrupt_type") == "FormatError":
            entry["rejected"] += 1
        if message.get("object") == "response":
            _add(entry, message, "input", "output")
        elif extra.get("response"):
            _add(entry, extra["response"], "prompt", "completion")
        elif message.get("role") == "assistant":
            entry["missing_response"] += 1
    return entry


def _load(path: Path) -> tuple[dict, str]:
    """Return the content of a file and its SHA-256.

    One record is 1.7 GB, more than a small computer can hold several times over.
    In such a file, very long texts are replaced before the content is read.
    """
    if path.stat().st_size <= LARGE_FILE:
        raw = path.read_bytes()
        return json.loads(raw), hashlib.sha256(raw).hexdigest()
    with path.open("rb") as file:
        sha256 = hashlib.file_digest(file, "sha256").hexdigest()
        with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as content:
            return json.loads(_without_long_texts(content)), sha256


def _without_long_texts(content) -> bytes:
    """Return the JSON with every text above LONG_TEXT replaced by "CUT"."""
    parts, done = [], 0
    for text in JSON_TEXT.finditer(content):
        if text.end() - text.start() > LONG_TEXT:
            parts += [content[done : text.start()], b'"CUT"']
            done = text.end()
    return b"".join([*parts, content[done:]])


def _add(entry: dict, response: dict, input_name: str, output_name: str) -> None:
    """Add one request. The two formats name their token fields differently."""
    usage = response.get("usage") or {}
    tokens_in, tokens_out = usage.get(f"{input_name}_tokens"), usage.get(f"{output_name}_tokens")
    counted = all(type(n) is int and n >= 0 for n in (tokens_in, tokens_out))
    if response.get("status") == "failed" and not counted:
        entry["failed"] += 1
        return
    entry["stored"] += 1
    entry["missing_id"] += not response.get("id")
    if not counted:
        entry["missing_usage"] += 1
        return
    entry["zero_input"] += tokens_in == 0
    read = usage.get(f"{input_name}_tokens_details") or {}
    written = usage.get(f"{output_name}_tokens_details") or {}
    cached = max(read.get("cached_tokens") or 0, usage.get("cache_read_input_tokens") or 0)
    created = max(
        read.get("cache_creation_tokens") or 0, usage.get("cache_creation_input_tokens") or 0
    )
    entry["total_differs"] += usage.get("total_tokens") != tokens_in + tokens_out
    entry["cache_above_input"] += cached + created > tokens_in
    entry["reasoning_above_output"] += (written.get("reasoning_tokens") or 0) > tokens_out
    model = response.get("model")
    entry["requests"].append([tokens_in, tokens_out, str(model), len(entry["requests"]) + 1])


def _settings(info: dict) -> dict:
    """Return a fingerprint of each setting, so that jobs and versions can be compared."""
    agent = info["config"]["agent"]
    model = {k: v for k, v in info["config"]["model"].items() if k != "model_name"}
    values = {**agent, "mini_version": info.get("mini_version"), "model_settings": model}
    return {
        name: hashlib.sha256(json.dumps(values.get(name), sort_keys=True).encode()).hexdigest()[:12]
        for name in SETTINGS
    }


def _read_safely(path: Path) -> tuple[dict | None, str | None]:
    try:
        return read_job(path), None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        # Only the kind of error: its message could quote the record.
        return None, f"{path.name}: {type(error).__name__}"


def extract_version(folder: Path, tables: Path, workers: int = MAX_WORKERS) -> str:
    """Read one version's folder and save its table. Return what happened, in words.

    A version whose raw files are gone keeps the table it has. No table is saved
    if a file cannot be read, or if there are fewer files than an earlier table has.
    """
    files = sorted(folder.glob("*.traj.json"))
    target = tables / f"{folder.name}.json"
    if not files:
        kept = "the saved table is kept" if target.exists() else "there is no table"
        return f"no files; {kept}"
    workers = max(1, min(workers, MAX_WORKERS))
    if workers == 1:
        read = [_read_safely(path) for path in files]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            read = list(pool.map(_read_safely, files, chunksize=8))
    bad = [problem for _, problem in read if problem]
    if bad:
        return f"NOT saved, {len(bad)} file(s) cannot be read, first {bad[0]}"
    if target.exists():
        missing = set(load_table(tables, folder.name)) - {p.name.split(".traj")[0] for p in files}
        if missing:
            return f"NOT saved, {len(missing)} job(s) of the saved table have no file now"
    jobs = {entry["file"].removesuffix(".traj.json"): entry for entry, _ in read}
    tables.mkdir(parents=True, exist_ok=True)
    # Written under another name first, so a stopped run leaves no broken table.
    unfinished = target.with_suffix(".tmp")
    unfinished.write_text(json.dumps({"format": FORMAT, "jobs": jobs}), encoding="utf-8")
    # Read back before it replaces anything: the raw files may be deleted later.
    try:
        same = json.loads(unfinished.read_text(encoding="utf-8"))["jobs"] == jobs
    except (ValueError, KeyError):
        same = False
    if not same:
        return "NOT saved, the table read back differs from what was written"
    unfinished.replace(target)
    return f"saved {len(jobs)} jobs"


def load_table(tables: Path, version: str) -> dict[str, dict]:
    """Return the saved table of one version: job id -> entry."""
    data = json.loads((tables / f"{version}.json").read_text(encoding="utf-8"))
    if data["format"] != FORMAT:
        raise ValueError(f"The table of {version} has another format.")
    return data["jobs"]


def traces(table: dict[str, dict], version: str, *, allow_locked: bool = False) -> list[Trace]:
    """Return a trace for every job that has at least one request with token counts."""
    check_unlocked(APP, allow_locked)
    return [
        Trace(
            app=APP,
            version=version,
            job_id=job_id,
            run=0,  # Each job was run once.
            calls=tuple(Call(model, i, o, order) for i, o, model, order in entry["requests"]),
            ended_early=None if entry["exit_status"] == FINISHED else entry["exit_status"],
        )
        for job_id, entry in sorted(table.items())
        if entry["requests"]
    ]
