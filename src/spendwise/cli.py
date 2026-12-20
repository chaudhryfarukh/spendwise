"""The `spendwise` command. Each command runs in a single database transaction."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from spendwise import __version__
from spendwise.budgets import budget_status, budget_statuses, remove_budget, set_budget
from spendwise.config import Config, load_config
from spendwise.csvio import (
    all_formats,
    detect_format,
    get_format,
    import_rows,
    parse_csv,
    write_csv,
)
from spendwise.db import open_db
from spendwise.errors import CsvFormatError, RatesError, SpendwiseError
from spendwise.expenses import (
    Expense,
    add_expense,
    category_id,
    delete_expense,
    get_expense,
    list_categories,
    list_expenses,
    normalize_category,
    normalize_tag,
    parse_date,
    parse_month,
    previous_month,
    rename_category,
    update_expense,
)
from spendwise.money import Money, currency_code
from spendwise.rates import Rates, fetch_rates, load_rates, save_rates
from spendwise.recurring import (
    Every,
    add_due,
    add_recurring,
    get_recurring,
    list_recurring,
    remove_recurring,
)
from spendwise.report import CategoryChange, MonthlyReport, bar, compare, monthly_report

app = typer.Typer(help="Track personal expenses from the command line.", no_args_is_help=True)
categories_app = typer.Typer(help="List and rename categories.")
budget_app = typer.Typer(help="Monthly spending limits per category.", no_args_is_help=True)
rates_app = typer.Typer(help="Show or refresh exchange rates.", no_args_is_help=True)
recurring_app = typer.Typer(help="Expenses that repeat, like rent.", no_args_is_help=True)
app.add_typer(categories_app, name="categories")
app.add_typer(budget_app, name="budget")
app.add_typer(rates_app, name="rates")
app.add_typer(recurring_app, name="recurring")

console = Console()
err_console = Console(stderr=True)


def _complete_category(incomplete: str) -> list[str]:
    """Category names from the database, for shell completion."""
    try:
        config = load_config()
        with open_db(config.db_path) as conn:
            names = [name for name, _ in list_categories(conn)]
    except (SpendwiseError, sqlite3.Error, OSError):
        # Anything printed here would land in the middle of the user's command line.
        return []
    return [name for name in names if name.startswith(incomplete)]


MonthOption = Annotated[str | None, typer.Option("--month", "-m", help="Month as YYYY-MM.")]
CurrencyOption = Annotated[
    str | None, typer.Option("--currency", "-c", help="ISO code, e.g. SAR. Defaults to base.")
]
CategoryArgument = Annotated[str, typer.Argument(autocompletion=_complete_category)]
CategoryFilter = Annotated[
    str | None,
    typer.Option("--category", help="Only this category.", autocompletion=_complete_category),
]
TagFilter = Annotated[str | None, typer.Option("--tag", "-t", help="Only expenses with this tag.")]
LimitOption = Annotated[int, typer.Option("--limit", "-n", min=1, help="Most recent N.")]
JsonOption = Annotated[bool, typer.Option("--json", help="Print JSON instead of a table.")]


@contextmanager
def _user_errors() -> Iterator[None]:
    try:
        yield
    except SpendwiseError as exc:
        err_console.print(f"[red]error:[/red] {escape(str(exc))}")
        raise typer.Exit(1) from None


def _today() -> date:
    # One place to fake the date in tests.
    return date.today()


def _add_due_recurring(config: Config) -> None:
    # A transaction of its own, so a command that fails or rolls back (import
    # --dry-run) does not take the recurring expenses with it.
    with open_db(config.db_path, immediate=True) as conn:
        added = add_due(conn, _today())
    if added:
        err_console.print(f"Added {_count(len(added), 'recurring expense')} that came due.")


@contextmanager
def _session() -> Iterator[tuple[Config, sqlite3.Connection]]:
    with _user_errors():
        config = load_config()
        _add_due_recurring(config)
        with open_db(config.db_path) as conn:
            yield config, conn


def _count(n: int, noun: str) -> str:
    """'1 expense', '2 expenses'. Every noun spendwise counts takes a plain -s."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _describe(expense: Expense) -> str:
    text = f"#{expense.id} {expense.spent_on} {expense.money} {expense.category}"
    if expense.note:
        text += f" ({expense.note})"
    if expense.tags:
        text += " tags: " + ", ".join(expense.tags)
    return escape(text)


