import json
from datetime import date
from decimal import Decimal
from importlib.metadata import version

import pytest
from typer.testing import CliRunner

from spendwise import __version__
from spendwise import rates as rates_module
from spendwise.cli import app
from spendwise.rates import Rates

RATES_TOML = """\
base = "USD"
as_of = 2026-12-01
source = "test"

[rates]
SAR = 3.75
AED = 3.6725
GBP = 0.75
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SPENDWISE_HOME", str(tmp_path))
    monkeypatch.delenv("SPENDWISE_DB", raising=False)
    monkeypatch.delenv("SPENDWISE_BASE_CURRENCY", raising=False)
    monkeypatch.setenv("COLUMNS", "120")
    (tmp_path / "config.toml").write_text('base_currency = "SAR"\n')
    (tmp_path / "rates.toml").write_text(RATES_TOML)
    return tmp_path


def run(*args, input=None, expect=0):
    result = CliRunner().invoke(app, [str(a) for a in args], input=input)
    assert result.exit_code == expect, result.output
    return result


def test_add_defaults_to_base_currency(home):
    result = run("add", "45.50", "Groceries", "--date", "2026-12-03", "--note", "Tamimi")
    assert "Added #1 2026-12-03 45.50 SAR groceries (Tamimi)" in result.stdout


def test_add_rejects_bad_input(home):
    assert "SAR has 2 decimal places" in run("add", "1.005", "x", expect=1).stderr
    assert "not a date" in run("add", "1", "x", "-d", "03/12/2026", expect=1).stderr
    assert "not a currency code" in run("add", "1", "x", "-c", "riyal", expect=1).stderr
    assert "greater than zero" in run("add", "0", "x", expect=1).stderr
    assert "No expenses found" in run("list").stdout


def test_list_with_filters_and_totals(home):
    run("add", "100", "rent", "-d", "2026-11-30")
    run("add", "45.50", "groceries", "-d", "2026-12-03")
    run("add", "12", "coffee", "-c", "usd", "-d", "2026-12-05")
    run("add", "7.25", "coffee", "-c", "usd", "-d", "2026-12-06")

    december = run("list", "--month", "2026-12").stdout
    assert "rent" not in december
    assert "3 expenses, total 45.50 SAR, 19.25 USD" in december

    coffee = run("list", "--category", "Coffee", "--currency", "USD").stdout
    assert "2 expenses, total 19.25 USD" in coffee
    assert "2 expenses" in run("list", "--limit", "2").stdout


def test_list_shows_notes_with_brackets_literally(home):
    run("add", "5", "coffee", "-n", "[red]airport[/red]", "-d", "2026-12-01")
    assert "[red]airport[/red]" in run("list").stdout


def test_edit_amount_keeps_currency_and_can_change_it(home):
    run("add", "45", "groceries", "-d", "2026-12-03")
    assert "47.25 SAR" in run("edit", "1", "--amount", "47.25").stdout
    assert "47.25 AED" in run("edit", "1", "--currency", "aed").stdout
    assert "eating out" in run("edit", "1", "--category", "Eating Out").stdout


def test_edit_needs_something_to_change(home):
    run("add", "45", "groceries")
    run("edit", "1", expect=2)
    assert "no expense with id 9" in run("edit", "9", "-n", "x", expect=1).stderr


def test_delete_asks_first(home):
    run("add", "45", "groceries", "-d", "2026-12-03")
    run("delete", "1", input="n\n", expect=1)
    assert "1 expense, total" in run("list").stdout

    run("delete", "1", input="y\n")
    assert "No expenses found" in run("list").stdout


def test_delete_with_yes(home):
    run("add", "45", "groceries")
    assert "Deleted #1" in run("delete", "1", "--yes").stdout
    run("delete", "1", "--yes", expect=1)


def test_categories_and_rename(home):
    assert "No categories yet" in run("categories").stdout
    run("add", "10", "grocery")
    run("add", "20", "groceries")
    run("add", "30", "مطاعم")
    listing = run("categories").stdout
    assert "grocery " in listing
    assert "مطاعم" in listing

    assert (
        "Merged 'grocery' into 'groceries'."
        in run("categories", "rename", "Grocery", "groceries").stdout
    )
    assert (
        "Renamed 'مطاعم' to 'restaurants'."
        in run("categories", "rename", "مطاعم", "Restaurants").stdout
    )
    assert "no category named 'nope'" in run("categories", "rename", "nope", "x", expect=1).stderr


def test_rates_show(home):
    result = run("rates", "show")
    assert "3.6725" in result.stdout
    assert "As of 2026-12-01" in result.stdout


def test_rates_update_offline_keeps_file(home, monkeypatch):
    def offline(url, timeout):
        raise OSError("Network is unreachable")

    monkeypatch.setattr(rates_module, "urlopen", offline)
    result = run("rates", "update", expect=1)
    assert "Could not update rates" in result.stderr
    assert "Keeping the existing rates from 2026-12-01." in result.stderr
    assert (home / "rates.toml").read_text() == RATES_TOML


def test_rates_update_merges_new_rates(home, monkeypatch):
    def fake_fetch(base, timeout):
        assert base == "USD"
        rates = Rates("USD", date(2026, 12, 20), {"SAR": Decimal("3.751")}, "api")
        return rates, ["VES"]

    monkeypatch.setattr("spendwise.cli.fetch_rates", fake_fetch)
    result = run("rates", "update")
    assert "Updated 1 rate, as of 2026-12-20" in result.stdout
    assert "Skipped 1 with no usable rate: VES." in result.stderr
    assert "Not in the response, so left as they were: AED, GBP." in result.stderr
    shown = run("rates", "show").stdout
    assert "3.751" in shown
    assert "3.6725" in shown  # AED was not in the response but is kept


def test_broken_config_is_reported_without_traceback(home):
    (home / "config.toml").write_text("base_currency = \n")
    result = run("list", expect=1)
    assert "config.toml" in result.stderr
    assert "Traceback" not in result.output


def test_config_shows_paths(home):
    result = run("config")
    assert str(home / "spendwise.db") in result.stdout
    assert "SAR" in result.stdout


def test_version():
    assert run("--version").stdout.startswith("spendwise ")


def test_budget_set_and_show(home):
    run("budget", "set", "Groceries", "1,500")
    run("budget", "set", "transport", "100", "-c", "usd")
    run("add", "1600", "groceries", "-d", "2026-12-02")
    run("add", "80", "transport", "-c", "usd", "-d", "2026-12-03")
    run("add", "75", "transport", "-d", "2026-12-04")  # 20 USD at 3.75

    shown = run("budget", "show", "-m", "2026-12").stdout
    assert "Budgets for December 2026" in shown
    rows = {line.split()[0]: line.split()[1:] for line in shown.splitlines() if "%" in line}
    assert rows["groceries"] == ["1,500.00", "SAR", "1,600.00", "-100.00", "107%", "over"]
    assert rows["transport"] == ["100.00", "USD", "100.00", "0.00", "100%", "near"]


def test_add_warns_when_close_to_and_over_budget(home):
    run("budget", "set", "groceries", "1000")
    assert run("add", "700", "groceries", "-d", "2026-12-01").stderr == ""

    near = run("add", "100", "groceries", "-d", "2026-12-02").stderr
    assert "Close to budget: groceries 800.00 of 1,000.00 SAR in December 2026 (80%)" in near

    over = run("add", "250", "groceries", "-d", "2026-12-03").stderr
    assert "Over budget: groceries 1,050.00 of 1,000.00 SAR in December 2026 (105%)" in over

    # Another month starts from zero.
    assert run("add", "250", "groceries", "-d", "2027-01-03").stderr == ""


def test_add_still_records_when_budget_check_lacks_a_rate(home):
    run("budget", "set", "travel", "1000")
    result = run("add", "5000", "travel", "-c", "JPY", "-d", "2026-12-01")
    assert "Could not check the budget" in result.stderr
    assert "1 expense, total" in run("list").stdout


def test_budget_remove(home):
    assert "No budgets yet" in run("budget", "show").stdout
    run("budget", "set", "groceries", "1000")
    assert "Removed the budget for groceries" in run("budget", "remove", "Groceries").stdout
    assert "no budget for 'groceries'" in run("budget", "remove", "groceries", expect=1).stderr


def test_report(home):
    run("add", "4200", "rent", "-d", "2026-12-01")
    run("add", "80", "transport", "-c", "USD", "-d", "2026-12-03")
    run("add", "120", "transport", "-c", "AED", "-d", "2026-12-06")

    result = run("report", "-m", "2026-12").stdout
    assert "December 2026 in SAR" in result
    rows = {line.split()[0]: line.split()[1:] for line in result.splitlines() if "%" in line}
    assert rows["rent"][:2] == ["4,200.00", "90.9%"]
    assert rows["transport"][:2] == ["422.53", "9.1%"]  # 300.00 + 122.53
    assert rows["Total"] == ["4,622.53", "100%"]
    assert "Converted from AED, USD using rates as of 2026-12-01." in result


def test_report_in_another_currency_and_missing_rate(home):
    run("add", "375", "rent", "-d", "2026-12-01")
    assert "375.00" not in run("report", "-m", "2026-12", "-c", "usd").stdout
    assert "100.00" in run("report", "-m", "2026-12", "-c", "usd").stdout
    assert (
        "no exchange rate for CAD" in run("report", "-m", "2026-12", "-c", "CAD", expect=1).stderr
    )
    assert "No expenses in October 2026" in run("report", "-m", "2026-10").stdout


STATEMENT = (
    "Date,Description,Amount\n"
    '01/12/2026,RENT DECEMBER,"-4,200.00"\n'
    "02/12/2026,CARREFOUR,-386.40\n"
    '03/12/2026,SALARY,"18,500.00"\n'
)


def test_import_statement_and_reimport(home):
    (home / "config.toml").write_text(
        'base_currency = "SAR"\n[category_rules]\n"carrefour" = "groceries"\n'
    )
    path = home / "statement.csv"
    path.write_text(STATEMENT, encoding="utf-8-sig")  # Excel-style BOM

    first = run("import", path, "--format", "signed").stdout
    assert "Imported 2 expenses from statement.csv." in first
    assert "Skipped 1 credit (money in)." in first
    assert "groceries" in run("list").stdout

    again = run("import", path, "--format", "signed").stdout
    assert "Imported 0 expenses" in again
    assert "2 already imported" in again


def test_import_dry_run_saves_nothing(home):
    path = home / "statement.csv"
    path.write_text(STATEMENT)
    assert "Would import 2 expenses" in run("import", path, "-f", "signed", "--dry-run").stdout
    assert "No expenses found" in run("list").stdout


def test_import_with_invalid_rows(home):
    path = home / "statement.csv"
    path.write_text(STATEMENT + "Closing balance,,\n")

    result = run("import", path, "-f", "signed", expect=1)
    assert "line 5: date 'Closing balance' does not match" in result.stderr
    assert "1 invalid row, nothing imported" in result.stderr
    assert "No expenses found" in run("list").stdout

    result = run("import", path, "-f", "signed", "--skip-invalid")
    assert "Imported 2 expenses" in result.stdout
    assert "1 invalid row" in result.stdout


def test_import_custom_format_and_encoding(home):
    (home / "config.toml").write_text(
        'base_currency = "SAR"\n'
        "[import_formats.mybank]\n"
        'date = "التاريخ"\ndate_format = "%d/%m/%Y"\ndebit = "مدين"\ndescription = "البيان"\n'
    )
    path = home / "arabic.csv"
    path.write_bytes("التاريخ,البيان,مدين\n05/12/2026,مطعم البيك,46.00\n".encode("cp1256"))

    assert "is not valid utf-8-sig" in run("import", path, "-f", "mybank", expect=1).stderr
    run("import", path, "-f", "mybank", "--encoding", "cp1256")
    assert "مطعم البيك" in run("list").stdout
    assert "unknown encoding" in run("import", path, "--encoding", "nope", expect=1).stderr


def test_import_missing_file(home):
    run("import", home / "nope.csv", expect=2)


def test_export_to_stdout_and_file(home):
    run("add", "45.50", "groceries", "-d", "2026-12-03", "-n", "Tamimi, Olaya")
    run("add", "12", "coffee", "-c", "USD", "-d", "2026-11-03")

    stdout = run("export", "--month", "2026-12").stdout
    assert stdout.splitlines() == [
        "date,amount,currency,category,note,tags",
        '2026-12-03,45.50,SAR,groceries,"Tamimi, Olaya",',
    ]

    out = home / "out.csv"
    assert "Exported 2 expenses" in run("export", "-o", out, "--excel").stdout
    assert out.read_bytes().startswith(b"\xef\xbb\xbfdate,amount")


def test_budget_on_a_new_category_says_so(home):
    run("add", "10", "eating out")
    assert run("budget", "set", "eating out", "600").stderr == ""
    result = run("budget", "set", "eating-out", "600")
    assert "'eating-out' is a new category" in result.stderr


def test_tags_on_add_edit_and_list(home):
    added = run("add", "120", "eating out", "-d", "2026-12-05", "-t", "Work", "--tag", "#client")
    assert "Added #1 2026-12-05 120.00 SAR eating out tags: client, work" in added.stdout
    run("add", "30", "coffee", "-d", "2026-12-06")

    listing = run("list").stdout
    assert "Tags" in listing
    assert "client work" in listing
    assert "1 expense, total 120.00 SAR" in run("list", "--tag", "work").stdout

    edited = run("edit", "1", "--untag", "client", "--tag", "trip").stdout
    assert "tags: trip, work" in edited
    assert "has no tag 'client'" in run("edit", "1", "--untag", "client", expect=1).stderr
    assert "one word" in run("add", "5", "coffee", "-t", "two words", expect=1).stderr


def test_list_hides_tags_column_when_nothing_is_tagged(home):
    run("add", "30", "coffee", "-d", "2026-12-06")
    assert "Tags" not in run("list").stdout


def test_report_and_export_for_one_tag(home):
    run("add", "900", "hotel", "-d", "2026-12-01", "-t", "trip")
    run("add", "40", "coffee", "-c", "USD", "-d", "2026-12-02", "-t", "trip")
    run("add", "4200", "rent", "-d", "2026-12-03")

    result = run("report", "-m", "2026-12", "--tag", "trip").stdout
    assert "December 2026 in SAR tagged trip" in result
    assert "rent" not in result
    rows = {line.split()[0]: line.split()[1:] for line in result.splitlines() if "%" in line}
    assert rows["Total"] == ["1,050.00", "100%"]
    assert (
        "No expenses tagged work in December 2026"
        in run("report", "-m", "2026-12", "-t", "work").stdout
    )

    exported = run("export", "--tag", "trip").stdout.splitlines()
    assert len(exported) == 3


def test_search(home):
    run("add", "27.50", "transport", "-d", "2026-11-03", "-n", "CAREEM RIDE")
    run("add", "31.25", "transport", "-d", "2026-12-06", "-n", "Careem ride")
    run("add", "46", "eating out", "-d", "2026-12-05", "-n", "مطعم البيك")

    assert "2 expenses, total 58.75 SAR" in run("search", "careem").stdout
    assert "1 expense, total 31.25 SAR" in run("search", "careem", "-m", "2026-12").stdout
    assert "مطعم البيك" in run("search", "البيك").stdout
    assert "No expenses found." in run("search", "uber").stdout
    assert "search text cannot be empty" in run("search", " ", expect=1).stderr


@pytest.fixture
def today(monkeypatch):
    current = {"date": date(2026, 12, 20)}
    monkeypatch.setattr("spendwise.cli._today", lambda: current["date"])
    return current


def test_recurring_add_fills_in_past_dates(home, today):
    result = run("recurring", "add", "199", "gym", "--start", "2026-10-05", "-n", "Fitness Time")
    assert "Added recurring #1: 199.00 SAR gym every month from 2026-10-05" in result.stdout
    assert "Added 3 expenses for dates up to today." in result.stdout
    assert "Next on 2027-01-05." in result.stdout

    listing = run("list")
    assert "3 expenses, total 597.00 SAR" in listing.stdout
    assert listing.stderr == ""


def test_recurring_expenses_are_added_when_they_come_due(home, today):
    run("recurring", "add", "25", "lunch", "--every", "week", "--start", "2026-12-25")
    assert "No expenses found." in run("list").stdout

    today["date"] = date(2027, 1, 2)
    listing = run("list")
    assert "Added 2 recurring expenses that came due." in listing.stderr
    assert "2 expenses, total 50.00 SAR" in listing.stdout
    assert run("list").stderr == ""


def test_dry_run_import_keeps_recurring_expenses(home, today):
    run("recurring", "add", "4200", "rent", "--start", "2027-01-01")
    path = home / "statement.csv"
    path.write_text(STATEMENT)

    today["date"] = date(2027, 1, 1)
    run("import", path, "-f", "signed", "--dry-run")
    assert "1 expense, total 4,200.00 SAR" in run("list", "--category", "rent").stdout


def test_recurring_list_and_remove(home, today):
    assert "No recurring expenses" in run("recurring", "list").stdout
    run("recurring", "add", "56.99", "subscriptions", "--start", "2026-11-14", "-n", "Netflix")
    run("recurring", "add", "20", "coffee", "-c", "USD", "-e", "week")

    shown = run("recurring", "list").stdout
    rows = [line.split() for line in shown.splitlines() if line.strip()[:1].isdigit()]
    assert rows == [
        ["1", "month", "2027-01-14", "subscriptions", "56.99", "SAR", "Netflix"],
        ["2", "week", "2026-12-27", "coffee", "20.00", "USD"],
    ]

    removed = run("recurring", "remove", "1").stdout
    assert "Removed recurring #1: 56.99 SAR subscriptions every month." in removed
    assert "Kept the 2 expenses it added." in removed
    assert "no recurring expense with id 1" in run("recurring", "remove", "1", expect=1).stderr
    # Two Netflix months, plus the coffee that starts today.
    assert "3 expenses, total 113.98 SAR, 20.00 USD" in run("list").stdout


def test_recurring_rejects_bad_input(home, today):
    run("recurring", "add", "10", "x", "--every", "day", expect=2)
    assert "greater than zero" in run("recurring", "add", "0", "x", expect=1).stderr
    assert "not a date" in run("recurring", "add", "1", "x", "-s", "5/1/2027", expect=1).stderr


def test_report_compare_with_previous_month(home):
    run("add", "4000", "rent", "-d", "2026-11-01")
    run("add", "150", "gifts", "-d", "2026-11-20")
    run("add", "4200", "rent", "-d", "2026-12-01")
    run("add", "20", "coffee", "-c", "USD", "-d", "2026-12-03")

    result = run("report", "-m", "2026-12", "--compare").stdout
    assert "December 2026 against November 2026 in SAR" in result
    rows = {line.split()[0]: line.split()[1:] for line in result.splitlines() if "%" in line}
    assert rows["rent"] == ["4,200.00", "4,000.00", "+200.00", "+5%"]
    assert rows["gifts"] == ["0.00", "150.00", "-150.00", "-100%"]
    assert rows["Total"] == ["4,275.00", "4,150.00", "+125.00", "+3%"]
    assert ["coffee", "75.00", "0.00", "+75.00", "new"] in [
        line.split() for line in result.splitlines()
    ]
    assert "Converted from USD" in result

    january = run("report", "-m", "2027-01", "--compare").stdout
    assert "-4,275.00" in january
    assert (
        "No expenses in October 2026 or September 2026."
        in run("report", "-m", "2026-10", "--compare").stdout
    )


def test_report_compare_shows_no_change_without_a_sign(home):
    run("add", "4200", "rent", "-d", "2026-11-01")
    run("add", "4200", "rent", "-d", "2026-12-01")
    result = run("report", "-m", "2026-12", "--compare").stdout
    assert ["rent", "4,200.00", "4,200.00", "0.00", "0%"] in [
        line.split() for line in result.splitlines()
    ]


def test_list_and_search_as_json(home):
    run("add", "0.10", "coffee", "-d", "2026-12-01", "-n", "مقهى", "-t", "work")
    run("add", "12", "coffee", "-c", "USD", "-d", "2026-12-02")

    stdout = run("list", "--json").stdout
    assert "مقهى" in stdout  # not \u escapes
    assert json.loads(stdout) == [
        {
            "id": 1,
            "date": "2026-12-01",
            "amount": "0.10",
            "currency": "SAR",
            "category": "coffee",
            "note": "مقهى",
            "tags": ["work"],
        },
        {
            "id": 2,
            "date": "2026-12-02",
            "amount": "12.00",
            "currency": "USD",
            "category": "coffee",
            "note": "",
            "tags": [],
        },
    ]
    assert [row["id"] for row in json.loads(run("search", "مقهى", "--json").stdout)] == [1]
    assert json.loads(run("list", "-m", "2020-01", "--json").stdout) == []


def test_report_as_json(home):
    run("add", "300", "rent", "-d", "2026-11-01")
    run("add", "300", "rent", "-d", "2026-12-01")
    run("add", "20", "coffee", "-c", "USD", "-d", "2026-12-03")

    data = json.loads(run("report", "-m", "2026-12", "--json").stdout)
    assert data == {
        "month": "2026-12",
        "currency": "SAR",
        "tag": None,
        "total": "375.00",
        "categories": [
            {"category": "rent", "amount": "300.00", "share": 0.8},
            {"category": "coffee", "amount": "75.00", "share": 0.2},
        ],
        "converted_from": ["USD"],
        "rates_as_of": "2026-12-01",
    }

    compared = json.loads(run("report", "-m", "2026-12", "--compare", "--json").stdout)
    assert compared["previous_month"] == "2026-11"
    assert compared["previous_total"] == "300.00"
    assert compared["categories"][1] == {
        "category": "coffee",
        "amount": "75.00",
        "share": 0.2,
        "previous": "0.00",
        "change": "75.00",
        "change_ratio": None,
    }


def test_json_stdout_stays_clean_when_recurring_expenses_are_added(home, today):
    run("recurring", "add", "25", "lunch", "-e", "week", "-s", "2026-12-25")
    today["date"] = date(2027, 1, 1)
    result = run("list", "--json")
    assert "Added 2 recurring expenses" in result.stderr
    assert len(json.loads(result.stdout)) == 2


def complete(line):
    """What bash completion would offer for the last word of `line`."""
    words = line.split(" ")
    env = {
        "_SPENDWISE_COMPLETE": "complete_bash",
        "COMP_WORDS": line,
        "COMP_CWORD": str(len(words) - 1),
    }
    result = CliRunner().invoke(app, [], prog_name="spendwise", env=env)
    assert result.exit_code == 0, result.output
    return [line for line in result.output.splitlines() if line]


def test_shell_completion_of_commands_and_categories(home):
    # Not checked through --help: on GitHub Actions, Rich colours it.
    assert complete("spendwise --inst") == ["--install-completion"]
    assert complete("spendwise rec") == ["recurring"]

    run("add", "10", "groceries")
    run("add", "10", "gifts")
    run("add", "10", "eating out")
    assert complete("spendwise add 10 g") == ["gifts", "groceries"]
    assert complete("spendwise list --category e") == ["eating out"]
    assert complete("spendwise budget set ") == ["eating out", "gifts", "groceries"]


def test_completion_stays_quiet_when_config_is_broken(home):
    (home / "config.toml").write_text("base_currency = \n")
    assert complete("spendwise add 10 g") == []


def test_old_rates_warn_only_when_something_was_converted(home, today):
    run("add", "4200", "rent", "-d", "2026-12-01")
    today["date"] = date(2027, 1, 15)  # the test rates are from 2026-12-01

    assert "days old" not in run("report", "-m", "2026-12").stderr

    run("add", "20", "coffee", "-c", "USD", "-d", "2026-12-03")
    warning = run("report", "-m", "2026-12").stderr
    assert "Exchange rates are 45 days old (as of 2026-12-01); run 'spendwise rates" in warning
    assert "45 days old" in run("report", "-m", "2026-12", "--json").stderr
    assert "45 days old" in run("rates", "show").stderr

    today["date"] = date(2026, 12, 31)
    assert "days old" not in run("report", "-m", "2026-12").stderr


def test_old_rates_warning_can_be_turned_off(home, today):
    (home / "config.toml").write_text('base_currency = "SAR"\nrates_max_age_days = 0\n')
    run("add", "20", "coffee", "-c", "USD", "-d", "2026-12-03")
    today["date"] = date(2027, 6, 1)
    assert run("report", "-m", "2026-12").stderr == ""


def test_import_detects_the_format_from_the_header(home):
    path = home / "statement.csv"
    path.write_text(STATEMENT)
    result = run("import", path)
    assert "Detected the 'signed' format from the header." in result.stdout
    assert "Imported 2 expenses" in result.stdout

    exported = home / "export.csv"
    run("export", "-o", exported)
    run("delete", "1", "--yes")
    again = run("import", exported).stdout
    assert "Detected the 'spendwise' format" in again
    assert "Imported 1 expense from export.csv." in again


def test_import_with_an_unknown_header_asks_for_a_format(home):
    path = home / "statement.csv"
    path.write_text("Posted,Details,Value\n01/12/2026,X,-1\n")
    assert "could not tell the format" in run("import", path, expect=1).stderr
    assert "No expenses found" in run("list").stdout


def test_counts_of_one_are_singular(home, today):
    path = home / "statement.csv"
    path.write_text("Date,Description,Amount\n01/12/2026,RENT,-100\n02/12/2026,REFUND,5\n")
    result = run("import", path).stdout
    assert "Imported 1 expense from statement.csv." in result
    assert "Skipped 1 credit (money in)." in result
    assert "1 expense, total 100.00 SAR" in run("list").stdout

    run("recurring", "add", "10", "gym", "--start", "2026-12-20")
    today["date"] = date(2027, 1, 20)
    assert "Added 1 recurring expense that came due." in run("list").stderr


def test_version_matches_the_installed_package():
    assert __version__ == version("spendwise")
    assert run("--version").stdout == f"spendwise {__version__}\n"
