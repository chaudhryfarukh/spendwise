# spendwise

[![CI](https://github.com/chaudhryfarukh/spendwise/actions/workflows/ci.yml/badge.svg)](https://github.com/chaudhryfarukh/spendwise/actions/workflows/ci.yml)

A command-line expense tracker for people who spend in more than one currency.
It keeps expenses in a local SQLite file, imports bank statement CSVs, warns when
a category goes over its monthly budget, and prints a monthly report converted
into one currency.

Most budgeting apps assume one bank and one currency. Spreadsheets work until
every bank exports its CSV a little differently and you have riyals, dirhams and
dollars in the same month. spendwise is a small tool for that: no account and no
sync. Your data is a file on your own machine.

## Install

Needs Python 3.11 or newer.

```bash
git clone https://github.com/chaudhryfarukh/spendwise.git
cd spendwise
python -m venv .venv
source .venv/bin/activate
pip install -e .
spendwise --help
```

On first run spendwise creates `config.toml` and a starter `rates.toml` in your
config folder (`~/.config/spendwise` on Linux; `spendwise config` prints the
paths). To try it without touching real data, point it at a scratch folder:

```bash
export SPENDWISE_HOME=$(mktemp -d)
```

Tab completion for bash, zsh, fish and PowerShell comes from Typer:

```bash
spendwise --install-completion   # then open a new shell
spendwise --show-completion      # or print the script and install it yourself
```

Besides commands and options, it completes category names from your own
database (`spendwise add 12 gr<TAB>`). A name with a space in it still needs
quotes around it.

## Usage

Everything below is real output, from one run on 2026-12-20 (recurring expenses
depend on the date) with `base_currency = "SAR"` and the config shown in
[Importing bank statements](#importing-bank-statements). The terminal was 100
columns wide.

### Adding and listing expenses

Amounts default to the base currency. Categories are created on first use and
matched case-insensitively.

```text
$ spendwise add 45.50 groceries --note "Tamimi" --date 2026-12-03
Added #1 2026-12-03 45.50 SAR groceries (Tamimi)

$ spendwise add 12 coffee --currency USD --date 2026-12-04 --note "Airport"
Added #2 2026-12-04 12.00 USD coffee (Airport)

$ spendwise add 10.005 coffee
error: SAR has 2 decimal places, got '10.005'
```

After importing the two sample statements in `examples/`:

```text
$ spendwise list --month 2026-12

  ID   Date         Category          Amount         Note
 ───────────────────────────────────────────────────────────────────────────────────
   3   2026-12-01   rent            4,200.00   SAR   RENT DECEMBER - STANDING ORDER
   4   2026-12-02   groceries         386.40   SAR   CARREFOUR HYPERMARKET RIYADH
  11   2026-12-02   groceries         214.30   SAR   PANDA RETAIL CO
   1   2026-12-03   groceries          45.50   SAR   Tamimi
   5   2026-12-03   transport          27.50   SAR   CAREEM RIDE
   6   2026-12-03   transport          27.50   SAR   CAREEM RIDE
   2   2026-12-04   coffee             12.00   USD   Airport
   7   2026-12-05   eating out         46.00   SAR   مطعم البيك
  12   2026-12-06   shopping          149.00   SAR   JARIR BOOKSTORE
  13   2026-12-06   transport          31.25   SAR   CAREEM RIDE
   8   2026-12-07   bills             230.00   SAR   STC BILL PAYMENT
   9   2026-12-09   groceries         512.85   SAR   TAMIMI MARKETS
  14   2026-12-10   shopping        1,249.00   SAR   AMAZON.SA
  10   2026-12-14   subscriptions      56.99   SAR   NETFLIX.COM

14 expenses, total 7,176.29 SAR, 12.00 USD
```

`list` also takes `--category`, `--currency`, `--tag` and `--limit`. `edit ID --amount ...`
changes fields of an expense, `delete ID` removes one (it asks first unless you pass
`--yes`), and `categories rename OLD NEW` renames a category. If NEW already exists,
the two are merged.

### Importing bank statements

```text
$ spendwise import examples/statement-signed.csv --dry-run
Detected the 'signed' format from the header.
Would import 8 expenses from statement-signed.csv.
Skipped 2 credits (money in).

$ spendwise import examples/statement-signed.csv
Detected the 'signed' format from the header.
Imported 8 expenses from statement-signed.csv.
Skipped 2 credits (money in).

$ spendwise import examples/statement-signed.csv
Detected the 'signed' format from the header.
Imported 0 expenses from statement-signed.csv.
Skipped 8 already imported, 2 credits (money in).

$ spendwise import examples/statement-custom.csv
Detected the 'mycard' format from the header.
Imported 4 expenses from statement-custom.csv.
Skipped 1 credit (money in).
```

spendwise picks the format whose column names all appear in the file's header
row, looking past each format's `skip_lines`. If no format fits, or more than one
does (say your own format has the same columns as `signed` but month-first
dates), it stops and asks for `--format NAME` instead of guessing.

Built-in formats:

| `--format`     | Columns                                    | Notes                                           |
|----------------|--------------------------------------------|-------------------------------------------------|
| `spendwise`    | date, amount, currency, category, note     | What `export` writes; optional `tags` column    |
| `signed`       | Date, Description, Amount                  | `31/12/2026` dates, spending as negative numbers |
| `debit-credit` | Date, Description, Debit, Credit           | `31/12/2026` dates, only debits are imported    |

Any other layout goes in `config.toml`. This is the config used for the run above.
The `mycard` format reads `examples/statement-custom.csv`, which has three lines
before the header, semicolons and decimal commas (`1.249,00`):

```toml
base_currency = "SAR"

# Substring of the description -> category, case-insensitive, first match wins.
[category_rules]
"carrefour" = "groceries"
"tamimi" = "groceries"
"panda" = "groceries"
"careem" = "transport"
"rent" = "rent"
"stc" = "bills"
"netflix" = "subscriptions"
"jarir" = "shopping"
"amazon" = "shopping"
"البيك" = "eating out"

[import_formats.mycard]
skip_lines = 3
delimiter = ";"
decimal_comma = true
date = "Transaction Date"
date_format = "%d/%m/%Y"
debit = "Debit"            # or `amount = "..."` for a single signed column
description = "Narrative"
```

Other keys: `category` and `currency` (column names), and `expenses_negative`
(set it to `false` if your bank shows spending as positive numbers). Use
`--encoding cp1256` for older Arabic Windows exports.

If any row fails to parse, nothing is imported and the bad rows are listed with
their line numbers. `--skip-invalid` imports the rest anyway.

### Budgets

A budget is a monthly limit for one category. Spending in other currencies is
converted into the budget's currency.

```text
$ spendwise budget set groceries 1200
Budget for groceries: 1,200.00 SAR per month.

$ spendwise budget set "eating out" 300
Budget for eating out: 300.00 SAR per month.

$ spendwise add 60 groceries --date 2026-12-16 --note "Danube"
Added #15 2026-12-16 60.00 SAR groceries (Danube)
Over budget: groceries 1,219.05 of 1,200.00 SAR in December 2026 (102%).

$ spendwise budget show --month 2026-12
                   Budgets for December 2026

  Category           Budget      Spent     Left   Used
 ─────────────────────────────────────────────────────────────
  eating out     300.00 SAR      46.00   254.00    15%   ok
  groceries    1,200.00 SAR   1,219.05   -19.05   102%   over
```

`add` also warns at 80% ("Close to budget").

### Monthly report

```text
$ spendwise report --month 2026-12
                        December 2026 in SAR

  Category          Amount   Share
 ───────────────────────────────────────────────────────────────────
  rent            4,200.00   57.7%   ██████████████████████████████
  shopping        1,398.00   19.2%   ██████████
  groceries       1,219.05   16.7%   █████████
  bills             230.00    3.2%   ██
  transport          86.25    1.2%   █
  subscriptions      56.99    0.8%   █
  eating out         46.00    0.6%   █
  coffee             45.00    0.6%   █

  Total           7,281.29    100%

Converted from USD using rates as of 2026-12-20.
```

`--currency USD` prints the same report in dollars.

### Exchange rates

Rates live in `rates.toml`, as units of each currency per one unit of the base
(USD by default). You can edit it by hand (`spendwise config` shows where it is),
and it works offline. Any ISO code works once it has a rate. A currency without
one is an error, never a silent zero.

```text
$ spendwise rates show

  Currency   Per 1 USD
 ──────────────────────
  AED           3.6725
  CAD             1.38
  EUR             0.86
  GBP             0.75
  SAR             3.75

As of 2026-12-20, source: approximate starter values bundled with spendwise
```

`spendwise rates update` fetches current rates from
[open.er-api.com](https://www.exchangerate-api.com) (free, no key) and rewrites the
file. Rates you added by hand that the API does not know are kept. If the API
cannot be reached, the command prints the reason, says it is keeping the
existing rates, and exits without touching the file. A response with a few bad
values (a `null` for a currency the provider stopped quoting) still updates the
rest; spendwise names the currencies it skipped and the ones it left as they were.

When `report` has to convert with rates older than 30 days, it says so on
stderr. With `as_of` set back to 2026-11-05 in `rates.toml`:

```text
$ spendwise report --month 2026-12 > /dev/null
Exchange rates are 45 days old (as of 2026-11-05); run 'spendwise rates update'.
```

Change the limit with `rates_max_age_days` in `config.toml`; 0 turns it off.

### Export

```text
$ spendwise export --month 2026-12 --category transport
date,amount,currency,category,note,tags
2026-12-03,27.50,SAR,transport,CAREEM RIDE,
2026-12-03,27.50,SAR,transport,CAREEM RIDE,
2026-12-06,31.25,SAR,transport,CAREEM RIDE,
```

`--output FILE` writes to a file. `--excel` adds a byte order mark so Excel shows
Arabic text correctly. `--tag` exports one tag. The output can be read back with
`import`, tags included. The `tags` column is optional on import, so files
exported by spendwise 0.1 still import.

### Tags

A category says what the money was for; a tag groups expenses across categories,
such as one trip or one client. Tags are single words. `--tag` can be repeated,
and `edit` adds tags with `--tag` and removes them with `--untag`.

```text
$ spendwise add 380 hotel --date 2026-12-17 --note "Jeddah Hilton" --tag work --tag jeddah
Added #16 2026-12-17 380.00 SAR hotel (Jeddah Hilton) tags: jeddah, work

$ spendwise add 85 "eating out" --date 2026-12-17 --note "Al Baik" --tag jeddah
Added #17 2026-12-17 85.00 SAR eating out (Al Baik) tags: jeddah

$ spendwise add 40 transport --date 2026-12-18 --note "Careem to airport"
Added #18 2026-12-18 40.00 SAR transport (Careem to airport)

$ spendwise edit 18 --tag jeddah --tag work
Updated #18 2026-12-18 40.00 SAR transport (Careem to airport) tags: jeddah, work

$ spendwise list --tag jeddah

  ID   Date         Category     Amount         Note                Tags
 ───────────────────────────────────────────────────────────────────────────────
  16   2026-12-17   hotel        380.00   SAR   Jeddah Hilton       jeddah work
  17   2026-12-17   eating out    85.00   SAR   Al Baik             jeddah
  18   2026-12-18   transport     40.00   SAR   Careem to airport   jeddah work

3 expenses, total 505.00 SAR

$ spendwise report --month 2026-12 --tag work
               December 2026 in SAR tagged work

  Category    Amount   Share
 ─────────────────────────────────────────────────────────────
  hotel       380.00   90.5%   ██████████████████████████████
  transport    40.00    9.5%   ███

  Total       420.00    100%
```

### Search

`search` finds expenses whose note contains some text, ignoring case in any
script, so `careem` finds `CAREEM RIDE`. It takes `--month` and `--limit` like
`list`.

```text
$ spendwise search careem

  ID   Date         Category    Amount         Note                Tags
 ──────────────────────────────────────────────────────────────────────────────
   5   2026-12-03   transport    27.50   SAR   CAREEM RIDE
   6   2026-12-03   transport    27.50   SAR   CAREEM RIDE
  13   2026-12-06   transport    31.25   SAR   CAREEM RIDE
  18   2026-12-18   transport    40.00   SAR   Careem to airport   jeddah work

4 expenses, total 126.25 SAR
```

### Recurring expenses

A recurring expense repeats every month (the default) or every week from a start
date. Whenever a spendwise command runs, the ones that have come due are added as
ordinary expenses, so `list`, `report` and budgets see them. A start date in the
past fills in the months already gone.

```text
$ spendwise recurring add 199 gym --start 2026-10-05 --note "Fitness Time"
Added recurring #1: 199.00 SAR gym every month from 2026-10-05 (Fitness Time).
Added 3 expenses for dates up to today.
Next on 2027-01-05.

$ spendwise recurring add 56.99 subscriptions --start 2027-01-14 --note "NETFLIX.COM"
Added recurring #2: 56.99 SAR subscriptions every month from 2027-01-14 (NETFLIX.COM).
Next on 2027-01-14.

$ spendwise recurring list

  ID   Every   Next         Category        Amount         Note
 ───────────────────────────────────────────────────────────────────────
   1   month   2027-01-05   gym             199.00   SAR   Fitness Time
   2   month   2027-01-14   subscriptions    56.99   SAR   NETFLIX.COM

$ spendwise list --category gym

  ID   Date         Category   Amount         Note
 ──────────────────────────────────────────────────────────
  19   2026-10-05   gym        199.00   SAR   Fitness Time
  20   2026-11-05   gym        199.00   SAR   Fitness Time
  21   2026-12-05   gym        199.00   SAR   Fitness Time

3 expenses, total 597.00 SAR
```

A rule that starts on the 29th to 31st lands on the last day of shorter months.
Deleting one of the added expenses (a month you skipped) does not bring it back.
`recurring remove ID` stops a rule and keeps the expenses it already added.

### Comparing months

`report --compare` puts the month before next to the one you asked for, with the
change per category. After adding a few November expenses by hand:

```text
$ spendwise add 4200 rent --date 2026-11-01 --note "RENT NOVEMBER - STANDING ORDER"
Added #22 2026-11-01 4,200.00 SAR rent (RENT NOVEMBER - STANDING ORDER)

$ spendwise add 820.40 groceries --date 2026-11-14 --note "CARREFOUR HYPERMARKET RIYADH"
Added #23 2026-11-14 820.40 SAR groceries (CARREFOUR HYPERMARKET RIYADH)

$ spendwise add 310 shopping --date 2026-11-27 --note "AMAZON.SA"
Added #24 2026-11-27 310.00 SAR shopping (AMAZON.SA)

$ spendwise report --month 2026-12 --compare
        December 2026 against November 2026 in SAR

  Category        Dec 2026   Nov 2026      Change
 ─────────────────────────────────────────────────────────
  rent            4,200.00   4,200.00        0.00      0%
  shopping        1,398.00     310.00   +1,088.00   +351%
  groceries       1,219.05     820.40     +398.65    +49%
  hotel             380.00       0.00     +380.00     new
  bills             230.00       0.00     +230.00     new
  gym               199.00     199.00        0.00      0%
  eating out        131.00       0.00     +131.00     new
  transport         126.25       0.00     +126.25     new
  subscriptions      56.99       0.00      +56.99     new
  coffee             45.00       0.00      +45.00     new

  Total           7,985.29   5,529.40   +2,455.89    +44%

Converted from USD using rates as of 2026-12-20.
```

Categories with spending only in the earlier month are listed last, at 0.00.
`--compare` works with `--currency` and `--tag` as well.

### JSON output

`list`, `search` and `report` take `--json`, for scripts and `jq`. Amounts are
strings, so `0.10` stays `0.10` in any language; shares are numbers rounded to
four places. Notices such as "Added 2 recurring expenses" go to stderr and never
mix with the JSON.

```text
$ spendwise report --month 2026-12 --tag jeddah --json
{
  "month": "2026-12",
  "currency": "SAR",
  "tag": "jeddah",
  "total": "505.00",
  "categories": [
    {
      "category": "hotel",
      "amount": "380.00",
      "share": 0.7525
    },
    {
      "category": "eating out",
      "amount": "85.00",
      "share": 0.1683
    },
    {
      "category": "transport",
      "amount": "40.00",
      "share": 0.0792
    }
  ],
  "converted_from": [],
  "rates_as_of": "2026-12-20"
}
```

With `--compare`, each category also has `previous`, `change` and
`change_ratio` (`null` when the category is new), and the report has
`previous_month` and `previous_total`.

## Configuration

| Setting                     | Where                                          |
|-----------------------------|------------------------------------------------|
| Config folder               | `SPENDWISE_HOME`, else the OS config folder    |
| Base currency               | `base_currency` in config, or `SPENDWISE_BASE_CURRENCY` |
| Database file               | `db_path` in config, or `SPENDWISE_DB`         |
| Rates file                  | `rates_path` in config                         |
| Category rules, CSV formats | `[category_rules]`, `[import_formats.NAME]`    |
| Warn about old rates after  | `rates_max_age_days` in config (30; 0 is off)  |

Relative paths in `config.toml` are resolved against the config folder.

## How it fits together

```mermaid
flowchart LR
    CLI["cli.py<br/>Typer + Rich"] --> CSV[csvio.py]
    CLI --> BUD[budgets.py]
    CLI --> REP[report.py]
    CLI --> REC[recurring.py]
    CSV --> EXP[expenses.py]
    REC --> EXP
    BUD --> EXP
    REP --> EXP
    EXP --> DB[("SQLite<br/>db.py")]
    BUD --> RATES[rates.py]
    REP --> RATES
    RATES --> FILE[rates.toml]
    RATES -. rates update .-> API[open.er-api.com]
```

```text
src/spendwise/
  cli.py        commands and tables; one transaction per command
  money.py      Money type: integer minor units, strict parsing
  rates.py      rates.toml, currency conversion, online refresh
  db.py         SQLite connection and migrations
  expenses.py   expense, tag and category queries
  recurring.py  recurring rules and adding the expenses that came due
  budgets.py    monthly budgets and their status
  report.py     monthly summary and the text bar chart
  csvio.py      CSV formats and their detection, duplicate checks on import, export
  config.py     config.toml and environment overrides
  errors.py     errors shown to the user without a traceback
tests/          pytest; CLI tests use Typer's CliRunner on a temp folder
examples/       two sample bank statements
```

## Design notes

- **Money is an integer of minor units** (halalas, fils, cents) plus a currency
  code. Amounts are parsed straight from text into integers, so a float never
  touches money. Conversion uses `Decimal` and rounds once, with banker's
  rounding, when it lands in the target currency.
- **Rates come from a file, not from an API call.** Reports work offline, give
  the same answer twice, and you can pin a rate yourself (SAR and AED are pegged
  to the dollar). The cost is that the rates can be stale. `rates show` prints the
  date, and `report` and `rates show` warn when a conversion used rates older than
  `rates_max_age_days` (30 by default).
- **Plain `sqlite3`, no ORM.** There are five tables. The migrations are a list of
  SQL strings and a `schema_migrations` table. That is enough for this size, and
  each migration is easy to read.
- **One command, one transaction.** A failed import or a crash halfway leaves the
  database as it was. `import --dry-run` runs the real import and then rolls back,
  so its counts are exact.
- **Re-importing is safe.** Each imported row stores a hash of date, amount,
  currency, description and how many identical rows came before it in the same
  file. Two identical coffees on one day both import, and importing the same
  statement again, or one that overlaps it, adds only the new rows.
- **A recurring rule counts, it does not search.** Each rule stores how many
  expenses it has added. Looking for an existing expense on the due date instead
  would bring back an occurrence you deleted on purpose, and would break as soon
  as you edited its date or amount. Adding them happens in its own transaction at
  the start of every command rather than on a timer, so there is no background
  process to install.

## Known limitations

- There is one rate per currency, with no history. A report for last March uses
  today's `rates.toml`.
- Budgets are the same every month. There is no per-month override and no rollover.
- An expense typed in by hand, or added by a recurring rule, and later imported
  from a statement shows up twice. Duplicate detection only covers imports.
- Credits (salary, refunds) are skipped on import. spendwise tracks spending, not
  income.
- Category rules are plain substring matches.
- Recurring expenses are added when they come due and a command runs. A report
  for next month does not include the rent that is not due yet, and a rule cannot
  carry tags.
- Search looks at notes only, and it does not treat Arabic letter variants such
  as `أ` and `ا`, or `ة` and `ه`, as the same letter.
- Only `report` and `rates show` warn about old rates; `budget show` and the
  budget check in `add` convert without a warning.
- It is meant for one person on one machine. Two commands running at the same
  time rely on SQLite's file locking.

## What I learned

- **Not every currency has two decimals.** I started from "store cents as an int",
  then found that KWD, BHD and OMR have three decimal places and JPY has none. The
  number of digits now comes from a small ISO 4217 table.
- **A wrong number is worse than an error.** Banks write `1,234.50`, `(45.00)`,
  `45.00-` and `1.234,50`. Parsed with the wrong settings, `12,50` quietly becomes
  1250. The parser rejects badly grouped numbers instead of guessing. For the same
  reason, every CSV format names its date format: `01/02/2026` is never guessed.
- **CSV has more edge cases than I expected.** An unquoted `-12,50` in a
  comma-separated file splits into two cells, and `csv.DictReader` puts the extra
  one under a `None` key, so the row would have imported as 12.00. Excel also needs
  a byte order mark to show Arabic correctly, and reading with `utf-8-sig` strips it.
- **`sqlite3.executescript()` commits first and does not run inside a
  transaction.** A failing migration could have left half a schema. The
  `BEGIN`/`COMMIT` now lives inside the script, and a test checks that a broken
  migration leaves nothing behind.
- **Order of rounding matters.** Converting 0.01 USD three times and adding gives
  0.12 SAR. Adding first and converting once gives 0.11. Reports and budgets sum
  per currency in SQL and convert each total once.
- **SQLite's `LIKE` and `lower()` only fold ASCII.** `LIKE 'café'` does not
  match `CAFÉ`. Search registers a small Python function that applies Unicode
  normalisation (NFKC) and `casefold()`, and uses `instr()` instead of `LIKE` so
  that `50%` is not a wildcard.
- **Python's `sqlite3` starts a transaction at the first `INSERT`, not at the
  `SELECT` before it.** In a threading test, four commands started together each
  read the same recurring rule, and each added all twelve expenses that were due.
  Adding due expenses now begins with `BEGIN IMMEDIATE`, which takes the write
  lock before reading, so the other commands wait and then find nothing to add.
- **Rich treats `[text]` as markup**, so a note like `[gift]` would vanish from a
  table. Anything the user typed is escaped before printing.

## Next steps

- Store the rate used with each expense, so old reports don't change when rates do.
- Undo the last import (needs an import batch table).
- Spot an imported row that matches a recurring or hand-typed expense.

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
mypy
pytest
```

Tests never touch the network: a fixture blocks sockets, and the rates API is
replaced with fakes for both the online and offline cases. CI runs the same
steps on Python 3.11, 3.12 and 3.13. Changes per release are in
[CHANGELOG.md](CHANGELOG.md).

## License

MIT
