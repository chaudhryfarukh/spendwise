"""Reading and writing expenses, their tags, and categories.

These functions never commit; the caller decides where the transaction ends.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from spendwise.db import fold
from spendwise.errors import MoneyError, NotFoundError, SpendwiseError
from spendwise.money import Money


@dataclass(frozen=True)
class Expense:
    id: int
    spent_on: date
    money: Money
    category: str
    note: str
    tags: tuple[str, ...] = ()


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


def previous_month(month: date) -> date:
    return (month.replace(day=1) - timedelta(days=1)).replace(day=1)


def normalize_category(name: str) -> str:
    # str.lower() handles non-ASCII text, unlike SQLite's NOCASE collation.
    cleaned = " ".join(name.split()).lower()
    if not cleaned:
        raise SpendwiseError("category name cannot be empty")
    return cleaned


def normalize_tag(text: str) -> str:
    # People type tags with a leading # out of habit; it is not part of the tag.
    tag = text.strip().removeprefix("#").lower()
    if not tag:
        raise SpendwiseError("tag cannot be empty")
    # Tags are stored and shown separated by spaces, so they must be single words.
    if any(char.isspace() or char == "," for char in tag):
        raise SpendwiseError(f"a tag is one word without spaces or commas, got {text!r}")
    return tag


def _add_tags(conn: sqlite3.Connection, expense_id: int, tags: Iterable[str]) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO expense_tags (expense_id, tag) VALUES (?, ?)",
        [(expense_id, tag) for tag in tags],
    )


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
    tags: Iterable[str] = (),
    import_key: str | None = None,
) -> int:
    _check_positive(money)
    clean_tags = [normalize_tag(tag) for tag in tags]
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
    _add_tags(conn, cur.lastrowid, clean_tags)
    return cur.lastrowid


_SELECT = """
    SELECT e.id, e.spent_on, e.amount_minor, e.currency, c.name AS category, e.note,
        (SELECT group_concat(t.tag, ' ') FROM expense_tags t WHERE t.expense_id = e.id) AS tags
    FROM expenses e JOIN categories c ON c.id = e.category_id
"""
_HAS_TAG = "EXISTS (SELECT 1 FROM expense_tags t WHERE t.expense_id = e.id AND t.tag = ?)"


def _to_expense(row: sqlite3.Row) -> Expense:
    return Expense(
        id=row["id"],
        spent_on=date.fromisoformat(row["spent_on"]),
        money=Money(row["amount_minor"], row["currency"]),
        category=row["category"],
        note=row["note"],
        # group_concat() has no defined order.
        tags=tuple(sorted((row["tags"] or "").split())),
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
    tag: str | None = None,
    note_contains: str | None = None,
    limit: int | None = None,
) -> list[Expense]:
    """Matching expenses, oldest first. With a limit, the most recent ones are kept."""
    where: list[str] = []
    params: list[object] = []
    if note_contains is not None:
        needle = fold(" ".join(note_contains.split()))
        if not needle:
            raise SpendwiseError("search text cannot be empty")
        # instr() rather than LIKE, so that % and _ in the search are plain characters.
        where.append("instr(fold(e.note), ?) > 0")
        params.append(needle)
    if month:
        where.append("e.spent_on >= ? AND e.spent_on < ?")
        params.extend(month_range(month))
    if category:
        where.append("c.name = ?")
        params.append(normalize_category(category))
    if currency:
        where.append("e.currency = ?")
        params.append(currency)
    if tag:
        where.append(_HAS_TAG)
        params.append(normalize_tag(tag))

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
    add_tags: Iterable[str] = (),
    remove_tags: Iterable[str] = (),
) -> Expense:
    current = get_expense(conn, expense_id)
    tags_to_add = [normalize_tag(tag) for tag in add_tags]
    tags_to_remove = [normalize_tag(tag) for tag in remove_tags]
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
    _add_tags(conn, expense_id, tags_to_add)
    for tag in tags_to_remove:
        deleted = conn.execute(
            "DELETE FROM expense_tags WHERE expense_id = ? AND tag = ?", (expense_id, tag)
        ).rowcount
        if not deleted:
            # Usually a typo; saying nothing would leave the tag in place unnoticed.
            raise NotFoundError(f"expense {expense_id} has no tag {tag!r}")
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
    conn.execute("UPDATE recurring SET category_id = ? WHERE category_id = ?", (new_id, old_id))
    # Keep the old budget only if the target has none; otherwise the cascade drops it.
    conn.execute(
        "UPDATE OR IGNORE budgets SET category_id = ? WHERE category_id = ?", (new_id, old_id)
    )
    conn.execute("DELETE FROM categories WHERE id = ?", (old_id,))
    return True


def monthly_totals(
    conn: sqlite3.Connection, month: date, *, tag: str | None = None
) -> list[tuple[str, Money]]:
    """Spending per category and currency for one month, summed in SQL."""
    sql = (
        "SELECT c.name, e.currency, SUM(e.amount_minor) AS total"
        " FROM expenses e JOIN categories c ON c.id = e.category_id"
        " WHERE e.spent_on >= ? AND e.spent_on < ?"
    )
    params = list(month_range(month))
    if tag:
        sql += " AND " + _HAS_TAG
        params.append(normalize_tag(tag))
    rows = conn.execute(
        sql + " GROUP BY c.name, e.currency ORDER BY c.name, e.currency", params
    ).fetchall()
    return [(row["name"], Money(row["total"], row["currency"])) for row in rows]
