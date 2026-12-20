"""Exchange rates from a TOML file the user owns, with an optional online refresh."""

from __future__ import annotations

import http.client
import json
import os
import tomllib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from spendwise.errors import RatesError, SpendwiseError
from spendwise.money import Money, currency_code

# Free, no API key. Their terms ask for attribution, which `rates show` prints.
RATES_URL = "https://open.er-api.com/v6/latest/{base}"


@dataclass(frozen=True)
class Rates:
    base: str
    as_of: date
    # Units of each currency that one unit of `base` buys.
    per_base: dict[str, Decimal]
    source: str = ""

    def rate(self, currency: str) -> Decimal:
        if currency == self.base:
            return Decimal(1)
        try:
            return self.per_base[currency]
        except KeyError:
            raise RatesError(
                f"no exchange rate for {currency}; add it to the rates file "
                "or run 'spendwise rates update'"
            ) from None

    def convert(self, money: Money, currency: str) -> Money:
        if money.currency == currency:
            return money
        # Every pair goes through the base currency, so one table covers all of them.
        amount = money.amount / self.rate(money.currency) * self.rate(currency)
        return Money.from_decimal(amount, currency)


def _positive_decimal(value: Any, where: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | Decimal | str):
        raise RatesError(f"{where}: expected a number, got {value!r}")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise RatesError(f"{where}: expected a number, got {value!r}") from None
    if not number.is_finite() or number <= 0:
        raise RatesError(f"{where}: rate must be positive, got {value!r}")
    return number


def _parse_rates(raw: Any, where: str) -> dict[str, Decimal]:
    if not isinstance(raw, dict):
        raise RatesError(f"{where}: missing [rates] table")
    try:
        return {
            currency_code(code): _positive_decimal(value, f"{where}: {code}")
            for code, value in raw.items()
        }
    except SpendwiseError as exc:
        raise RatesError(str(exc)) from None


def load_rates(path: Path) -> Rates:
    try:
        # parse_float=Decimal keeps "3.6725" exact instead of going through a float.
        data = tomllib.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
    except FileNotFoundError:
        raise RatesError(f"rates file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise RatesError(f"{path}: {exc}") from None

    as_of = data.get("as_of")
    if isinstance(as_of, datetime):
        as_of = as_of.date()
    if not isinstance(as_of, date):
        raise RatesError(f"{path}: as_of must be a date like 2026-12-01")
    try:
        base = currency_code(str(data.get("base", "")))
    except SpendwiseError as exc:
        raise RatesError(f"{path}: base: {exc}") from None
    per_base = _parse_rates(data.get("rates"), str(path))
    per_base.pop(base, None)
    return Rates(base, as_of, per_base, str(data.get("source", "")))


def save_rates(rates: Rates, path: Path) -> None:
    lines = [
        "# Exchange rates: how many units of each currency one unit of `base` buys.",
        "# Edit by hand, or run `spendwise rates update` to fetch current rates.",
        f"base = {json.dumps(rates.base)}",
        f"as_of = {rates.as_of.isoformat()}",
        f"source = {json.dumps(rates.source)}",
        "",
        "[rates]",
        *(f"{code} = {value:f}" for code, value in sorted(rates.per_base.items())),
    ]
    # Write to a temporary file and swap it in, so a crash never leaves half a file.
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _usable_rates(raw: dict[Any, Any], base: str) -> tuple[dict[str, Decimal], list[str]]:
    """Valid rates from an API response, and the codes that had to be left out."""
    usable: dict[str, Decimal] = {}
    unusable: list[str] = []
    for code, value in raw.items():
        try:
            usable[currency_code(str(code))] = _positive_decimal(value, str(code))
        except SpendwiseError:
            unusable.append(str(code))
    usable.pop(base, None)
    return usable, sorted(unusable)


def fetch_rates(base: str, *, timeout: float = 10.0) -> tuple[Rates, list[str]]:
    """Current rates from the API, and the currencies it sent without a usable rate.

    One bad value (a null for a currency the provider has stopped quoting) should not
    block an update of all the others, so those are skipped and reported instead.
    """
    url = RATES_URL.format(base=base)
    host = urlsplit(url).hostname
    try:
        with urlopen(url, timeout=timeout) as response:
            payload = json.loads(response.read(), parse_float=Decimal)
    except URLError as exc:
        raise RatesError(f"could not reach {host}: {exc.reason}") from None
    except (OSError, http.client.HTTPException) as exc:
        raise RatesError(f"could not reach {host}: {exc}") from None
    except ValueError:
        raise RatesError(f"{host} returned something that is not JSON") from None

    if not isinstance(payload, dict) or payload.get("result") != "success":
        detail = payload.get("error-type", "unknown error") if isinstance(payload, dict) else ""
        raise RatesError(f"{host} refused the request: {detail}")
    if payload.get("base_code", base) != base:
        raise RatesError(f"{host} sent rates for {payload['base_code']!r} instead of {base}")
    try:
        as_of = datetime.fromtimestamp(payload["time_last_update_unix"], UTC).date()
    except (KeyError, TypeError, ValueError):
        raise RatesError(f"{host} response has no usable timestamp") from None
    raw = payload.get("rates")
    if not isinstance(raw, dict):
        raise RatesError(f"{host} response has no rates")
    per_base, unusable = _usable_rates(raw, base)
    if not per_base:
        raise RatesError(f"{host} response has no usable rates")
    return Rates(base, as_of, per_base, "https://www.exchangerate-api.com"), unusable
