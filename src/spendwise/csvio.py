"""CSV import (bank statements, or our own exports) and export."""

from __future__ import annotations

import csv
import hashlib
import sqlite3
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from typing import Any, TextIO

from spendwise.errors import CsvFormatError, SpendwiseError
from spendwise.expenses import Expense, add_expense, normalize_tag
from spendwise.money import Money, currency_code


@dataclass(frozen=True)
class CsvFormat:
    """Which header column holds each field, and how values are written."""

    date: str
    date_format: str = "%Y-%m-%d"
    # Either one signed `amount` column, or a `debit` column for money going out.
    amount: str | None = None
    debit: str | None = None
    description: str | None = None
    category: str | None = None
    currency: str | None = None
    # Space-separated tags. Optional even when named: exports from spendwise 0.1
    # have no tags column and should still import.
    tags: str | None = None
    # Most banks show spending as negative numbers in a signed column.
    expenses_negative: bool = True
    decimal_comma: bool = False
    delimiter: str = ","
    # Lines before the header row, e.g. account number and statement period.
    skip_lines: int = 0

    def __post_init__(self) -> None:
        if (self.amount is None) == (self.debit is None):
            raise CsvFormatError("a CSV format needs exactly one of 'amount' or 'debit'")
        if len(self.delimiter) != 1:
            raise CsvFormatError(f"delimiter must be one character, got {self.delimiter!r}")

    @property
    def columns(self) -> list[str]:
        """The header names this format reads."""
        named = [self.date, self.amount, self.debit, self.description, self.category, self.currency]
        return [column for column in named if column]


FORMATS = {
    # What `spendwise export` writes.
    "spendwise": CsvFormat(
        date="date",
        amount="amount",
        currency="currency",
        category="category",
        description="note",
        tags="tags",
        expenses_negative=False,
    ),
    # One signed amount column and day-first dates, as many UK and Gulf banks export.
    "signed": CsvFormat(
        date="Date", amount="Amount", description="Description", date_format="%d/%m/%Y"
    ),
    # Separate Debit and Credit columns; only debits are expenses.
    "debit-credit": CsvFormat(
        date="Date", debit="Debit", description="Description", date_format="%d/%m/%Y"
    ),
}


def get_format(name: str, custom: dict[str, dict[str, Any]]) -> CsvFormat:
    """A built-in format, or one defined under [import_formats.NAME] in config.toml."""
    if name not in custom:
        if name in FORMATS:
            return FORMATS[name]
        choices = ", ".join(sorted({*FORMATS, *custom}))
        raise CsvFormatError(f"unknown format {name!r}; choose one of: {choices}")

    table = custom[name]
    defaults = {f.name: f.default for f in fields(CsvFormat)}
    for key, value in table.items():
        if key not in defaults:
            raise CsvFormatError(f"import format {name!r}: unknown key {key!r}")
        default = defaults[key]
        expected = type(default) if isinstance(default, bool | int) else str
        if type(value) is not expected:
            raise CsvFormatError(
                f"import format {name!r}: {key} should be {expected.__name__}, got {value!r}"
            )
    try:
        return CsvFormat(**table)
    except TypeError:
        raise CsvFormatError(f"import format {name!r}: 'date' column is required") from None


def all_formats(custom: dict[str, dict[str, Any]]) -> dict[str, CsvFormat]:
    return {name: get_format(name, custom) for name in {*FORMATS, *custom}}


def _clean_header(names: list[str]) -> list[str]:
    # Strip stray spaces and a byte order mark the file was not decoded with.
    return [name.replace("\ufeff", "").strip() for name in names]


def detect_format(lines: list[str], formats: dict[str, CsvFormat]) -> str:
    """The name of the one format whose columns are all in the file's header row.

    Each format looks for its header after its own skip_lines. Column names are
    matched exactly, so the date format, which a header cannot reveal, comes from
    a format someone wrote for that bank. Several matches are an error, not a guess.
    """
    matches = []
    for name, fmt in formats.items():
        if fmt.skip_lines >= len(lines):
            continue
        header = next(csv.reader([lines[fmt.skip_lines]], delimiter=fmt.delimiter), [])
        if set(fmt.columns) <= set(_clean_header(header)):
            matches.append(name)
    if len(matches) > 1:
        raise CsvFormatError(
            f"the header fits more than one format ({', '.join(sorted(matches))});"
            " choose one with --format"
        )
    if not matches:
        raise CsvFormatError(
            "could not tell the format from the header; choose one with --format,"
            " or describe it under [import_formats] in config.toml"
        )
    return matches[0]


@dataclass(frozen=True)
class ImportRow:
    line: int
    spent_on: date
    money: Money
    category: str
    note: str
    tags: tuple[str, ...] = ()


