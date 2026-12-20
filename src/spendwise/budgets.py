"""Monthly spending limits per category.

A budget applies to every month. Spending in other currencies is converted
into the budget's currency before it is compared.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from spendwise.errors import MoneyError, NotFoundError
from spendwise.expenses import category_id, monthly_totals, normalize_category
from spendwise.money import Money
from spendwise.rates import Rates

# Share of the budget at which we start warning.
WARN_AT = Decimal("0.8")


@dataclass(frozen=True)
class BudgetStatus:
    category: str
    limit: Money
    spent: Money

    @property
    def remaining(self) -> Money:
        return Money(self.limit.minor - self.spent.minor, self.limit.currency)

    @property
    def used(self) -> Decimal:
        return Decimal(self.spent.minor) / Decimal(self.limit.minor)

    @property
    def state(self) -> str:
        if self.spent.minor > self.limit.minor:
            return "over"
        if self.used >= WARN_AT:
            return "near"
        return "ok"


def set_budget(conn: sqlite3.Connection, category: str, limit: Money) -> None:
    if limit.minor <= 0:
        raise MoneyError(f"budget must be greater than zero, got {limit}")
    conn.execute(
        "INSERT INTO budgets (category_id, amount_minor, currency) VALUES (?, ?, ?)"
        " ON CONFLICT (category_id) DO UPDATE"
        " SET amount_minor = excluded.amount_minor, currency = excluded.currency",
        (category_id(conn, category), limit.minor, limit.currency),
    )


def remove_budget(conn: sqlite3.Connection, category: str) -> None:
    found = category_id(conn, category, create=False)
    deleted = 0
    if found is not None:
        deleted = conn.execute("DELETE FROM budgets WHERE category_id = ?", (found,)).rowcount
    if not deleted:
        raise NotFoundError(f"no budget for {normalize_category(category)!r}")


def budget_statuses(
    conn: sqlite3.Connection, month: date, rates: Rates, *, category: str | None = None
) -> list[BudgetStatus]:
    sql = (
        "SELECT c.name, b.amount_minor, b.currency FROM budgets b"
        " JOIN categories c ON c.id = b.category_id"
    )
    params: list[str] = []
    if category is not None:
        sql += " WHERE c.name = ?"
        params.append(normalize_category(category))
    rows = conn.execute(sql + " ORDER BY c.name", params).fetchall()
    totals = monthly_totals(conn, month)

    statuses = []
    for row in rows:
        limit = Money(row["amount_minor"], row["currency"])
        spent = Money(0, limit.currency)
        for name, total in totals:
            if name == row["name"]:
                spent += rates.convert(total, limit.currency)
        statuses.append(BudgetStatus(row["name"], limit, spent))
    return statuses


def budget_status(
    conn: sqlite3.Connection, category: str, month: date, rates: Rates
) -> BudgetStatus | None:
    statuses = budget_statuses(conn, month, rates, category=category)
    return statuses[0] if statuses else None
