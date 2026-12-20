from datetime import date
from decimal import Decimal

import pytest

from spendwise.budgets import (
    BudgetStatus,
    budget_status,
    budget_statuses,
    remove_budget,
    set_budget,
)
from spendwise.errors import MoneyError, NotFoundError, RatesError
from spendwise.expenses import add_expense, rename_category
from spendwise.money import Money
from spendwise.rates import Rates

RATES = Rates("USD", date(2026, 12, 1), {"SAR": Decimal("3.75")})
DECEMBER = date(2026, 12, 1)


def sar(text):
    return Money.parse(text, "SAR")


@pytest.mark.parametrize(
    ("spent", "state"),
    [
        ("0", "ok"),
        ("1199.99", "ok"),
        ("1200", "near"),
        ("1500", "near"),
        ("1500.01", "over"),
    ],
)
def test_state_thresholds(spent, state):
    assert BudgetStatus("groceries", sar("1500"), sar(spent)).state == state


def test_remaining_can_go_negative():
    status = BudgetStatus("groceries", sar("100"), sar("130.50"))
    assert status.remaining == sar("-30.50")
    assert f"{status.used:.0%}" == "130%"


def test_set_budget_replaces_previous_value(conn):
    set_budget(conn, "Groceries", sar("1500"))
    set_budget(conn, "groceries", Money.parse("400", "USD"))
    [status] = budget_statuses(conn, DECEMBER, RATES)
    assert status.limit == Money.parse("400", "USD")


def test_budget_must_be_positive(conn):
    with pytest.raises(MoneyError):
        set_budget(conn, "groceries", sar("0"))


def test_spending_only_counts_the_month_and_category(conn):
    set_budget(conn, "groceries", sar("1500"))
    add_expense(conn, date(2026, 12, 1), sar("100"), "groceries")
    add_expense(conn, date(2026, 12, 31), sar("50.25"), "groceries")
    add_expense(conn, date(2026, 11, 30), sar("999"), "groceries")
    add_expense(conn, date(2026, 12, 15), sar("999"), "rent")

    status = budget_status(conn, "Groceries", DECEMBER, RATES)
    assert status is not None
    assert status.spent == sar("150.25")
    assert budget_status(conn, "rent", DECEMBER, RATES) is None


def test_other_currencies_are_converted_to_the_budget_currency(conn):
    set_budget(conn, "travel", sar("1000"))
    add_expense(conn, date(2026, 12, 2), Money.parse("100", "USD"), "travel")
    add_expense(conn, date(2026, 12, 3), sar("25"), "travel")

    status = budget_status(conn, "travel", DECEMBER, RATES)
    assert status is not None
    assert status.spent == sar("400")


def test_missing_rate_is_an_error_not_a_zero(conn):
    set_budget(conn, "travel", sar("1000"))
    add_expense(conn, date(2026, 12, 2), Money.parse("100", "EUR"), "travel")
    with pytest.raises(RatesError, match="EUR"):
        budget_statuses(conn, DECEMBER, RATES)


def test_remove_budget(conn):
    set_budget(conn, "groceries", sar("1500"))
    remove_budget(conn, "groceries")
    assert budget_statuses(conn, DECEMBER, RATES) == []
    with pytest.raises(NotFoundError):
        remove_budget(conn, "groceries")
    with pytest.raises(NotFoundError):
        remove_budget(conn, "never existed")


def test_merging_categories_keeps_a_budget(conn):
    set_budget(conn, "grocery", sar("1500"))
    add_expense(conn, date(2026, 12, 2), sar("10"), "groceries")
    rename_category(conn, "grocery", "groceries")
    [status] = budget_statuses(conn, DECEMBER, RATES)
    assert (status.category, status.limit, status.spent) == ("groceries", sar("1500"), sar("10"))


def test_merging_onto_a_category_with_a_budget_keeps_the_target_budget(conn):
    set_budget(conn, "grocery", sar("1500"))
    set_budget(conn, "groceries", sar("800"))
    rename_category(conn, "grocery", "groceries")
    [status] = budget_statuses(conn, DECEMBER, RATES)
    assert status.limit == sar("800")


def test_status_for_one_category_ignores_problems_in_others(conn):
    set_budget(conn, "groceries", sar("100"))
    set_budget(conn, "travel", sar("1000"))
    add_expense(conn, date(2026, 12, 2), Money.parse("100", "EUR"), "travel")  # no EUR rate
    add_expense(conn, date(2026, 12, 3), sar("90"), "groceries")

    status = budget_status(conn, "groceries", DECEMBER, RATES)
    assert status is not None
    assert status.state == "near"