def _month_or_current(month: str | None) -> date:
    return parse_month(month) if month else _today().replace(day=1)


def _warn_if_rates_are_old(config: Config, rates: Rates) -> None:
    age = (_today() - rates.as_of).days
    if config.rates_max_age_days and age > config.rates_max_age_days:
        err_console.print(
            f"[yellow]Exchange rates are {age} days old[/yellow] (as of {rates.as_of});"
            " run 'spendwise rates update'."
        )


def _budget_warning(conn: sqlite3.Connection, config: Config, expense: Expense) -> str | None:
    month = expense.spent_on.replace(day=1)
    try:
        status = budget_status(conn, expense.category, month, load_rates(config.rates_path))
    except RatesError as exc:
        # The expense is already recorded; a missing rate should not undo it.
        return f"[yellow]Could not check the budget:[/yellow] {escape(str(exc))}"
    if status is None or status.state == "ok":
        return None
    label = (
        "[red]Over budget:[/red]" if status.state == "over" else "[yellow]Close to budget:[/yellow]"
    )
    return (
        f"{label} {escape(status.category)} {status.spent.format()} of {status.limit}"
        f" in {month:%B %Y} ({status.used:.0%})."
    )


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
    category: Annotated[
        str,
        typer.Argument(help="Category; created if it is new.", autocompletion=_complete_category),
    ],
    currency: CurrencyOption = None,
    on: Annotated[
        str | None, typer.Option("--date", "-d", help="YYYY-MM-DD. Defaults to today.")
    ] = None,
    note: Annotated[str, typer.Option("--note", "-n", help="Free text, e.g. the shop.")] = "",
    tags: Annotated[
        list[str] | None, typer.Option("--tag", "-t", help="Tag, e.g. trip. Repeat for more.")
    ] = None,
) -> None:
    """Record an expense."""
    with _session() as (config, conn):
        money = Money.parse(amount, currency or config.base_currency)
        spent_on = parse_date(on) if on else _today()
        expense_id = add_expense(conn, spent_on, money, category, note.strip(), tags=tags or ())
        expense = get_expense(conn, expense_id)
        console.print(f"Added {_describe(expense)}")
        warning = _budget_warning(conn, config, expense)
        if warning:
            err_console.print(warning)


def _amount(money: Money) -> str:
    # A string, because a JSON number is a float to most readers and "0.10" is not.
    return f"{money.amount:f}"


def _print_json(data: object) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _print_expenses(rows: list[Expense], as_json: bool = False) -> None:
    if as_json:
        _print_json(
            [
                {
                    "id": expense.id,
                    "date": expense.spent_on.isoformat(),
                    "amount": _amount(expense.money),
                    "currency": expense.money.currency,
                    "category": expense.category,
                    "note": expense.note,
                    "tags": list(expense.tags),
                }
                for expense in rows
            ]
        )
        return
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
    # Most people never tag anything; an always-empty column would only waste width.
    show_tags = any(expense.tags for expense in rows)
    if show_tags:
        table.add_column("Tags")
    totals: dict[str, Money] = {}
    for expense in rows:
        cells = [
            str(expense.id),
            expense.spent_on.isoformat(),
            escape(expense.category),
            expense.money.format(),
            expense.money.currency,
            escape(expense.note),
        ]
        if show_tags:
            cells.append(escape(" ".join(expense.tags)))
        table.add_row(*cells)
        code = expense.money.currency
        totals[code] = totals.get(code, Money(0, code)) + expense.money
    console.print(table)
    total = ", ".join(str(money) for money in totals.values())
    console.print(f"{_count(len(rows), 'expense')}, total {total}")


@app.command("list")
def list_command(
    month: MonthOption = None,
    category: CategoryFilter = None,
    currency: Annotated[str | None, typer.Option("--currency", help="Only this currency.")] = None,
    tag: TagFilter = None,
    limit: LimitOption = 50,
    as_json: JsonOption = False,
) -> None:
    """List expenses, oldest first."""
    with _session() as (_, conn):
        rows = list_expenses(
            conn,
            month=parse_month(month) if month else None,
            category=category,
            currency=currency_code(currency) if currency else None,
            tag=tag,
            limit=limit,
        )
    _print_expenses(rows, as_json)


