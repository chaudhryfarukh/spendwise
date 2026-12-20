import sqlite3

import pytest

from spendwise import db


def tables(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row[0] for row in rows}


def test_connect_creates_schema(tmp_path):
    conn = db.connect(tmp_path / "nested" / "spendwise.db")
    expected = {"categories", "expenses", "budgets", "expense_tags", "schema_migrations"}
    assert expected <= tables(conn)
    assert db.schema_version(conn) == len(db.MIGRATIONS)


def test_migrate_is_idempotent(tmp_path):
    path = tmp_path / "spendwise.db"
    db.connect(path).close()
    conn = db.connect(path)
    assert db.migrate(conn) == 0
    count = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert count == len(db.MIGRATIONS)


def test_only_new_migrations_run_on_an_existing_database(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    db.migrate(conn)
    newer = [*db.MIGRATIONS, "CREATE TABLE added_later (id INTEGER PRIMARY KEY);"]

    assert db.migrate(conn, newer) == 1
    assert "added_later" in tables(conn)
    assert db.schema_version(conn) == len(newer)


def test_failed_migration_rolls_back_completely(tmp_path):
    conn = sqlite3.connect(tmp_path / "broken.db")
    broken = [
        *db.MIGRATIONS,
        "CREATE TABLE half_done (id INTEGER); INSERT INTO no_such_table VALUES (1);",
    ]
    with pytest.raises(sqlite3.OperationalError):
        db.migrate(conn, broken)

    assert "half_done" not in tables(conn)
    assert db.schema_version(conn) == len(db.MIGRATIONS)


def test_open_db_rolls_back_on_error(tmp_path):
    path = tmp_path / "spendwise.db"
    with pytest.raises(RuntimeError), db.open_db(path) as conn:
        conn.execute("INSERT INTO categories (name) VALUES ('rent')")
        raise RuntimeError("boom")

    with db.open_db(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0


def test_foreign_keys_are_enforced(tmp_path):
    conn = db.connect(tmp_path / "spendwise.db")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO expenses (spent_on, amount_minor, currency, category_id)"
            " VALUES ('2026-12-01', 100, 'SAR', 999)"
        )


def test_v01_database_upgrades_in_place(tmp_path):
    from spendwise.expenses import list_expenses

    path = tmp_path / "spendwise.db"
    old = sqlite3.connect(path)
    db.migrate(old, db.MIGRATIONS[:3])
    old.execute("INSERT INTO categories (name) VALUES ('rent')")
    old.execute(
        "INSERT INTO expenses (spent_on, amount_minor, currency, category_id)"
        " VALUES ('2026-12-01', 420000, 'SAR', 1)"
    )
    old.commit()
    old.close()

    conn = db.connect(path)
    [expense] = list_expenses(conn)
    assert expense.category == "rent"
    assert expense.tags == ()


def test_fold_matches_beyond_ascii():
    assert db.fold("ÉPICERIE") == db.fold("épicerie")
    assert db.fold("STRASSE") == db.fold("Straße")
    # U+FEFB is the lam-alef ligature as it comes out of some PDF statements.
    assert db.fold("\ufefb") == "\u0644\u0627"
