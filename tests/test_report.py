from datetime import date
from decimal import Decimal

from spendwise.expenses import add_expense, previous_month
from spendwise.money import Money
from spendwise.rates import Rates
from spendwise.report import bar, compare, monthly_report

RATES = Rates("USD", date(2026, 12, 1), {"SAR": Decimal("3.75"), "AED": Decimal("3.6725")})


def test_report_converts_and_sorts_largest_first(conn):
    add_expense(conn, date(2026, 12, 1), Money.parse("4200", "SAR"), "rent")
    add_expense(conn, date(2026, 12, 3), Money.parse("80", "USD"), "transport")
    add_expense(conn, date(2026, 12, 4), Money.parse("50", "SAR"), "transport")
    add_expense(conn, date(2026, 12, 5), Money.parse("300", "SAR"), "groceries")
    add_expense(conn, date(2027, 1, 1), Money.parse("1", "SAR"), "groceries")

    report = monthly_report(conn, date(2026, 12, 18), "SAR", RATES)
    assert report.month == date(2026, 12, 1)
    assert report.lines == [
        ("rent", Money.parse("4200", "SAR")),
        ("transport", Money.parse("350", "SAR")),
        ("groceries", Money.parse("300", "SAR")),
    ]
    assert report.total == Money.parse("4850", "SAR")
    assert report.converted_from == ["USD"]


def test_each_currency_is_rounded_once_per_category(conn):
    # 0.01 USD is 0.0375 SAR. Converting each expense would round three times
    # (0.04 * 3 = 0.12); converting the 0.03 USD total rounds once (0.1125 -> 0.11).
    for _ in range(3):
        add_expense(conn, date(2026, 12, 1), Money.parse("0.01", "USD"), "snacks")

    report = monthly_report(conn, date(2026, 12, 1), "SAR", RATES)
    assert report.lines == [("snacks", Money.parse("0.11", "SAR"))]


def test_ties_are_sorted_by_name(conn):
    add_expense(conn, date(2026, 12, 1), Money.parse("10", "SAR"), "b")
    add_expense(conn, date(2026, 12, 1), Money.parse("10", "SAR"), "a")
    report = monthly_report(conn, date(2026, 12, 1), "SAR", RATES)
    assert [name for name, _ in report.lines] == ["a", "b"]


def test_shares(conn):
    add_expense(conn, date(2026, 12, 1), Money.parse("75", "SAR"), "rent")
    add_expense(conn, date(2026, 12, 1), Money.parse("25", "SAR"), "food")
    report = monthly_report(conn, date(2026, 12, 1), "SAR", RATES)
    assert [report.share(money) for _, money in report.lines] == [Decimal("0.75"), Decimal("0.25")]


def test_empty_month(conn):
    report = monthly_report(conn, date(2026, 12, 1), "SAR", RATES)
    assert report.lines == []
    assert report.total == Money(0, "SAR")
    assert report.share(Money(0, "SAR")) == 0


def test_bar_scales_to_largest():
    assert bar(100, 100, width=10) == "\u2588" * 10
    assert bar(50, 100, width=10) == "\u2588" * 5
    assert bar(1, 1000, width=10) == "\u2588"  # tiny but not invisible
    assert bar(0, 100) == ""
    assert bar(5, 0) == ""


def test_report_for_one_tag(conn):
    add_expense(conn, date(2026, 12, 1), Money.parse("900", "SAR"), "hotel", tags=["trip"])
    add_expense(conn, date(2026, 12, 2), Money.parse("10", "USD"), "coffee", tags=["trip"])
    add_expense(conn, date(2026, 12, 3), Money.parse("4200", "SAR"), "rent")

    report = monthly_report(conn, date(2026, 12, 1), "SAR", RATES, tag="trip")
    assert report.lines == [("hotel", Money.parse("900", "SAR")), ("coffee", Money(3750, "SAR"))]


def test_compare_with_previous_month(conn):
    add_expense(conn, date(2026, 11, 1), Money.parse("4200", "SAR"), "rent")
    add_expense(conn, date(2026, 11, 9), Money.parse("400", "SAR"), "groceries")
    add_expense(conn, date(2026, 11, 20), Money.parse("150", "SAR"), "gifts")
    add_expense(conn, date(2026, 12, 1), Money.parse("4200", "SAR"), "rent")
    add_expense(conn, date(2026, 12, 9), Money.parse("500", "SAR"), "groceries")
    add_expense(conn, date(2026, 12, 10), Money.parse("20", "USD"), "coffee")

    december = monthly_report(conn, date(2026, 12, 1), "SAR", RATES)
    november = monthly_report(conn, previous_month(december.month), "SAR", RATES)
    changes = {c.category: c for c in compare(december, november)}

    assert list(changes) == ["rent", "groceries", "coffee", "gifts"]
    assert changes["rent"].change == Money(0, "SAR")
    assert changes["groceries"].change == Money.parse("100", "SAR")
    assert changes["groceries"].ratio == Decimal("0.25")
    assert changes["coffee"].previous == Money(0, "SAR")
    assert changes["coffee"].ratio is None
    assert changes["gifts"].change == Money.parse("-150", "SAR")
    assert changes["gifts"].ratio == -1


def test_previous_month_crosses_the_year():
    assert previous_month(date(2027, 1, 15)) == date(2026, 12, 1)
    assert previous_month(date(2026, 3, 31)) == date(2026, 2, 1)
