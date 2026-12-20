import io
from datetime import date
from pathlib import Path

import pytest

from spendwise.csvio import (
    FORMATS,
    CsvFormat,
    all_formats,
    detect_format,
    get_format,
    import_rows,
    parse_csv,
    write_csv,
)
from spendwise.errors import CsvFormatError
from spendwise.expenses import add_expense, list_expenses
from spendwise.money import Money

SIGNED = FORMATS["signed"]


def parse(text, fmt=SIGNED, **kwargs):
    kwargs.setdefault("currency", "SAR")
    return parse_csv(io.StringIO(text), fmt, **kwargs)


def test_signed_statement_with_thousands_separators_and_day_first_dates():
    result = parse(
        "Date,Description,Amount\n"
        '31/12/2026,RENT,"-4,200.00"\n'
        "01/02/2026,COFFEE,-18.5\n"
        '15/12/2026,SALARY,"18,500.00"\n'
    )
    assert result.errors == []
    assert result.skipped == 1
    assert [(r.spent_on, r.money, r.note) for r in result.rows] == [
        (date(2026, 12, 31), Money(420000, "SAR"), "RENT"),
        (date(2026, 2, 1), Money(1850, "SAR"), "COFFEE"),  # 1 February, not 2 January
    ]


def test_debit_credit_columns():
    fmt = FORMATS["debit-credit"]
    result = parse(
        "Date,Description,Debit,Credit\n"
        '01/12/2026,RENT,"4,200.00",\n'
        "02/12/2026,SALARY,,18500.00\n"
        "03/12/2026,FEE,-15.00,\n"
        "04/12/2026,NOTHING,0.00,0.00\n",
        fmt,
    )
    assert [r.money.minor for r in result.rows] == [420000, 1500]
    assert result.skipped == 2


def test_errors_carry_line_numbers_and_do_not_stop_parsing():
    result = parse(
        "Date,Description,Amount\n"
        "31/13/2026,BAD MONTH,-10\n"
        "2026-12-01,ISO DATE,-10\n"
        "01/12/2026,BAD AMOUNT,-12,50\n"
        "01/12/2026,OK,-10.005\n"
        "02/12/2026,FINE,-10\n"
        "Closing balance,,\n"
    )
    assert [r.note for r in result.rows] == ["FINE"]
    assert result.errors == [
        "line 2: date '31/13/2026' does not match %d/%m/%Y",
        "line 3: date '2026-12-01' does not match %d/%m/%Y",
        "line 4: 4 cells but the header has 3",  # an unquoted decimal comma
        "line 5: SAR has 2 decimal places, got '-10.005'",
        "line 7: date 'Closing balance' does not match %d/%m/%Y",
    ]


def test_extra_and_missing_cells():
    lines = [
        "Date,Description,Amount",
        "01/12/2026,TRAILING EMPTY CELLS,-10,,",
        "01/12/2026,TOO MANY,-10,extra",
        "02/12/2026,TOO FEW",
        ",,",
        "",
    ]
    result = parse("\n".join(lines) + "\n")
    assert [r.note for r in result.rows] == ["TRAILING EMPTY CELLS"]
    assert result.errors == [
        "line 3: 4 cells but the header has 3",
        "line 4: not an amount: ''",
    ]


def test_missing_column_lists_the_header():
    with pytest.raises(
        CsvFormatError, match="column 'Amount' not found; the header has: Date, Memo"
    ):
        parse("Date,Memo\n01/12/2026,x\n")
    with pytest.raises(CsvFormatError, match="has: nothing"):
        parse("")


def test_header_with_spaces_and_bom():
    result = parse("\ufeff Date , Description , Amount \n01/12/2026,X,-1\n")
    assert len(result.rows) == 1


def test_preamble_decimal_comma_and_semicolons():
    fmt = CsvFormat(
        date="Transaction Date",
        date_format="%d/%m/%Y",
        debit="Debit",
        description="Narrative",
        delimiter=";",
        decimal_comma=True,
        skip_lines=2,
    )
    result = parse(
        "Account;SA00 1234\n"
        "\n"
        "Transaction Date;Narrative;Debit;Credit\n"
        "01/12/2026;RENT;4.200,00;\n"
        "02/12/2026;BAD;12.50;\n",
        fmt,
    )
    assert [r.money for r in result.rows] == [Money(420000, "SAR")]
    assert result.rows[0].line == 4
    assert result.errors == ["line 5: not an amount: '12.50'"]


def test_currency_and_category_columns_win_over_defaults():
    result = parse(
        "date,amount,currency,category,note\n"
        "2026-12-01,12.50,usd,Coffee,Starbucks\n"
        "2026-12-02,1.250,KWD,,Carrefour Avenues\n",
        FORMATS["spendwise"],
        rules={"carrefour": "groceries"},
    )
    assert [(r.money, r.category) for r in result.rows] == [
        (Money(1250, "USD"), "Coffee"),
        (Money(1250, "KWD"), "groceries"),
    ]


def test_category_rules_and_default():
    result = parse(
        "Date,Description,Amount\n"
        "01/12/2026,  CAREEM   RIDE  ,-27.50\n"
        "02/12/2026,مطعم البيك,-46\n"
        "03/12/2026,SOMETHING ELSE,-5\n",
        rules={"careem": "transport", "البيك": "eating out"},
        default_category="misc",
    )
    assert [(r.note, r.category) for r in result.rows] == [
        ("CAREEM RIDE", "transport"),
        ("مطعم البيك", "eating out"),
        ("SOMETHING ELSE", "misc"),
    ]