@app.command()
def search(
    text: Annotated[str, typer.Argument(help="Text to look for, e.g. careem.")],
    month: MonthOption = None,
    limit: LimitOption = 50,
    as_json: JsonOption = False,
) -> None:
    """Find expenses whose note contains TEXT, ignoring case."""
    with _session() as (_, conn):
        rows = list_expenses(
            conn, month=parse_month(month) if month else None, note_contains=text, limit=limit
        )
    _print_expenses(rows, as_json)


@app.command()
def edit(
    expense_id: Annotated[int, typer.Argument(help="ID shown by `spendwise list`.")],
    amount: Annotated[str | None, typer.Option("--amount", "-a")] = None,
    currency: Annotated[str | None, typer.Option("--currency", "-c")] = None,
    on: Annotated[str | None, typer.Option("--date", "-d")] = None,
    category: Annotated[
        str | None, typer.Option("--category", autocompletion=_complete_category)
    ] = None,
    note: Annotated[str | None, typer.Option("--note", "-n")] = None,
    tags: Annotated[list[str] | None, typer.Option("--tag", "-t", help="Add a tag.")] = None,
    untags: Annotated[list[str] | None, typer.Option("--untag", help="Remove a tag.")] = None,
) -> None:
    """Change one or more fields of an expense."""
    if all(value is None for value in (amount, currency, on, category, note, tags, untags)):
        raise typer.BadParameter("nothing to change; pass --amount, --date, --tag, etc.")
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
            add_tags=tags or (),
            remove_tags=untags or (),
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


def _signed(money: Money) -> str:
    text = money.format()
    return f"+{text}" if money.minor > 0 else text


def _report_table(result: MonthlyReport, title: str) -> Table:
    table = Table(title=escape(title), box=box.SIMPLE_HEAD, show_footer=True)
    table.add_column("Category", footer="Total")
    table.add_column("Amount", justify="right", footer=result.total.format())
    table.add_column("Share", justify="right", footer="100%")
    table.add_column("")
    largest = result.lines[0][1].minor
    for category, money in result.lines:
        table.add_row(
            escape(category),
            money.format(),
            f"{result.share(money):.1%}",
            bar(money.minor, largest),
        )
    return table


def _compare_table(result: MonthlyReport, previous: MonthlyReport, title: str) -> Table:
    def ratio(change: CategoryChange) -> str:
        if change.ratio is None:
            return "new"
        text = f"{change.ratio:+.0%}"
        return "0%" if text in ("+0%", "-0%") else text

    total = CategoryChange("Total", result.total, previous.total)
    table = Table(title=escape(title), box=box.SIMPLE_HEAD, show_footer=True)
    table.add_column("Category", footer="Total")
    table.add_column(f"{result.month:%b %Y}", justify="right", footer=result.total.format())
    table.add_column(f"{previous.month:%b %Y}", justify="right", footer=previous.total.format())
    table.add_column("Change", justify="right", footer=_signed(total.change))
    table.add_column("", justify="right", footer=ratio(total))
    for change in compare(result, previous):
        table.add_row(
            escape(change.category),
            change.current.format(),
            change.previous.format(),
            _signed(change.change),
            ratio(change),
        )
    return table


def _report_json(
    result: MonthlyReport, previous: MonthlyReport | None, tag: str | None, rates: Rates
) -> dict[str, object]:
    data: dict[str, object] = {
        "month": f"{result.month:%Y-%m}",
        "currency": result.currency,
        "tag": tag,
        "total": _amount(result.total),
    }
    converted = set(result.converted_from)
    if previous is None:
        data["categories"] = [
            {
                "category": category,
                "amount": _amount(money),
                "share": round(float(result.share(money)), 4),
            }
            for category, money in result.lines
        ]
    else:
        converted.update(previous.converted_from)
        data["previous_month"] = f"{previous.month:%Y-%m}"
        data["previous_total"] = _amount(previous.total)
        data["categories"] = [
            {
                "category": change.category,
                "amount": _amount(change.current),
                "share": round(float(result.share(change.current)), 4),
                "previous": _amount(change.previous),
                "change": _amount(change.change),
                "change_ratio": None if change.ratio is None else round(float(change.ratio), 4),
            }
            for change in compare(result, previous)
        ]
    data["converted_from"] = sorted(converted)
    data["rates_as_of"] = rates.as_of.isoformat()
    return data


