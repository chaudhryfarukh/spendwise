from datetime import date

import pytest

from spendwise.errors import MoneyError, NotFoundError, SpendwiseError
from spendwise.expenses import (
    add_expense,
    delete_expense,
    get_expense,
    list_categories,
    list_expenses,
    month_range,
    monthly_totals,
    normalize_category,
    normalize_tag,
    parse_month,
    rename_category,
    update_expense,
)
from spendwise.money import Money


def sar(text):
    return Money.parse(text, "SAR")


def test_add_and_get(conn):
    expense_id = add_expense(conn, date(2026, 12, 3), sar("45.50"), "Groceries", "Tamimi")
    expense = get_expense(conn, expense_id)
    assert expense.money == Money(4550, "SAR")
    assert expense.category == "groceries"
    assert expense.note == "Tamimi"


def test_add_rejects_zero_and_negative(conn):
    with pytest.raises(MoneyError):
        add_expense(conn, date(2026, 12, 3), sar("0"), "groceries")
    with pytest.raises(MoneyError):
        add_expense(conn, date(2026, 12, 3), sar("-5"), "groceries")


def test_category_names_are_normalised():
    assert normalize_category("  Eating   Out ") == "eating out"
    assert normalize_category("ÉPICERIE") == "épicerie"
    assert normalize_category("مطاعم") == "مطاعم"
    with pytest.raises(SpendwiseError):
        normalize_category("   ")


def test_same_category_regardless_of_case(conn):
    add_expense(conn, date(2026, 12, 1), sar("10"), "Transport")
    add_expense(conn, date(2026, 12, 2), sar("20"), "TRANSPORT ")
    assert list_categories(conn) == [("transport", 2)]


def test_month_range_crosses_the_year():
    assert month_range(date(2026, 12, 15)) == ("2026-12-01", "2027-01-01")
    assert month_range(date(2027, 2, 1)) == ("2027-02-01", "2027-03-01")


def test_parse_month_rejects_other_formats():
    assert parse_month("2026-12") == date(2026, 12, 1)
    for bad in ["12/2026", "2026-13", "december"]:
        with pytest.raises(SpendwiseError):
            parse_month(bad)


def test_list_filters(conn):
    add_expense(conn, date(2026, 11, 30), sar("1"), "rent")
    add_expense(conn, date(2026, 12, 1), sar("2"), "groceries")
    add_expense(conn, date(2026, 12, 31), Money.parse("3", "USD"), "groceries")
    add_expense(conn, date(2027, 1, 1), sar("4"), "groceries")

    december = list_expenses(conn, month=date(2026, 12, 1))
    assert [e.money.minor for e in december] == [200, 300]
    assert len(list_expenses(conn, category="Groceries")) == 3
    assert len(list_expenses(conn, currency="USD")) == 1
    assert list_expenses(conn, category="unknown") == []


def test_list_limit_keeps_most_recent_in_date_order(conn):
    for day in (5, 1, 3):
        add_expense(conn, date(2026, 12, day), sar("1"), "coffee")
    recent = list_expenses(conn, limit=2)
    assert [e.spent_on.day for e in recent] == [3, 5]


def test_update_changes_only_given_fields(conn):
    expense_id = add_expense(conn, date(2026, 12, 3), sar("45"), "groceries", "Tamimi")
    updated = update_expense(conn, expense_id, money=sar("50"), category="eating out")
    assert updated.money == sar("50")
    assert updated.category == "eating out"
    assert updated.note == "Tamimi"
    assert updated.spent_on == date(2026, 12, 3)

    cleared = update_expense(conn, expense_id, note="")
    assert cleared.note == ""


def test_update_and_delete_unknown_id(conn):
    with pytest.raises(NotFoundError):
        update_expense(conn, 42, note="x")
    with pytest.raises(NotFoundError):
        delete_expense(conn, 42)


def test_delete(conn):
    expense_id = add_expense(conn, date(2026, 12, 3), sar("45"), "groceries")
    assert delete_expense(conn, expense_id).id == expense_id
    assert list_expenses(conn) == []


def test_rename_category(conn):
    add_expense(conn, date(2026, 12, 3), sar("45"), "grocery")
    assert rename_category(conn, "grocery", "Groceries") is False
    assert list_categories(conn) == [("groceries", 1)]


def test_rename_onto_existing_category_merges(conn):
    add_expense(conn, date(2026, 12, 3), sar("45"), "grocery")
    add_expense(conn, date(2026, 12, 4), sar("30"), "groceries")
    assert rename_category(conn, "grocery", "groceries") is True
    assert list_categories(conn) == [("groceries", 2)]


