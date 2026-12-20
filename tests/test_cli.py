from datetime import date
from decimal import Decimal

import pytest
from typer.testing import CliRunner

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
    assert "1 expenses" in run("list").stdout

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
    assert "Keeping the rates from 2026-12-01" in result.stderr
    assert (home / "rates.toml").read_text() == RATES_TOML


def test_rates_update_merges_new_rates(home, monkeypatch):
    def fake_fetch(base, timeout):
        assert base == "USD"
        return Rates("USD", date(2026, 12, 20), {"SAR": Decimal("3.751")}, "api")

    monkeypatch.setattr("spendwise.cli.fetch_rates", fake_fetch)
    assert "Updated 1 rates, as of 2026-12-20" in run("rates", "update").stdout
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