def test_reimporting_the_same_rows_adds_nothing(conn):
    text = "Date,Description,Amount\n01/12/2026,COFFEE,-12\n01/12/2026,COFFEE,-12\n"
    assert import_rows(conn, parse(text).rows) == (2, 0)  # two real coffees
    assert import_rows(conn, parse(text).rows) == (0, 2)

    # A later statement that overlaps the first one adds only the new row.
    longer = text + "02/12/2026,COFFEE,-12\n"
    assert import_rows(conn, parse(longer).rows) == (1, 2)
    assert len(list_expenses(conn)) == 3


def test_export_then_import_round_trip(conn):
    source = parse(
        "Date,Description,Amount\n"
        '01/12/2026,"Comma, inside",-1\n'
        '02/12/2026,"Quote ""inside""",-2.5\n'
        "03/12/2026,مطعم البيك,-46\n",
        default_category="general",
    )
    import_rows(conn, source.rows)
    exported = io.StringIO()
    assert write_csv(exported, list_expenses(conn)) == 3

    again = parse(exported.getvalue(), FORMATS["spendwise"])
    assert again.errors == []
    assert [(r.spent_on, r.money, r.category, r.note) for r in again.rows] == [
        (r.spent_on, r.money, "general", r.note) for r in source.rows
    ]


def test_tags_survive_export_and_import(conn):
    add_expense(conn, date(2026, 12, 17), Money.parse("380", "SAR"), "hotel", tags=["work", "رحلة"])
    add_expense(conn, date(2026, 12, 18), Money.parse("40", "SAR"), "transport")
    exported = io.StringIO()
    write_csv(exported, list_expenses(conn))
    assert exported.getvalue().splitlines()[1] == "2026-12-17,380.00,SAR,hotel,,work رحلة"

    again = parse(exported.getvalue(), FORMATS["spendwise"])
    assert [r.tags for r in again.rows] == [("work", "رحلة"), ()]


def test_exports_from_before_tags_still_import():
    result = parse(
        "date,amount,currency,category,note\n2026-12-03,45.50,SAR,groceries,Tamimi\n",
        FORMATS["spendwise"],
    )
    assert result.errors == []
    assert result.rows[0].tags == ()


def test_bad_tag_in_csv_is_a_row_error():
    result = parse(
        'date,amount,currency,category,note,tags\n2026-12-03,1,SAR,x,,"a,b"\n',
        FORMATS["spendwise"],
    )
    assert result.errors == ["line 2: a tag is one word without spaces or commas, got 'a,b'"]


def test_custom_format_from_config():
    custom = {"mybank": {"date": "Posted", "amount": "Value", "skip_lines": 1}}
    fmt = get_format("mybank", custom)
    assert (fmt.date, fmt.amount, fmt.skip_lines) == ("Posted", "Value", 1)
    assert get_format("signed", custom) is SIGNED


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ({"date": "D", "amount": "A", "colour": "red"}, "unknown key 'colour'"),
        ({"date": "D", "amount": "A", "skip_lines": "2"}, "skip_lines should be int"),
        ({"date": "D", "amount": "A", "decimal_comma": 1}, "decimal_comma should be bool"),
        ({"date": "D", "amount": "A", "debit": "B"}, "exactly one of"),
        ({"date": "D"}, "exactly one of"),
        ({"date": "D", "amount": "A", "delimiter": "; "}, "delimiter must be one character"),
        ({"date": "D", "amount": "A", "delimiter": ""}, "delimiter must be one character"),
        ({"amount": "A"}, "'date' column is required"),
    ],
)
def test_invalid_custom_formats(table, message):
    with pytest.raises(CsvFormatError, match=message):
        get_format("mybank", {"mybank": table})


def test_unknown_format_lists_choices():
    with pytest.raises(CsvFormatError, match="debit-credit, mybank, signed, spendwise"):
        get_format("nope", {"mybank": {}})


MYCARD = {
    "date": "Transaction Date",
    "date_format": "%d/%m/%Y",
    "debit": "Debit",
    "description": "Narrative",
    "delimiter": ";",
    "skip_lines": 3,
}
EXAMPLES = Path(__file__).parent.parent / "examples"


def first_lines(path):
    return path.read_text(encoding="utf-8").splitlines()[:10]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("date,amount,currency,category,note", "spendwise"),
        ("Date,Description,Amount,Balance", "signed"),
        ("\ufeff Date , Description , Debit , Credit ", "debit-credit"),
    ],
)
def test_detect_built_in_formats(header, expected):
    assert detect_format([header, "01/12/2026,X,1,2"], all_formats({})) == expected


def test_detect_custom_format_after_preamble_lines():
    formats = all_formats({"mycard": MYCARD})
    assert detect_format(first_lines(EXAMPLES / "statement-custom.csv"), formats) == "mycard"
    assert detect_format(first_lines(EXAMPLES / "statement-signed.csv"), formats) == "signed"


def test_detect_refuses_to_guess():
    # Same columns as "signed" but month-first dates: only the user can say which.
    us_bank = {"date": "Date", "amount": "Amount", "description": "Description"}
    us_bank["date_format"] = "%m/%d/%Y"
    with pytest.raises(CsvFormatError, match=r"more than one format \(signed, usbank\)"):
        detect_format(["Date,Description,Amount"], all_formats({"usbank": us_bank}))
    with pytest.raises(CsvFormatError, match="could not tell the format"):
        detect_format(["Posted,Details,Value"], all_formats({}))
    with pytest.raises(CsvFormatError, match="could not tell the format"):
        detect_format([], all_formats({"mycard": MYCARD}))
