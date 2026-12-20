"""The `spendwise` command. Each command runs in a single database transaction."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from spendwise import __version__
from spendwise.config import Config, load_config
from spendwise.db import open_db
from spendwise.errors import RatesError, SpendwiseError
from spendwise.expenses import (
    Expense,
    add_expense,
    delete_expense,
    get_expense,
    list_categories,
    list_expenses,
    normalize_category,
    parse_date,
    parse_month,
    rename_category,
    update_expense,
)
from spendwise.money import Money, currency_code
from spendwise.rates import Rates, fetch_rates, load_rates, save_rates

app = typer.Typer(
    help="Track personal expenses from the command line.",
    no_args_is_help=True,
    add_completion=False,
)
categories_app = typer.Typer(help="List and rename categories.")
rates_app = typer.Typer(help="Show or refresh exchange rates.", no_args_is_help=True)
app.add_typer(categories_app, name="categories")
app.add_typer(rates_app, name="rates")

console = Console()
err_console = Console(stderr=True)

MonthOption = Annotated[str | None, typer.Option("--month", "-m", help="Month as YYYY-MM.")]
CurrencyOption = Annotated[
    str | None, typer.Option("--currency", "-c", help="ISO code, e.g. SAR. Defaults to base.")
]


@contextmanager
def _user_errors() -> Iterator[None]:
    try:
        yield
    except SpendwiseError as exc:
        err_console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(1) from None


@contextmanager
def _session() -> Iterator[tuple[Config, sqlite3.Connection]]:
    with _user_errors():
        config = load_config()
        with open_db(config.db_path) as conn:
            yield config, conn


def _describe(expense: Expense) -> str:
    text = f"#{expense.id} {expense.spent_on} {expense.money} {expense.category}"
    if expense.note:
        text += f" ({expense.note})"
    return escape(text)


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"spendwise {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True, help="Show version."),
    ] = False,
) -> None:
    """Track personal expenses from the command line."""


@app.command()
def add(
    amount: Annotated[str, typer.Argument(help="Amount, e.g. 45.50 or 1,250.")],
    category: Annotated[str, typer.Argument(help="Category; created if it is new.")],
    currency: CurrencyOption = None,
    on: Annotated[
        str | None, typer.Option("--date", "-d", help="YYYY-MM-DD. Defaults to today.")
    ] = None,
    note: Annotated[str, typer.Option("--note", "-n", help="Free text, e.g. the shop.")] = "",
) -> None:
    """Record an expense."""
    with _session() as (config, conn):
        money = Money.parse(amount, currency or config.base_currency)
        spent_on = parse_date(on) if on else date.today()
        expense = get_expense(conn, add_expense(conn, spent_on, money, category, note.strip()))
        console.print(f"Added {_describe(expense)}")


@app.command("list")
def list_command(
    month: MonthOption = None,
    category: Annotated[str | None, typer.Option("--category", help="Only this category.")] = None,
    currency: Annotated[str | None, typer.Option("--currency", help="Only this currency.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="Most recent N.")] = 50,
) -> None:
    """List expenses, oldest first."""
    with _session() as (_, conn):
        rows = list_expenses(
            conn,
            month=parse_month(month) if month else None,
            category=category,
            currency=currency_code(currency) if currency else None,
            limit=limit,
        )
    if not rows:
        console.print("No expenses found.")
        return

    table = Table(box=box.SIMPLE_HEAD)
    table.add_column("ID", justify="right")
    table.add_column("Date")
    table.add_column("Category")
    table.add_column("Amount", justify="right")
    table.add_column("")
    table.add_column("Note")
    totals: dict[str, Money] = {}
    for expense in rows:
        table.add_row(
            str(expense.id),
            expense.spent_on.isoformat(),
            escape(expense.category),
            expense.money.format(),
            expense.money.currency,
            escape(expense.note),
        )
        code = expense.money.currency
        totals[code] = totals.get(code, Money(0, code)) + expense.money
    console.print(table)
    console.print(f"{len(rows)} expenses, total " + ", ".join(str(t) for t in totals.values()))


@app.command()
def edit(
    expense_id: Annotated[int, typer.Argument(help="ID shown by `spendwise list`.")],
    amount: Annotated[str | None, typer.Option("--amount", "-a")] = None,
    currency: Annotated[str | None, typer.Option("--currency", "-c")] = None,
    on: Annotated[str | None, typer.Option("--date", "-d")] = None,
    category: Annotated[str | None, typer.Option("--category")] = None,
    note: Annotated[str | None, typer.Option("--note", "-n")] = None,
) -> None:
    """Change one or more fields of an expense."""
    if all(value is None for value in (amount, currency, on, category, note)):
        raise typer.BadParameter("nothing to change; pass --amount, --date, --category, etc.")
    with _session() as (_, conn):
        current = get_expense(conn, expense_id)
        money = None
        if amount is not None or currency is not None:
            code = currency_code(currency) if currency else current.money.currency
            money = Money.parse(amount or f"{current.money.amount:f}", code)
        updated = update_expense(
            conn,
            expense_id,
            spent_on=parse_date(on) if on else None,
            money=money,
            category=category,
            note=note.strip() if note is not None else None,
        )
        console.print(f"Updated {_describe(updated)}")


@app.command()
def delete(
    expense_id: Annotated[int, typer.Argument(help="ID shown by `spendwise list`.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask for confirmation.")] = False,
) -> None:
    """Delete an expense."""
    with _session() as (_, conn):
        expense = get_expense(conn, expense_id)
        if not yes:
            prompt = f"Delete {expense.spent_on} {expense.money} {expense.category}?"
            typer.confirm(prompt, abort=True)
        delete_expense(conn, expense_id)
        console.print(f"Deleted {_describe(expense)}")


@categories_app.callback(invoke_without_command=True)
def categories(ctx: typer.Context) -> None:
    """List categories and how many expenses each one has."""
    if ctx.invoked_subcommand:
        return
    with _session() as (_, conn):
        rows = list_categories(conn)
    if not rows:
        console.print("No categories yet. They are created when you add an expense.")
        return
    table = Table(box=box.SIMPLE_HEAD)
    table.add_column("Category")
    table.add_column("Expenses", justify="right")
    for name, count in rows:
        table.add_row(escape(name), str(count))
    console.print(table)


@categories_app.command("rename")
def rename(old: str, new: str) -> None:
    """Rename a category. Renaming onto an existing one merges them."""
    with _session() as (_, conn):
        merged = rename_category(conn, old, new)
        old, new = normalize_category(old), normalize_category(new)
    message = f"Merged '{old}' into '{new}'." if merged else f"Renamed '{old}' to '{new}'."
    console.print(escape(message))


@rates_app.command("show")
def rates_show() -> None:
    """Show the exchange rates in the rates file."""
    with _user_errors():
        config = load_config()
        rates = load_rates(config.rates_path)
    table = Table(box=box.SIMPLE_HEAD)
    table.add_column("Currency")
    table.add_column(f"Per 1 {rates.base}", justify="right")
    for code, value in sorted(rates.per_base.items()):
        table.add_row(code, f"{value:f}")
    console.print(table)
    console.print(f"As of {rates.as_of}, source: {escape(rates.source)}")
    console.print(f"File: {config.rates_path}")


@rates_app.command("update")
def rates_update(
    timeout: Annotated[float, typer.Option(help="Seconds to wait for the server.")] = 10.0,
) -> None:
    """Fetch current rates from open.er-api.com. Keeps the old file if offline."""
    with _user_errors():
        config = load_config()
        current = load_rates(config.rates_path)
        try:
            fresh = fetch_rates(current.base, timeout=timeout)
        except RatesError as exc:
            err_console.print(f"Could not update rates: {escape(str(exc))}")
            err_console.print(f"Keeping the rates from {current.as_of} in {config.rates_path}")
            raise typer.Exit(1) from None
        # Keep any currency the user added by hand that the API does not know about.
        merged = Rates(fresh.base, fresh.as_of, current.per_base | fresh.per_base, fresh.source)
        save_rates(merged, config.rates_path)
    console.print(f"Updated {len(fresh.per_base)} rates, as of {fresh.as_of}.")


@app.command("config")
def show_config() -> None:
    """Show where spendwise keeps its files."""
    with _user_errors():
        config = load_config()
    console.print(f"Folder:        {config.home}")
    console.print(f"Database:      {config.db_path}")
    console.print(f"Rates file:    {config.rates_path}")
    console.print(f"Base currency: {config.base_currency}")
