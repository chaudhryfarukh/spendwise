"""Reading and writing expenses and categories.

These functions never commit; the caller decides where the transaction ends.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import date, datetime

from spendwise.errors import MoneyError, NotFoundError, SpendwiseError
from spendwise.money import Money


@dataclass(frozen=True)
class Expense:
    id: int
    spent_on: date
    money: Money
    category: str
    note: str


def parse_date(text: str) -> date:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise SpendwiseError(f"not a date: {text!r} (expected YYYY-MM-DD)") from None


def parse_month(text: str) -> date:
    try:
        return datetime.strptime(text.strip(), "%Y-%m").date()
    except ValueError:
        raise SpendwiseError(f"not a month: {text!r} (expected YYYY-MM)") from None


def month_range(month: date) -> tuple[str, str]:
    """ISO dates for the first day of the month and the first day of the next one."""
    start = month.replace(day=1)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return start.isoformat(), end.isoformat()


def normalize_category(name: str) -> str:
    # str.lower() handles non-ASCII text, unlike SQLite's NOCASE collation.
    cleaned = " ".join(name.split()).lower()
    if not cleaned:
        raise SpendwiseError("category name cannot be empty")
    return cleaned


def category_id(conn: sqlite3.Connection, name: str, *, create: bool = True) -> int | None:
    name = normalize_category(name)
    row = conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()
    if row:
        return int(row["id"])
    if not create:
        return None
    cur = conn.execute("INSERT INTO categories (name) VALUES (?)", (name,))
    assert cur.lastrowid is not None
    return cur.lastrowid


def _check_positive(money: Money) -> None:
    if money.minor <= 0:
        raise MoneyError(f"amount must be greater than zero, got {money}")


def add_expense(
    conn: sqlite3.Connection,
    spent_on: date,
    money: Money,
    category: str,
    note: str = "",
    *,
    import_key: str | None = None,
) -> int:
    _check_positive(money)
    cur = conn.execute(
        "INSERT INTO expenses (spent_on, amount_minor, currency, category_id, note, import_key)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            spent_on.isoformat(),
            money.minor,
            money.currency,
            category_id(conn, category),
            note,
            import_key,
        ),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


_SELECT = """
    SELECT e.id, e.spent_on, e.amount_minor, e.currency, c.name AS category, e.note
    FROM expenses e JOIN categories c ON c.id = e.category_id
"""


def _to_expense(row: sqlite3.Row) -> Expense:
    return Expense(
        id=row["id"],
        spent_on=date.fromisoformat(row["spent_on"]),
        money=Money(row["amount_minor"], row["currency"]),
        category=row["category"],
        note=row["note"],
    )


def get_expense(conn: sqlite3.Connection, expense_id: int) -> Expense:
    row = conn.execute(_SELECT + " WHERE e.id = ?", (expense_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"no expense with id {expense_id}")
    return _to_expense(row)


def list_expenses(
    conn: sqlite3.Connection,
    *,
    month: date | None = None,
    category: str | None = None,
    currency: str | None = None,
    limit: int | None = None,
) -> list[Expense]:
    """Matching expenses, oldest first. With a limit, the most recent ones are kept."""
    where: list[str] = []
    params: list[object] = []
    if month:
        where.append("e.spent_on >= ? AND e.spent_on < ?")
        params.extend(month_range(month))
    if category:
        where.append("c.name = ?")
        params.append(normalize_category(category))
    if currency:
        where.append("e.currency = ?")
        params.append(currency)

    sql = _SELECT
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY e.spent_on DESC, e.id DESC"
    if limit:
        sql += " LIMIT ?"
        params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return [_to_expense(row) for row in reversed(rows)]


def update_expense(
    conn: sqlite3.Connection,
    expense_id: int,
    *,
    spent_on: date | None = None,
    money: Money | None = None,
    category: str | None = None,
    note: str | None = None,
) -> Expense:
    current = get_expense(conn, expense_id)
    updated = replace(
        current,
        spent_on=spent_on or current.spent_on,
        money=money or current.money,
        category=category or current.category,
        note=current.note if note is None else note,
    )
    _check_positive(updated.money)
    conn.execute(
        "UPDATE expenses SET spent_on = ?, amount_minor = ?, currency = ?, category_id = ?,"
        " note = ? WHERE id = ?",
        (
            updated.spent_on.isoformat(),
            updated.money.minor,
            updated.money.currency,
            category_id(conn, updated.category),
            updated.note,
            expense_id,
        ),
    )
    return get_expense(conn, expense_id)


def delete_expense(conn: sqlite3.Connection, expense_id: int) -> Expense:
    expense = get_expense(conn, expense_id)
    conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
    return expense


def list_categories(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    """Category names with the number of expenses in each."""
    rows = conn.execute(
        "SELECT c.name, COUNT(e.id) AS n FROM categories c"
        " LEFT JOIN expenses e ON e.category_id = c.id"
        " GROUP BY c.id ORDER BY c.name"
    ).fetchall()
    return [(row["name"], row["n"]) for row in rows]


def rename_category(conn: sqlite3.Connection, old: str, new: str) -> bool:
    """Rename a category. Renaming onto an existing name merges the two; returns True if merged."""
    old_id = category_id(conn, old, create=False)
    if old_id is None:
        raise NotFoundError(f"no category named {normalize_category(old)!r}")
    new_id = category_id(conn, new, create=False)
    if new_id is None:
        conn.execute(
            "UPDATE categories SET name = ? WHERE id = ?", (normalize_category(new), old_id)
        )
        return False
    if new_id == old_id:
        return False
    conn.execute("UPDATE expenses SET category_id = ? WHERE category_id = ?", (new_id, old_id))
    # Keep the old budget only if the target has none; otherwise the cascade drops it.
    conn.execute(
        "UPDATE OR IGNORE budgets SET category_id = ? WHERE category_id = ?", (new_id, old_id)
    )
    conn.execute("DELETE FROM categories WHERE id = ?", (old_id,))
    return True


def monthly_totals(conn: sqlite3.Connection, month: date) -> list[tuple[str, Money]]:
    """Spending per category and currency for one month, summed in SQL."""
    rows = conn.execute(
        "SELECT c.name, e.currency, SUM(e.amount_minor) AS total"
        " FROM expenses e JOIN categories c ON c.id = e.category_id"
        " WHERE e.spent_on >= ? AND e.spent_on < ?"
        " GROUP BY c.name, e.currency ORDER BY c.name, e.currency",
        month_range(month),
    ).fetchall()
    return [(row["name"], Money(row["total"], row["currency"])) for row in rows]
