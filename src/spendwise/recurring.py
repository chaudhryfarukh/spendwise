"""Recurring expenses such as rent and subscriptions.

A rule turns into ordinary expenses as each date comes due. It counts how many
expenses it has added, rather than looking for them, so running a command twice
adds nothing new, and deleting one of the expenses (a month you skipped) does
not bring it back.
"""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from spendwise.errors import MoneyError, NotFoundError
from spendwise.expenses import add_expense, category_id
from spendwise.money import Money


class Every(StrEnum):
    week = "week"
    month = "month"


@dataclass(frozen=True)
class Recurring:
    id: int
    money: Money
    category: str
    note: str
    every: Every
    start_on: date
    added: int

    def occurrence(self, n: int) -> date:
        """The date of the n-th expense, counting from 0."""
        if self.every is Every.week:
            return self.start_on + timedelta(weeks=n)
        # Always count from the start date: stepping month by month would turn
        # the 31st into the 28th after February and keep it there.
        return add_months(self.start_on, n)

    @property
    def next_on(self) -> date:
        return self.occurrence(self.added)


def add_months(day: date, months: int) -> date:
    """The same day `months` later, or the last day of the month if it is shorter."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def add_recurring(
    conn: sqlite3.Connection,
    money: Money,
    category: str,
    note: str,
    every: Every,
    start_on: date,
) -> int:
    if money.minor <= 0:
        raise MoneyError(f"amount must be greater than zero, got {money}")
    cur = conn.execute(
        "INSERT INTO recurring (amount_minor, currency, category_id, note, every, start_on)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            money.minor,
            money.currency,
            category_id(conn, category),
            note,
            every.value,
            start_on.isoformat(),
        ),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


_SELECT = """
    SELECT r.id, r.amount_minor, r.currency, c.name AS category, r.note, r.every,
        r.start_on, r.added
    FROM recurring r JOIN categories c ON c.id = r.category_id
"""


def _to_recurring(row: sqlite3.Row) -> Recurring:
    return Recurring(
        id=row["id"],
        money=Money(row["amount_minor"], row["currency"]),
        category=row["category"],
        note=row["note"],
        every=Every(row["every"]),
        start_on=date.fromisoformat(row["start_on"]),
        added=row["added"],
    )


def list_recurring(conn: sqlite3.Connection) -> list[Recurring]:
    return [_to_recurring(row) for row in conn.execute(_SELECT + " ORDER BY r.id")]


def get_recurring(conn: sqlite3.Connection, rule_id: int) -> Recurring:
    row = conn.execute(_SELECT + " WHERE r.id = ?", (rule_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"no recurring expense with id {rule_id}")
    return _to_recurring(row)


def remove_recurring(conn: sqlite3.Connection, rule_id: int) -> Recurring:
    """Stop a rule. Expenses it already added stay."""
    rule = get_recurring(conn, rule_id)
    conn.execute("DELETE FROM recurring WHERE id = ?", (rule_id,))
    return rule


def add_due(conn: sqlite3.Connection, today: date) -> list[int]:
    """Add an expense for every occurrence on or before `today`. Returns the new ids."""
    new_ids = []
    for rule in list_recurring(conn):
        count = rule.added
        while (spent_on := rule.occurrence(count)) <= today:
            new_ids.append(add_expense(conn, spent_on, rule.money, rule.category, rule.note))
            count += 1
        if count != rule.added:
            conn.execute("UPDATE recurring SET added = ? WHERE id = ?", (count, rule.id))
    return new_ids