@app.command()
def report(
    month: MonthOption = None,
    currency: CurrencyOption = None,
    tag: TagFilter = None,
    with_previous: Annotated[
        bool, typer.Option("--compare", help="Compare with the month before.")
    ] = False,
    as_json: JsonOption = False,
) -> None:
    """Spending per category for a month (default: this month), in one currency."""
    with _session() as (config, conn):
        rates = load_rates(config.rates_path)
        target = currency_code(currency) if currency else config.base_currency
        month_start = _month_or_current(month)
        result = monthly_report(conn, month_start, target, rates, tag=tag)
        previous = None
        if with_previous:
            previous = monthly_report(conn, previous_month(month_start), target, rates, tag=tag)
    if result.converted_from or (previous and previous.converted_from):
        _warn_if_rates_are_old(config, rates)
    if as_json:
        _print_json(_report_json(result, previous, normalize_tag(tag) if tag else None, rates))
        return
    tagged = f" tagged {normalize_tag(tag)}" if tag else ""
    if previous is None:
        if not result.lines:
            console.print(escape(f"No expenses{tagged} in {result.month:%B %Y}."))
            return
        table = _report_table(result, f"{result.month:%B %Y} in {result.currency}{tagged}")
        converted = result.converted_from
    else:
        if not result.lines and not previous.lines:
            months = f"{result.month:%B %Y} or {previous.month:%B %Y}"
            console.print(escape(f"No expenses{tagged} in {months}."))
            return
        title = f"{result.month:%B %Y} against {previous.month:%B %Y} in {target}{tagged}"
        table = _compare_table(result, previous, title)
        converted = sorted({*result.converted_from, *previous.converted_from})
    console.print(table)
    if converted:
        console.print(f"Converted from {', '.join(converted)} using rates as of {rates.as_of}.")


@app.command("import")
def import_command(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="CSV file.")],
    format_name: Annotated[
        str | None,
        typer.Option(
            "--format",
            "-f",
            help="spendwise, signed, debit-credit, or one from config. Default: from the header.",
        ),
    ] = None,
    currency: CurrencyOption = None,
    category: Annotated[
        str, typer.Option("--category", help="Used when no column or rule gives one.")
    ] = "uncategorised",
    encoding: Annotated[str, typer.Option(help="File encoding, e.g. cp1256.")] = "utf-8-sig",
    skip_invalid: Annotated[
        bool, typer.Option("--skip-invalid", help="Import the valid rows even if some fail.")
    ] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Report, but save nothing.")] = False,
) -> None:
    """Import expenses from a CSV file, such as a bank statement."""
    with _session() as (config, conn):
        try:
            # Statements are small, and reading once lets the header pick the format.
            with path.open(encoding=encoding, newline="") as stream:
                text = stream.read()
        except UnicodeDecodeError:
            raise CsvFormatError(f"{path.name} is not valid {encoding}; try --encoding") from None
        except LookupError:
            raise CsvFormatError(f"unknown encoding {encoding!r}") from None

        if format_name is None:
            format_name = detect_format(text.splitlines(), all_formats(config.import_formats))
            console.print(escape(f"Detected the '{format_name}' format from the header."))
        parsed = parse_csv(
            io.StringIO(text, newline=""),
            get_format(format_name, config.import_formats),
            currency=currency_code(currency) if currency else config.base_currency,
            default_category=category,
            rules=config.category_rules,
        )

        for error in parsed.errors[:10]:
            err_console.print(escape(error))
        if len(parsed.errors) > 10:
            err_console.print(f"... and {len(parsed.errors) - 10} more")
        if parsed.errors and not skip_invalid:
            raise CsvFormatError(
                f"{_count(len(parsed.errors), 'invalid row')}, nothing imported"
                " (fix them, or pass --skip-invalid)"
            )

        added, duplicates = import_rows(conn, parsed.rows)
        if dry_run:
            # Running the real import and rolling it back gives exact duplicate counts.
            conn.rollback()

    verb = "Would import" if dry_run else "Imported"
    console.print(f"{verb} {_count(added, 'expense')} from {escape(path.name)}.")
    skipped = []
    if duplicates:
        skipped.append(f"{duplicates} already imported")
    if parsed.skipped:
        skipped.append(f"{_count(parsed.skipped, 'credit')} (money in)")
    if parsed.errors:
        skipped.append(_count(len(parsed.errors), "invalid row"))
    if skipped:
        console.print(f"Skipped {', '.join(skipped)}.")


