import threading

import pytest

from foresight.ledger import HARD_LIMIT, BudgetExceeded, Ledger
from foresight.prices import from_dollars


def reserve(ledger, amount, experiment="pilot", experiment_limit=HARD_LIMIT):
    return ledger.reserve(
        amount=amount,
        experiment=experiment,
        experiment_limit=experiment_limit,
        app_type="single_turn",
        job_id="job-1",
        app_version="original",
        run_number=1,
        step=1,
        request_key="key",
        request_model="claude-sonnet-5-5",
        request_json="{}",
    )


def complete(ledger, row_id, cost):
    ledger.mark_completed(row_id, cost=cost, input_tokens=1, output_tokens=1, response_json="{}")


def test_hard_limit_is_seventy_five_dollars():
    assert HARD_LIMIT == from_dollars(75)


def test_spending_may_reach_but_not_pass_the_hard_limit(ledger):
    reserve(ledger, HARD_LIMIT)
    with pytest.raises(BudgetExceeded):
        reserve(ledger, 1)
    assert ledger.amount_used() == HARD_LIMIT


def test_hard_limit_covers_all_experiments_together(ledger):
    reserve(ledger, HARD_LIMIT - 5, experiment="pilot")
    with pytest.raises(BudgetExceeded, match="total"):
        reserve(ledger, 6, experiment="full")


def test_experiment_limit_applies_only_to_that_experiment(ledger):
    reserve(ledger, from_dollars(1), experiment="pilot")
    with pytest.raises(BudgetExceeded, match="pilot"):
        reserve(ledger, 1, experiment="pilot", experiment_limit=from_dollars(1))
    reserve(ledger, 1, experiment="full", experiment_limit=from_dollars(1))


def test_actual_cost_replaces_the_reservation(ledger):
    complete(ledger, reserve(ledger, 1_000), cost=300)
    assert ledger.amount_used() == 300


def test_uncertain_requests_count_in_full_and_rejected_ones_do_not(ledger):
    ledger.mark_uncertain(reserve(ledger, 1_000), "Connection lost")
    ledger.mark_rejected(reserve(ledger, 5_000), "Bad request")
    assert ledger.amount_used() == 1_000


def test_unfinished_requests_still_count_after_a_restart(tmp_path):
    first = Ledger(tmp_path / "test.db")
    reserve(first, 1_000)
    first.close()
    second = Ledger(tmp_path / "test.db")
    assert second.amount_used() == 1_000
    second.close()


def test_two_open_ledgers_share_one_budget(tmp_path):
    first, second = Ledger(tmp_path / "test.db"), Ledger(tmp_path / "test.db")
    reserve(first, HARD_LIMIT - 5)
    with pytest.raises(BudgetExceeded):
        reserve(second, 6)
    first.close()
    second.close()


def test_a_request_can_only_be_finished_once(ledger):
    row_id = reserve(ledger, 1_000)
    complete(ledger, row_id, cost=300)
    with pytest.raises(RuntimeError):
        ledger.mark_rejected(row_id, "Too late")
    assert ledger.amount_used() == 300


def test_reservation_must_be_positive(ledger):
    with pytest.raises(ValueError):
        reserve(ledger, 0)


def test_saved_request_returns_its_response_cost_and_tokens(ledger):
    assert ledger.find_saved("key") is None
    row_id = reserve(ledger, 1_000)
    assert ledger.find_saved("key") is None
    complete(ledger, row_id, cost=300)
    assert dict(ledger.find_saved("key")) == {
        "response_json": "{}",
        "cost_nanodollars": 300,
        "cache_read_tokens": 0,
        "cache_write_5m_tokens": 0,
        "cache_write_1h_tokens": 0,
        "usage_input_tokens": 1,
        "usage_output_tokens": 1,
        "unresolved_attempts": 0,
    }


@pytest.mark.parametrize("dollars", [1, 200])
def test_a_given_total_limit_is_enforced_also_for_requests_at_once(tmp_path, dollars):
    limit, path = from_dollars(dollars), tmp_path / "test.db"
    first = Ledger(path, total_limit=limit)
    share = limit // 4
    blocked = []

    def ask():
        ledger = first.reopen()
        try:
            reserve(ledger, share, experiment_limit=10 * limit)
        except BudgetExceeded as error:
            blocked.append(str(error))
        finally:
            ledger.close()

    threads = [threading.Thread(target=ask) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert first.amount_used() == 4 * share and len(blocked) == 8
    assert all(f"by the total limit of ${dollars}.0000" in text for text in blocked)
    # A limit below what is used is allowed, and blocks.
    lower = Ledger(path, total_limit=1)
    with pytest.raises(BudgetExceeded, match="total"):
        reserve(lower, 1, experiment="other")
    lower.close()
    first.close()


@pytest.mark.parametrize("limit", [0, -1, float("nan"), float("inf"), "100", 1.5, True])
def test_no_total_limit_switches_the_check_off(tmp_path, limit):
    with pytest.raises(ValueError, match="total limit"):
        Ledger(tmp_path / "test.db", total_limit=limit)
    assert not (tmp_path / "test.db").exists()
