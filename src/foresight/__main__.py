"""Shows spending so far. Run with: uv run python -m foresight"""

from foresight.ledger import DEFAULT_PATH, HARD_LIMIT, Ledger
from foresight.prices import format_dollars


def main() -> None:
    used = 0
    if DEFAULT_PATH.exists():
        ledger = Ledger()
        used = ledger.amount_used()
        ledger.close()
    print(f"Used or reserved: {format_dollars(used)}")
    print(f"Remaining:        {format_dollars(HARD_LIMIT - used)}")
    print(f"Hard limit:       {format_dollars(HARD_LIMIT)}")


if __name__ == "__main__":
    main()
