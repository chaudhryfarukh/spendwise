import threading
from datetime import date

import pytest

from spendwise import db
from spendwise.errors import MoneyError, NotFoundError
from spendwise.expenses import delete_expense, list_expenses, rename_category
from spendwise.money import Money
from spendwise.recurring import (
    Every,
    add_due,
    add_months,
    add_recurring,
    get_recurring,
    list_recurring,
    remove_recurring,
)


def sar(text):
    return Money.parse(text, "SAR")


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        (date(2026, 12, 15), 1, date(2027, 1, 15)),
        (date(2026, 12, 15), 13, date(2028, 1, 15)),
        (date(2027, 1, 31), 1, date(2027, 2, 28)),
        (date(2028, 1, 31), 1, date(2028, 2, 29)),
        (date(2027, 1, 31), 3, date(2027, 4, 30)),
        (date(2027, 1, 31), 0, date(2027, 1, 31)),
    ],
)
def test_add_months(start, months, expected):
    assert add_months(start, months) == expected


def test_month_end_rule_goes_back_to_the_31st_after_february(conn):
    add_recurring(conn, sar("4200"), "rent", "", Every.month, date(2027, 1, 31))
    rule = list_recurring(conn)[0]
    assert [rule.occurrence(n) for n in range(3)] == [
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 31),
    ]


def test_weekly_occurrences(conn):
    add_recurring(conn, sar("25"), "eating out", "Friday lunch", Every.week, date(2026, 12, 4))
    rule = list_recurring(conn)[0]
    assert [rule.occurrence(n) for n in range(3)] == [
        date(2026, 12, 4),
        date(2026, 12, 11),
        date(2026, 12, 18),
    ]


def test_add_due_adds_each_occurrence_once(conn):
    rule_id = add_recurring(conn, sar("199"), "gym", "Fitness Time", Every.month, date(2026, 10, 5))

    assert len(add_due(conn, date(2026, 12, 4))) == 2
    assert len(add_due(conn, date(2026, 12, 5))) == 1  # due today counts
    assert add_due(conn, date(2026, 12, 5)) == []

    expenses = list_expenses(conn)
    assert [e.spent_on for e in expenses] == [
        date(2026, 10, 5),
        date(2026, 11, 5),
        date(2026, 12, 5),
    ]
    assert {(e.category, e.note, e.money) for e in expenses} == {
        ("gym", "Fitness Time", sar("199"))
    }
    assert get_recurring(conn, rule_id).next_on == date(2027, 1, 5)


def test_rule_starting_later_adds_nothing_yet(conn):
    add_recurring(conn, sar("56.99"), "subscriptions", "Netflix", Every.month, date(2027, 1, 14))
    assert add_due(conn, date(2026, 12, 20)) == []


def test_deleted_occurrence_does_not_come_back(conn):
    add_recurring(conn, sar("199"), "gym", "", Every.month, date(2026, 11, 5))
    first, _ = add_due(conn, date(2026, 12, 20))
    delete_expense(conn, first)
    assert add_due(conn, date(2026, 12, 20)) == []
    assert len(list_expenses(conn)) == 1


def test_remove_keeps_added_expenses(conn):
    rule_id = add_recurring(conn, sar("199"), "gym", "", Every.month, date(2026, 11, 5))
    add_due(conn, date(2026, 12, 20))
    assert remove_recurring(conn, rule_id).category == "gym"
    assert add_due(conn, date(2027, 3, 1)) == []
    assert len(list_expenses(conn)) == 2
    with pytest.raises(NotFoundError):
        remove_recurring(conn, rule_id)


def test_amount_must_be_positive(conn):
    with pytest.raises(MoneyError):
        add_recurring(conn, sar("0"), "gym", "", Every.month, date(2026, 11, 5))


def test_merging_categories_moves_rules_too(conn):
    add_recurring(conn, sar("199"), "Gym", "", Every.month, date(2026, 11, 5))
    add_recurring(conn, sar("50"), "fitness", "", Every.month, date(2026, 11, 5))
    assert rename_category(conn, "gym", "fitness") is True
    assert [rule.category for rule in list_recurring(conn)] == ["fitness", "fitness"]


def test_two_processes_adding_due_expenses_at_once_do_not_duplicate(tmp_path):
    path = tmp_path / "spendwise.db"
    with db.open_db(path) as conn:
        add_recurring(conn, sar("25"), "lunch", "", Every.week, date(2026, 10, 2))

    results: list[int] = []

    def worker():
        with db.open_db(path, immediate=True) as conn:
            results.append(len(add_due(conn, date(2026, 12, 20))))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    # 2 Oct to 18 Dec is 12 Fridays; whichever worker ran first added all of them.
    assert sorted(results) == [0, 0, 0, 12]
    with db.open_db(path) as conn:
        assert len(list_expenses(conn)) == 12
