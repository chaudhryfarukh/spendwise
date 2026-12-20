"""Money stored as an integer number of minor units (halalas, fils, cents, pence)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

from spendwise.errors import MoneyError

# ISO 4217 minor units for the currencies that do not use two decimal places.
# Everything else is assumed to have two, which covers SAR, AED, USD, GBP, CAD, EUR.
_MINOR_DIGITS = {
    "BHD": 3,
    "IQD": 3,
    "JOD": 3,
    "KWD": 3,
    "LYD": 3,
    "OMR": 3,
    "TND": 3,
    "CLP": 0,
    "ISK": 0,
    "JPY": 0,
    "KRW": 0,
    "UGX": 0,
    "VND": 0,
}

_CODE = re.compile(r"[A-Z]{3}")
_AMOUNT = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?", re.ASCII)
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def currency_code(text: str) -> str:
    code = text.strip().upper()
    if not _CODE.fullmatch(code):
        raise MoneyError(f"not a currency code: {text!r} (expected three letters, like SAR)")
    return code


def minor_digits(currency: str) -> int:
    return _MINOR_DIGITS.get(currency, 2)


@dataclass(frozen=True)
class Money:
    minor: int
    currency: str

    @classmethod
    def parse(cls, text: str, currency: str, *, decimal_comma: bool = False) -> Money:
        """Parse an amount as people and banks write it: "1,234.50", "(45.00)", "45.00-".

        Rejects more decimal places than the currency has instead of rounding,
        because a silently rounded import is worse than a loud one.
        """
        currency = currency_code(currency)
        cleaned = re.sub(r"\s", "", text.translate(_ARABIC_DIGITS))
        decimal_sep, group_sep = (",", ".") if decimal_comma else (".", ",")
        # U+066B and U+066C are the Arabic decimal and thousands separators.
        cleaned = cleaned.replace("\u066b", decimal_sep).replace("\u066c", group_sep)

        negative = False
        if cleaned.startswith("(") and cleaned.endswith(")"):
            negative, cleaned = True, cleaned[1:-1]
        if cleaned.endswith("-"):
            negative, cleaned = True, cleaned[:-1]
        elif cleaned.startswith("-"):
            negative, cleaned = True, cleaned[1:]
        elif cleaned.startswith("+"):
            cleaned = cleaned[1:]

        if decimal_comma:
            cleaned = cleaned.translate(str.maketrans(",.", ".,"))

        match = _AMOUNT.fullmatch(cleaned)
        if not match:
            raise MoneyError(f"not an amount: {text!r}")
        whole, fraction = match.group(1).replace(",", ""), (match.group(2) or "").rstrip("0")

        digits = minor_digits(currency)
        if len(fraction) > digits:
            raise MoneyError(f"{currency} has {digits} decimal places, got {text!r}")
        minor = int(whole) * 10**digits + int(fraction.ljust(digits, "0") or 0)
        return cls(-minor if negative else minor, currency)

    @classmethod
    def from_decimal(cls, amount: Decimal, currency: str) -> Money:
        # Banker's rounding, so converting many small amounts does not drift upwards.
        scaled = amount.scaleb(minor_digits(currency)).quantize(Decimal(1), ROUND_HALF_EVEN)
        return cls(int(scaled), currency)

    @property
    def amount(self) -> Decimal:
        return Decimal(self.minor).scaleb(-minor_digits(self.currency))

    def __add__(self, other: Money) -> Money:
        if other.currency != self.currency:
            raise MoneyError(f"cannot add {self.currency} and {other.currency}")
        return Money(self.minor + other.minor, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.minor, self.currency)

    def __abs__(self) -> Money:
        return Money(abs(self.minor), self.currency)

    def format(self) -> str:
        """The amount with thousands separators, without the currency: "1,234.50"."""
        return f"{self.amount:,.{minor_digits(self.currency)}f}"

    def __str__(self) -> str:
        return f"{self.format()} {self.currency}"
