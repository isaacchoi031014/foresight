"""The spending guard and the record of every AI request.

Each request is one row in a SQLite database file. Before a paid request is
sent, its highest possible cost is reserved. Afterward, the reservation is
replaced with the actual cost.

A row has one of these statuses:
    reserved   The request was started. If the program crashes, it stays here.
    completed  A response was saved and the actual cost is known.
    uncertain  The request may have been charged, but the cost is not known.
    rejected   The provider refused the request, so nothing was charged.

Reserved and uncertain rows count at their full reserved amount. The guard may
therefore overestimate spending, which is safer than underestimating it.
"""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from foresight.prices import format_dollars, from_dollars

# Approved by the project owner. Do not raise this without their agreement.
HARD_LIMIT = from_dollars(75)

# The spending history lives in this file. Deleting it would reset the total to
# $0, so never delete it. Paid calls are only allowed with this file.
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "foresight.db"

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    experiment TEXT NOT NULL,
    app_type TEXT NOT NULL,
    job_id TEXT NOT NULL,
    app_version TEXT NOT NULL,
    run_number INTEGER NOT NULL,
    step INTEGER NOT NULL,
    request_key TEXT NOT NULL,
    request_model TEXT NOT NULL,
    request_json TEXT NOT NULL,
    status TEXT NOT NULL,
    reserved_nanodollars INTEGER NOT NULL,
    cost_nanodollars INTEGER,
    usage_input_tokens INTEGER,
    usage_output_tokens INTEGER,
    response_json TEXT,
    note TEXT,
    cache_read_tokens INTEGER,
    cache_write_5m_tokens INTEGER,
    cache_write_1h_tokens INTEGER
)
"""
# Added later. An older ledger gets these columns, empty in its old rows.
_CACHE_COLUMNS = ("cache_read_tokens", "cache_write_5m_tokens", "cache_write_1h_tokens")

_AMOUNT_USED = """
SELECT COALESCE(SUM(CASE status
    WHEN 'completed' THEN cost_nanodollars
    WHEN 'rejected' THEN 0
    ELSE reserved_nanodollars END), 0)