@dataclass
class ParseResult:
    rows: list[ImportRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # Money coming in (salary, refunds) and zero-value rows.
    skipped: int = 0


def _category_from_rules(note: str, rules: dict[str, str]) -> str | None:
    folded = note.casefold()
    for needle, category in rules.items():
        if needle in folded:
            return category
    return None


def _parse_record(
    record: dict[str | Any, Any],
    line: int,
    fmt: CsvFormat,
    currency: str,
    default_category: str,
    rules: dict[str, str],
) -> ImportRow | None:
    def value(column: str | None) -> str:
        # Short rows give None for the missing columns.
        return (record.get(column) or "").strip() if column else ""

    raw_date = value(fmt.date)
    try:
        spent_on = datetime.strptime(raw_date, fmt.date_format).date()
    except ValueError:
        raise CsvFormatError(f"date {raw_date!r} does not match {fmt.date_format}") from None

    code = currency_code(value(fmt.currency)) if fmt.currency else currency
    if fmt.debit:
        raw_amount = value(fmt.debit)
        if not raw_amount:
            return None
        money = abs(Money.parse(raw_amount, code, decimal_comma=fmt.decimal_comma))
    else:
        money = Money.parse(value(fmt.amount), code, decimal_comma=fmt.decimal_comma)
        if fmt.expenses_negative:
            money = -money
    if money.minor <= 0:
        return None

    note = " ".join(value(fmt.description).split())
    category = value(fmt.category) or _category_from_rules(note, rules) or default_category
    tags = tuple(normalize_tag(tag) for tag in value(fmt.tags).split())
    return ImportRow(line, spent_on, money, category, note, tags)


def parse_csv(
    stream: TextIO,
    fmt: CsvFormat,
    *,
    currency: str,
    default_category: str = "uncategorised",
    rules: dict[str, str] | None = None,
) -> ParseResult:
    """Read every row, collecting errors with line numbers instead of stopping at the first."""
    for _ in range(fmt.skip_lines):
        stream.readline()
    reader = csv.DictReader(stream, delimiter=fmt.delimiter)
    header = _clean_header(list(reader.fieldnames or []))
    reader.fieldnames = header
    for column in fmt.columns:
        if column not in header:
            found = ", ".join(header) or "nothing"
            raise CsvFormatError(f"column {column!r} not found; the header has: {found}")

    result = ParseResult()
    for record in reader:
        line = reader.line_num + fmt.skip_lines
        if not any((record.get(column) or "").strip() for column in header):
            continue
        # DictReader puts surplus cells under the None key. Trailing empty cells are
        # harmless, but "-12,50" unquoted in a comma file would otherwise import as 12.
        surplus = record.get(None) or []
        if any(cell.strip() for cell in surplus):
            cells = len(header) + len(surplus)
            result.errors.append(f"line {line}: {cells} cells but the header has {len(header)}")
            continue
        try:
            row = _parse_record(record, line, fmt, currency, default_category, rules or {})
        except SpendwiseError as exc:
            result.errors.append(f"line {line}: {exc}")
            continue
        if row is None:
            result.skipped += 1
        else:
            result.rows.append(row)
    return result


def import_rows(conn: sqlite3.Connection, rows: Iterable[ImportRow]) -> tuple[int, int]:
    """Insert rows that were not imported before. Returns (added, already_imported)."""
    seen: Counter[str] = Counter()
    added = duplicates = 0
    for row in rows:
        identity = f"{row.spent_on}|{row.money.minor}|{row.money.currency}|{row.note.casefold()}"
        # Two identical rows in one statement (two coffees on the same day) are both
        # real, so the occurrence count is part of the key.
        key = hashlib.sha256(f"{identity}|{seen[identity]}".encode()).hexdigest()
        seen[identity] += 1
        if conn.execute("SELECT 1 FROM expenses WHERE import_key = ?", (key,)).fetchone():
            duplicates += 1
            continue
        add_expense(
            conn, row.spent_on, row.money, row.category, row.note, tags=row.tags, import_key=key
        )
        added += 1
    return added, duplicates


EXPORT_COLUMNS = ["date", "amount", "currency", "category", "note", "tags"]


def write_csv(stream: TextIO, expenses: Iterable[Expense]) -> int:
    writer = csv.writer(stream)
    writer.writerow(EXPORT_COLUMNS)
    count = 0
    for expense in expenses:
        writer.writerow(
            [
                expense.spent_on.isoformat(),
                f"{expense.money.amount:f}",
                expense.money.currency,
                expense.category,
                expense.note,
                " ".join(expense.tags),
            ]
        )
        count += 1
    return count
