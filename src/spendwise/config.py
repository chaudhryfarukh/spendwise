"""Settings from config.toml in the spendwise home folder."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import typer

from spendwise.errors import ConfigError, SpendwiseError
from spendwise.money import currency_code

# SPENDWISE_HOME moves the whole folder (config, rates, database); the other two
# override single settings, which is handy for trying things on a scratch database.
HOME_ENV = "SPENDWISE_HOME"
DB_ENV = "SPENDWISE_DB"
BASE_CURRENCY_ENV = "SPENDWISE_BASE_CURRENCY"

DEFAULT_CONFIG = """\
# spendwise settings. Relative paths are resolved against this folder.

# Currency for reports, and the default for new expenses and budgets.
base_currency = "USD"

db_path = "spendwise.db"
rates_path = "rates.toml"

# Warn when a report converts with rates older than this many days. 0 turns it off.
rates_max_age_days = 30

# When importing bank statements, pick a category from the description.
# Keys match case-insensitively anywhere in the description; first match wins.
[category_rules]
# "carrefour" = "groceries"
# "careem" = "transport"

# Extra CSV layouts for `spendwise import --format NAME`. See the README.
# [import_formats.mybank]
# date = "Posting Date"
# date_format = "%d/%m/%Y"
# amount = "Amount"
# description = "Details"
"""


@dataclass(frozen=True)
class Config:
    home: Path
    base_currency: str
    db_path: Path
    rates_path: Path
    category_rules: dict[str, str] = field(default_factory=dict)
    import_formats: dict[str, dict[str, Any]] = field(default_factory=dict)
    rates_max_age_days: int = 30


def home_dir() -> Path:
    override = os.environ.get(HOME_ENV)
    if override:
        return Path(override).expanduser()
    return Path(typer.get_app_dir("spendwise"))


def load_config(home: Path | None = None) -> Config:
    """Read config.toml, writing a commented default and starter rates on first run."""
    home = home or home_dir()
    home.mkdir(parents=True, exist_ok=True)
    path = home / "config.toml"
    if not path.exists():
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")

    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None

    base = os.environ.get(BASE_CURRENCY_ENV) or str(data.get("base_currency", "USD"))
    try:
        base = currency_code(base)
    except SpendwiseError as exc:
        raise ConfigError(f"base_currency: {exc}") from None

    rules = data.get("category_rules", {})
    if not isinstance(rules, dict) or not all(isinstance(v, str) for v in rules.values()):
        raise ConfigError(f"{path}: category_rules must map text to a category name")
    formats = data.get("import_formats", {})
    if not isinstance(formats, dict):
        raise ConfigError(f"{path}: import_formats must be a table")
    max_age = data.get("rates_max_age_days", 30)
    # bool is a subclass of int, and `true` is not a number of days.
    if isinstance(max_age, bool) or not isinstance(max_age, int) or max_age < 0:
        raise ConfigError(f"{path}: rates_max_age_days must be a whole number of days, 0 or more")

    db_path = os.environ.get(DB_ENV) or str(data.get("db_path", "spendwise.db"))
    config = Config(
        home=home,
        base_currency=base,
        # Joining an absolute path onto home leaves it unchanged.
        db_path=home / Path(db_path).expanduser(),
        rates_path=home / Path(str(data.get("rates_path", "rates.toml"))).expanduser(),
        category_rules={key.casefold(): value for key, value in rules.items()},
        import_formats=formats,
        rates_max_age_days=max_age,
    )
    if not config.rates_path.exists():
        starter = resources.files("spendwise").joinpath("default_rates.toml")
        config.rates_path.write_text(starter.read_text(encoding="utf-8"), encoding="utf-8")
    return config
