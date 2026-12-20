"""Monthly spending by category, converted into one currency."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from spendwise.expenses import monthly_totals
from spendwise.money import Money
from spendwise.rates import Rates


@dataclass(frozen=True)
class MonthlyReport:
    month: date
    currency: str
    # (category, total) pairs, largest first.
    lines: list[tuple[str, Money]]
    # Currencies that were converted to produce the totals.
    converted_from: list[str]

    @property
    def total(self) -> Money:
        return sum((money for _, money in self.lines), Money(0, self.currency))

    def share(self, money: Money) -> Decimal:
        total = self.total.minor
        return Decimal(money.minor) / Decimal(total) if total else Decimal(0)


def monthly_report(
    conn: sqlite3.Connection, month: date, currency: str, rates: Rates, *, tag: str | None = None
) -> MonthlyReport:
    by_category: dict[str, Money] = {}
    converted_from: set[str] = set()
    # Totals arrive per category and currency, so each currency is converted (and
    # rounded) once per category instead of once per expense.
    for category, total in monthly_totals(conn, month, tag=tag):
        if total.currency != currency:
            converted_from.add(total.currency)
        previous = by_category.get(category, Money(0, currency))
        by_category[category] = previous + rates.convert(total, currency)

    lines = sorted(by_category.items(), key=lambda item: (-item[1].minor, item[0]))
    return MonthlyReport(month.replace(day=1), currency, lines, sorted(converted_from))


@dataclass(frozen=True)
class CategoryChange:
    category: str
    current: Money
    previous: Money

    @property
    def change(self) -> Money:
        return Money(self.current.minor - self.previous.minor, self.current.currency)

    @property
    def ratio(self) -> Decimal | None:
        """Change relative to the previous month, or None if there was nothing then."""
        if self.previous.minor == 0:
            return None
        return Decimal(self.change.minor) / Decimal(self.previous.minor)


def compare(current: MonthlyReport, previous: MonthlyReport) -> list[CategoryChange]:
    """Every category from either month: the current month's order first, then the rest."""
    if current.currency != previous.currency:
        raise ValueError("both reports must be in the same currency")
    zero = Money(0, current.currency)
    before = dict(previous.lines)
    changes = [CategoryChange(name, money, before.pop(name, zero)) for name, money in current.lines]
    changes += [
        CategoryChange(name, zero, money) for name, money in previous.lines if name in before
    ]
    return changes


def bar(value: int, largest: int, width: int = 30) -> str:
    """A bar of block characters, scaled so that `largest` fills `width`."""
    if value <= 0 or largest <= 0:
        return ""
    filled = (value * width + largest // 2) // largest
    return "\u2588" * max(filled, 1)
