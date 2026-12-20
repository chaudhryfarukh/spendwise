from decimal import Decimal

import pytest

from spendwise.errors import MoneyError
from spendwise.money import Money, currency_code, minor_digits


@pytest.mark.parametrize(
    ("text", "minor"),
    [
        ("45", 4500),
        ("45.5", 4550),
        ("45.50", 4550),
        ("0.01", 1),
        ("1,234.56", 123456),
        ("12,345,678.90", 1234567890),
        (" 1 234.56 ", 123456),
        ("+20", 2000),
        ("45.500", 4550),
    ],
)
def test_parse_positive_amounts(text, minor):
    assert Money.parse(text, "SAR") == Money(minor, "SAR")


@pytest.mark.parametrize("text", ["-45.00", "(45.00)", "45.00-", "-45"])
def test_parse_negative_notations(text):
    assert Money.parse(text, "USD") == Money(-4500, "USD")


def test_parse_decimal_comma():
    assert Money.parse("1.234,56", "EUR", decimal_comma=True) == Money(123456, "EUR")
    assert Money.parse("-12,5", "EUR", decimal_comma=True) == Money(-1250, "EUR")


def test_parse_arabic_indic_digits_and_separators():
    assert Money.parse("١٬٢٣٤٫٥٠", "SAR") == Money(123450, "SAR")


@pytest.mark.parametrize("text", ["", "-", "abc", "12.3.4", "1,23.45", "12,50", "1e3", "٫"])
def test_parse_rejects_garbage(text):
    with pytest.raises(MoneyError):
        Money.parse(text, "SAR")


def test_misplaced_thousands_separator_is_an_error_not_a_bigger_number():
    # "12,50" from a decimal-comma bank would otherwise become 1250.00.
    with pytest.raises(MoneyError, match="not an amount"):
        Money.parse("12,50", "SAR")


def test_too_many_decimal_places_is_rejected_not_rounded():
    with pytest.raises(MoneyError, match="SAR has 2 decimal places"):
        Money.parse("10.005", "SAR")


def test_currencies_with_three_and_zero_decimals():
    assert Money.parse("1.250", "KWD") == Money(1250, "KWD")
    assert Money.parse("1,500", "JPY") == Money(1500, "JPY")
    with pytest.raises(MoneyError):
        Money.parse("1.5", "JPY")
    assert minor_digits("OMR") == 3
    assert minor_digits("XYZ") == 2


def test_currency_code_normalises_and_validates():
    assert currency_code(" sar ") == "SAR"
    for bad in ["SA", "SARR", "S4R", "ريال"]:
        with pytest.raises(MoneyError):
            currency_code(bad)


def test_amount_and_format():
    money = Money(123456789, "AED")
    assert money.amount == Decimal("1234567.89")
    assert money.format() == "1,234,567.89"
    assert str(money) == "1,234,567.89 AED"
    assert str(Money(5, "KWD")) == "0.005 KWD"
    assert str(Money(1500, "JPY")) == "1,500 JPY"


def test_from_decimal_uses_bankers_rounding():
    assert Money.from_decimal(Decimal("0.125"), "USD") == Money(12, "USD")
    assert Money.from_decimal(Decimal("0.135"), "USD") == Money(14, "USD")
    assert Money.from_decimal(Decimal("10.4999"), "JPY") == Money(10, "JPY")


def test_add_same_currency_only():
    assert Money(100, "GBP") + Money(250, "GBP") == Money(350, "GBP")
    with pytest.raises(MoneyError, match="cannot add GBP and CAD"):
        Money(100, "GBP") + Money(100, "CAD")


def test_no_float_rounding_errors():
    total = Money(0, "USD")
    for _ in range(10):
        total += Money.parse("0.10", "USD")
    assert total == Money.parse("1.00", "USD")