@app.command()
def export(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="File to write. Default: stdout.")
    ] = None,
    month: MonthOption = None,
    category: CategoryFilter = None,
    tag: TagFilter = None,
    excel: Annotated[
        bool, typer.Option("--excel", help="Add a BOM so Excel shows Arabic text correctly.")
    ] = False,
) -> None:
    """Export expenses as CSV, in the format `import --format spendwise` reads."""
    with _session() as (_, conn):
        rows = list_expenses(
            conn, month=parse_month(month) if month else None, category=category, tag=tag
        )
    if output is None:
        write_csv(sys.stdout, rows)
        return
    with output.open("w", encoding="utf-8-sig" if excel else "utf-8", newline="") as stream:
        count = write_csv(stream, rows)
    console.print(f"Exported {_count(count, 'expense')} to {output}.")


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
def rename(old: CategoryArgument, new: str) -> None:
    """Rename a category. Renaming onto an existing one merges them."""
    with _session() as (_, conn):
        merged = rename_category(conn, old, new)
        old, new = normalize_category(old), normalize_category(new)
    message = f"Merged '{old}' into '{new}'." if merged else f"Renamed '{old}' to '{new}'."
    console.print(escape(message))


@budget_app.command("set")
def budget_set(
    category: CategoryArgument,
    amount: Annotated[str, typer.Argument(help="Monthly limit, e.g. 1500.")],
    currency: CurrencyOption = None,
) -> None:
    """Set the monthly budget for a category. It applies to every month."""
    with _session() as (config, conn):
        limit = Money.parse(amount, currency or config.base_currency)
        is_new = category_id(conn, category, create=False) is None
        set_budget(conn, category, limit)
        name = normalize_category(category)
    console.print(f"Budget for {escape(name)}: {limit} per month.")
    if is_new:
        # Usually a typo; a budget on an unused category never warns.
        err_console.print(f"Note: '{escape(name)}' is a new category with no expenses yet.")


@budget_app.command("remove")
def budget_remove(category: CategoryArgument) -> None:
    """Remove the budget for a category."""
    with _session() as (_, conn):
        remove_budget(conn, category)
    console.print(f"Removed the budget for {escape(normalize_category(category))}.")


@budget_app.command("show")
def budget_show(month: MonthOption = None) -> None:
    """Compare spending with budgets for a month (default: this month)."""
    with _session() as (config, conn):
        month_start = _month_or_current(month)
        statuses = budget_statuses(conn, month_start, load_rates(config.rates_path))
    if not statuses:
        console.print("No budgets yet. Try: spendwise budget set groceries 1500")
        return

    table = Table(title=f"Budgets for {month_start:%B %Y}", box=box.SIMPLE_HEAD)
    table.add_column("Category")
    table.add_column("Budget", justify="right")
    table.add_column("Spent", justify="right")
    table.add_column("Left", justify="right")
    table.add_column("Used", justify="right")
    table.add_column("")
    styles = {"ok": "[green]ok[/green]", "near": "[yellow]near[/yellow]", "over": "[red]over[/red]"}
    for status in statuses:
        table.add_row(
            escape(status.category),
            str(status.limit),
            status.spent.format(),
            status.remaining.format(),
            f"{status.used:.0%}",
            styles[status.state],
        )
    console.print(table)


