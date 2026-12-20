"""SQLite connection and a minimal migrations table.

Each migration runs once, in order, and is recorded in schema_migrations.
Never edit a migration that has shipped; add a new one instead.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS = [
    """
    CREATE TABLE categories (
        id   INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE
    );
    CREATE TABLE expenses (
        id           INTEGER PRIMARY KEY,
        spent_on     TEXT NOT NULL,
        amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
        currency     TEXT NOT NULL CHECK (length(currency) = 3),
        category_id  INTEGER NOT NULL REFERENCES categories (id),
        note         TEXT NOT NULL DEFAULT '',
        created_at   TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX idx_expenses_spent_on ON expenses (spent_on);
    """,
    """
    CREATE TABLE budgets (
        category_id  INTEGER PRIMARY KEY REFERENCES categories (id) ON DELETE CASCADE,
        amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
        currency     TEXT NOT NULL CHECK (length(currency) = 3)
    );
    """,
    """
    ALTER TABLE expenses ADD COLUMN import_key TEXT;
    CREATE UNIQUE INDEX idx_expenses_import_key ON expenses (import_key)
        WHERE import_key IS NOT NULL;
    """,
    """
    CREATE TABLE expense_tags (
        expense_id INTEGER NOT NULL REFERENCES expenses (id) ON DELETE CASCADE,
        tag        TEXT NOT NULL,
        PRIMARY KEY (expense_id, tag)
    );
    CREATE INDEX idx_expense_tags_tag ON expense_tags (tag);
    """,
    """
    CREATE TABLE recurring (
        id           INTEGER PRIMARY KEY,
        amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
        currency     TEXT NOT NULL CHECK (length(currency) = 3),
        category_id  INTEGER NOT NULL REFERENCES categories (id),
        note         TEXT NOT NULL DEFAULT '',
        every        TEXT NOT NULL CHECK (every IN ('week', 'month')),
        start_on     TEXT NOT NULL,
        -- How many expenses this rule has added so far.
        added        INTEGER NOT NULL DEFAULT 0 CHECK (added >= 0)
    );
    """,
]


def schema_version(conn: sqlite3.Connection) -> int:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    return conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]


def migrate(conn: sqlite3.Connection, migrations: list[str] = MIGRATIONS) -> int:
    """Apply pending migrations and return how many ran."""
    current = schema_version(conn)
    conn.commit()
    applied = 0
    for version, sql in enumerate(migrations, start=1):
        if version <= current:
            continue
        # executescript() commits any open transaction and then runs in autocommit
        # mode, so the BEGIN/COMMIT has to live inside the script itself.
        script = (
            f"BEGIN;\n{sql}\n"
            f"INSERT INTO schema_migrations VALUES ({version}, datetime('now'));\n"
            "COMMIT;"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error:
            conn.rollback()
            raise
        applied += 1
    return applied


def fold(text: str) -> str:
    """Text prepared for case-insensitive matching.

    SQLite's lower() and LIKE only fold ASCII, so "CAFÉ" would not match "café".
    NFKC also maps Arabic presentation forms and full-width letters, which turn up
    in text copied from PDFs, onto the ordinary characters.
    """
    return unicodedata.normalize("NFKC", text).casefold()


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.create_function("fold", 1, fold, deterministic=True)
    migrate(conn)
    return conn


@contextmanager
def open_db(path: Path | str, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
    """One connection, one transaction: committed if the block succeeds, rolled back if not.

    With immediate=True the write lock is taken up front, before anything is read,
    so a second process doing the same thing waits instead of acting on stale data.
    """
    conn = connect(path)
    try:
        with conn:
            if immediate:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
    finally:
        conn.close()