def test_rename_unknown_category(conn):
    with pytest.raises(NotFoundError):
        rename_category(conn, "nope", "other")


def test_monthly_totals_per_category_and_currency(conn):
    add_expense(conn, date(2026, 12, 1), sar("10.10"), "groceries")
    add_expense(conn, date(2026, 12, 2), sar("20.20"), "groceries")
    add_expense(conn, date(2026, 12, 2), Money.parse("5", "USD"), "groceries")
    add_expense(conn, date(2026, 11, 2), sar("999"), "groceries")

    assert monthly_totals(conn, date(2026, 12, 1)) == [
        ("groceries", Money(3030, "SAR")),
        ("groceries", Money(500, "USD")),
    ]


def test_tags_are_normalised_and_sorted(conn):
    expense_id = add_expense(
        conn, date(2026, 12, 3), sar("120"), "eating out", tags=["Work", "#trip", "work"]
    )
    assert get_expense(conn, expense_id).tags == ("trip", "work")
    assert normalize_tag(" #رحلة ") == "رحلة"


@pytest.mark.parametrize("bad", ["", "#", "two words", "a,b"])
def test_bad_tags_are_rejected_before_anything_is_saved(conn, bad):
    with pytest.raises(SpendwiseError):
        add_expense(conn, date(2026, 12, 3), sar("10"), "coffee", tags=[bad])
    assert list_expenses(conn) == []


def test_filter_by_tag(conn):
    add_expense(conn, date(2026, 12, 1), sar("100"), "hotel", tags=["trip"])
    add_expense(conn, date(2026, 12, 2), sar("20"), "coffee", tags=["trip", "work"])
    add_expense(conn, date(2026, 12, 3), sar("30"), "coffee")

    assert [e.category for e in list_expenses(conn, tag="TRIP")] == ["hotel", "coffee"]
    assert [e.money for e in list_expenses(conn, tag="work")] == [sar("20")]
    assert list_expenses(conn, tag="nope") == []
    assert monthly_totals(conn, date(2026, 12, 1), tag="work") == [("coffee", sar("20"))]


def test_edit_adds_and_removes_tags(conn):
    expense_id = add_expense(conn, date(2026, 12, 3), sar("45"), "groceries", tags=["home"])
    updated = update_expense(conn, expense_id, add_tags=["guests"], remove_tags=["home"])
    assert updated.tags == ("guests",)
    with pytest.raises(NotFoundError, match="has no tag 'home'"):
        update_expense(conn, expense_id, remove_tags=["home"])


def test_deleting_an_expense_deletes_its_tags(conn):
    expense_id = add_expense(conn, date(2026, 12, 3), sar("45"), "groceries", tags=["home"])
    delete_expense(conn, expense_id)
    assert conn.execute("SELECT COUNT(*) FROM expense_tags").fetchone()[0] == 0


def test_search_notes_ignores_case_in_any_script(conn):
    add_expense(conn, date(2026, 12, 1), sar("27.50"), "transport", "CAREEM RIDE")
    add_expense(conn, date(2026, 12, 2), sar("14"), "coffee", "Café Bateel")
    add_expense(conn, date(2026, 12, 3), sar("46"), "eating out", "مطعم البيك")
    add_expense(conn, date(2026, 12, 4), sar("9"), "coffee", "Barn's")

    def notes(text, **kwargs):
        return [e.note for e in list_expenses(conn, note_contains=text, **kwargs)]

    assert notes("careem") == ["CAREEM RIDE"]
    assert notes("CAFÉ") == ["Café Bateel"]
    assert notes("cafe\u0301") == ["Café Bateel"]  # decomposed é
    assert notes("البيك") == ["مطعم البيك"]
    assert notes("  careem   ride ") == ["CAREEM RIDE"]
    assert notes("careem", month=date(2026, 11, 1)) == []


def test_search_treats_like_wildcards_literally(conn):
    add_expense(conn, date(2026, 12, 1), sar("100"), "shopping", "50% OFF SALE")
    add_expense(conn, date(2026, 12, 2), sar("100"), "shopping", "500 BOOKS")
    add_expense(conn, date(2026, 12, 3), sar("5"), "coffee", "a_b")
    add_expense(conn, date(2026, 12, 3), sar("5"), "coffee", "axb")

    assert [e.note for e in list_expenses(conn, note_contains="50%")] == ["50% OFF SALE"]
    assert [e.note for e in list_expenses(conn, note_contains="a_b")] == ["a_b"]


def test_search_needs_text(conn):
    with pytest.raises(SpendwiseError, match="empty"):
        list_expenses(conn, note_contains="   ")
