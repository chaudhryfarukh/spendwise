# Changelog

Notable changes to spendwise. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-12-20

### Added

- Tags on expenses: `--tag` on `add` and `edit` (`--untag` removes one), and as a
  filter on `list`, `report` and `export`. Exported CSV files have a `tags`
  column, and `import` reads it.
- `spendwise search TEXT` finds expenses by their note, ignoring case in any
  script.
- Recurring expenses, weekly or monthly: `spendwise recurring add`, `list` and
  `remove`. Expenses that have come due are added once each, at the start of any
  command.
- `report --compare` shows the previous month and the change per category.
- `--json` on `list`, `search` and `report`.
- Shell completion through `--install-completion`, including category names from
  the database.
- `import` picks the CSV format from the header row when `--format` is not given,
  and refuses to guess when more than one format fits.
- `report` and `rates show` warn when they use exchange rates older than
  `rates_max_age_days` (30 by default; 0 turns the warning off).

### Changed

- Existing databases get two new tables (tags and recurring rules) through
  migrations that run on the first command after upgrading.
- The package version is read from `src/spendwise/__init__.py` only.

### Fixed

- `rates update` no longer fails because the API sent one unusable rate. It
  updates the rest, lists the currencies it skipped, and lists the rates in
  `rates.toml` that the response did not include. A response for a different
  base currency is rejected.
- Messages use the singular for a count of one ("1 expense", "1 credit").

## [0.1.0] - 2026-12-20

First release: expenses in a local SQLite file, amounts as integer minor units,
multi-currency monthly reports, monthly budgets with warnings, bank statement CSV
import with duplicate detection, CSV export, and a user-owned rates file with an
optional online refresh.

[0.2.0]: https://github.com/chaudhryfarukh/spendwise/compare/cd2c6bf...v0.2.0
[0.1.0]: https://github.com/chaudhryfarukh/spendwise/tree/cd2c6bf