FROM requests
"""


class BudgetExceeded(Exception):
    """A request was blocked because it could exceed a spending limit."""


class Ledger:
    _total_limit = None  # Not given: HARD_LIMIT.

    def __init__(self, path: Path | str = DEFAULT_PATH, *, total_limit: int | None = None):
        """total_limit, in nanodollars, replaces HARD_LIMIT for a customer of the GitHub
        Actions. This project's own commands never give it."""
        if total_limit is not None and (type(total_limit) is not int or total_limit <= 0):
            raise ValueError("The total limit must be a whole number of nanodollars above zero.")
        self._total_limit = total_limit
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None lets reserve() control its own transaction.
        self._db = sqlite3.connect(self.path, isolation_level=None, timeout=30)
        self._db.row_factory = sqlite3.Row
        self._db.execute(_CREATE_TABLE)
        self._add_missing_columns()

    def _add_missing_columns(self) -> None:
        """Bring an older ledger up to date. No row and no other value changes."""
        def missing() -> list[str]:
            present = {row["name"] for row in self._db.execute("PRAGMA table_info(requests)")}
            return [name for name in _CACHE_COLUMNS if name not in present]

        if not missing():
            return
        self._db.execute("BEGIN IMMEDIATE")  # Another program may be doing the same.
        try:
            for name in missing():
                self._db.execute(f"ALTER TABLE requests ADD COLUMN {name} INTEGER")
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    @property
    def total_limit(self) -> int:
        """The most that all requests of this ledger may cost together."""
        return HARD_LIMIT if self._total_limit is None else self._total_limit

    def reopen(self) -> "Ledger":
        """Another connection to the same file, with the same total limit."""
        return Ledger(self.path, total_limit=self._total_limit)

    def close(self) -> None:
        self._db.close()

    def amount_used(self, experiment: str | None = None) -> int:
        """Return spending so far, in total or for one experiment."""
        if experiment is None:
            return self._db.execute(_AMOUNT_USED).fetchone()[0]
        query = _AMOUNT_USED + " WHERE experiment = ?"
        return self._db.execute(query, (experiment,)).fetchone()[0]

    def find_saved(self, request_key: str) -> sqlite3.Row | None:
        """Return the saved response, cost and tokens of a completed request, if there is one.

        unresolved_attempts counts earlier tries that may also have been charged.
        """
        present = {row["name"] for row in self._db.execute("PRAGMA table_info(requests)")}
        # A ledger opened only for reading may be older than the cache columns.
        cached = "".join(
            f"{name if name in present else 'NULL AS ' + name}, " for name in _CACHE_COLUMNS
        )
        return self._db.execute(
            "SELECT response_json, cost_nanodollars, usage_input_tokens, usage_output_tokens,"
            f" {cached}"
            " (SELECT COUNT(*) FROM requests WHERE request_key = ?"
            " AND status IN ('uncertain', 'reserved')) AS unresolved_attempts"
            " FROM requests WHERE request_key = ? AND status = 'completed' ORDER BY id LIMIT 1",
            (request_key, request_key),
        ).fetchone()

    def last_run_number(self, *, app_type: str, job_id: str) -> int:
        """Return the highest run number used for a job by any version, or 0.

        All versions count because they share saved answers to identical requests.
        """
        return self._db.execute(
            "SELECT COALESCE(MAX(run_number), 0) FROM requests"
            " WHERE app_type = ? AND job_id = ?",
            (app_type, job_id),
        ).fetchone()[0]

    def reserve(
        self,
        *,
        amount: int,
        experiment: str,
        experiment_limit: int,
        app_type: str,
        job_id: str,
        app_version: str,
        run_number: int,
        step: int,
        request_key: str,
        request_model: str,
        request_json: str,
    ) -> int:
        """Set aside money for a request. Raises BudgetExceeded if it could pass a limit."""
        if amount <= 0:
            raise ValueError("The reserved amount must be positive.")
        # IMMEDIATE locks the database, so two programs cannot both check the
        # balance and then spend the same remaining money.
        self._db.execute("BEGIN IMMEDIATE")
        try:
            self._check_limit("total", self.amount_used(), amount, self.total_limit)
            self._check_limit(
                f"{experiment!r}", self.amount_used(experiment), amount, experiment_limit
            )
            row_id = self._db.execute(
                "INSERT INTO requests (started_at, experiment, app_type, job_id,"
                " app_version, run_number, step, request_key, request_model, request_json,"
                " status, reserved_nanodollars)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reserved', ?)",
                (
                    datetime.now(UTC).isoformat(),
                    experiment,
                    app_type,
                    job_id,
                    app_version,
                    run_number,
                    step,
                    request_key,
                    request_model,
                    request_json,
                    amount,
                ),
            ).lastrowid
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        return row_id

    @staticmethod
    def _check_limit(name: str, used: int, amount: int, limit: int) -> None:
        if used + amount > limit:
            raise BudgetExceeded(
                f"Request blocked by the {name} limit of {format_dollars(limit)}: "
                f"{format_dollars(used)} is used or reserved, and this request "
                f"could cost up to {format_dollars(amount)}."
            )

    def mark_completed(
        self, row_id: int, *, cost: int, input_tokens: int, output_tokens: int,
        response_json: str, cache_read_tokens: int = 0, cache_write_5m_tokens: int = 0,
        cache_write_1h_tokens: int = 0,
    ) -> None:
        self._finish(
            row_id,
            "status = 'completed', cost_nanodollars = ?, usage_input_tokens = ?,"
            " usage_output_tokens = ?, response_json = ?, cache_read_tokens = ?,"
            " cache_write_5m_tokens = ?, cache_write_1h_tokens = ?",
            (cost, input_tokens, output_tokens, response_json, cache_read_tokens,
             cache_write_5m_tokens, cache_write_1h_tokens),
        )

    def mark_uncertain(self, row_id: int, note: str, response_json: str | None = None) -> None:
        self._finish(
            row_id, "status = 'uncertain', note = ?, response_json = ?", (note, response_json)
        )

    def mark_rejected(self, row_id: int, note: str) -> None:
        self._finish(row_id, "status = 'rejected', note = ?", (note,))

    def _finish(self, row_id: int, changes: str, values: tuple) -> None:
        updated = self._db.execute(
            f"UPDATE requests SET {changes} WHERE id = ? AND status = 'reserved'",
            (*values, row_id),
        ).rowcount
        if updated != 1:
            raise RuntimeError(f"Request {row_id} is not waiting for a result.")