@recurring_app.command("add")
def recurring_add(
    amount: Annotated[str, typer.Argument(help="Amount each time, e.g. 4200.")],
    category: CategoryArgument,
    every: Annotated[Every, typer.Option("--every", "-e", help="How often.")] = Every.month,
    start: Annotated[
        str | None, typer.Option("--start", "-s", help="First date, YYYY-MM-DD. Default: today.")
    ] = None,
    currency: CurrencyOption = None,
    note: Annotated[str, typer.Option("--note", "-n", help="Free text, e.g. the landlord.")] = "",
) -> None:
    """Add an expense that repeats every week or month from a start date."""
    with _session() as (config, conn):
        money = Money.parse(amount, currency or config.base_currency)
        start_on = parse_date(start) if start else _today()
        rule_id = add_recurring(conn, money, category, note.strip(), every, start_on)
        # A start date in the past fills in the expenses that were already due.
        added = add_due(conn, _today())
        rule = get_recurring(conn, rule_id)
    text = f"Added recurring #{rule.id}: {rule.money} {rule.category} every {rule.every}"
    text += f" from {rule.start_on}" + (f" ({rule.note})." if rule.note else ".")
    console.print(escape(text))
    if added:
        console.print(f"Added {_count(len(added), 'expense')} for dates up to today.")
    console.print(f"Next on {rule.next_on}.")


@recurring_app.command("list")
def recurring_list() -> None:
    """Show recurring expenses and when each is next due."""
    with _session() as (_, conn):
        rules = list_recurring(conn)
    if not rules:
        console.print("No recurring expenses. Try: spendwise recurring add 4200 rent")
        return
    table = Table(box=box.SIMPLE_HEAD)
    table.add_column("ID", justify="right")
    table.add_column("Every")
    table.add_column("Next")
    table.add_column("Category")
    table.add_column("Amount", justify="right")
    table.add_column("")
    table.add_column("Note")
    for rule in rules:
        table.add_row(
            str(rule.id),
            rule.every,
            rule.next_on.isoformat(),
            escape(rule.category),
            rule.money.format(),
            rule.money.currency,
            escape(rule.note),
        )
    console.print(table)


@recurring_app.command("remove")
def recurring_remove(
    rule_id: Annotated[int, typer.Argument(help="ID shown by `spendwise recurring list`.")],
) -> None:
    """Stop a recurring expense. Expenses it already added are kept."""
    with _session() as (_, conn):
        rule = remove_recurring(conn, rule_id)
    console.print(
        escape(f"Removed recurring #{rule.id}: {rule.money} {rule.category} every {rule.every}.")
    )
    if rule.added:
        console.print(f"Kept the {_count(rule.added, 'expense')} it added.")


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
    _warn_if_rates_are_old(config, rates)


@rates_app.command("update")
def rates_update(
    timeout: Annotated[float, typer.Option(help="Seconds to wait for the server.")] = 10.0,
) -> None:
    """Fetch current rates from open.er-api.com. Keeps the old file if offline."""
    with _user_errors():
        config = load_config()
        current = load_rates(config.rates_path)
        try:
            fresh, unusable = fetch_rates(current.base, timeout=timeout)
        except RatesError as exc:
            err_console.print(f"Could not update rates: {escape(str(exc))}")
            err_console.print(f"Keeping the existing rates from {current.as_of}.")
            raise typer.Exit(1) from None
        # Keep any currency the user added by hand that the API does not know about.
        merged = Rates(fresh.base, fresh.as_of, current.per_base | fresh.per_base, fresh.source)
        save_rates(merged, config.rates_path)
    console.print(f"Updated {_count(len(fresh.per_base), 'rate')}, as of {fresh.as_of}.")
    if unusable:
        err_console.print(f"Skipped {len(unusable)} with no usable rate: {', '.join(unusable)}.")
    kept = sorted(set(current.per_base) - set(fresh.per_base))
    if kept:
        err_console.print(
            f"Not in the response, so left as they were: {', '.join(kept)}."
            " Check them in rates.toml."
        )


@app.command("config")
def show_config() -> None:
    """Show where spendwise keeps its files."""
    with _user_errors():
        config = load_config()
    console.print(f"Folder:        {config.home}")
    console.print(f"Database:      {config.db_path}")
    console.print(f"Rates file:    {config.rates_path}")
    console.print(f"Base currency: {config.base_currency}")
