import io
import json
from datetime import date
from decimal import Decimal
from urllib.error import URLError

import pytest

from spendwise import rates as rates_module
from spendwise.errors import RatesError
from spendwise.money import Money
from spendwise.rates import Rates, fetch_rates, load_rates, save_rates

RATES = Rates(
    base="USD",
    as_of=date(2026, 12, 1),
    per_base={
        "SAR": Decimal("3.75"),
        "AED": Decimal("3.6725"),
        "GBP": Decimal("0.75"),
        "KWD": Decimal("0.307"),
        "JPY": Decimal("150"),
    },
)


def test_convert_to_and_from_base():
    assert RATES.convert(Money.parse("100", "USD"), "SAR") == Money.parse("375", "SAR")
    assert RATES.convert(Money.parse("375", "SAR"), "USD") == Money.parse("100", "USD")


def test_convert_between_two_non_base_currencies():
    # 100 AED -> 27.2294... USD -> 102.110... SAR
    assert RATES.convert(Money.parse("100", "AED"), "SAR") == Money.parse("102.11", "SAR")


def test_convert_same_currency_is_identity():
    money = Money.parse("12.34", "GBP")
    assert RATES.convert(money, "GBP") is money


def test_convert_respects_target_minor_units():
    assert RATES.convert(Money.parse("10", "USD"), "KWD") == Money.parse("3.070", "KWD")
    assert RATES.convert(Money.parse("10.01", "USD"), "JPY") == Money(1502, "JPY")


def test_missing_rate_names_the_currency():
    with pytest.raises(RatesError, match="no exchange rate for CAD"):
        RATES.convert(Money.parse("1", "CAD"), "SAR")


def test_bundled_starter_rates_load(tmp_path):
    from importlib import resources

    path = tmp_path / "rates.toml"
    path.write_text(resources.files("spendwise").joinpath("default_rates.toml").read_text())
    loaded = load_rates(path)
    assert loaded.base == "USD"
    assert loaded.per_base["SAR"] == Decimal("3.75")


def test_save_and_load_round_trip_keeps_exact_decimals(tmp_path):
    path = tmp_path / "rates.toml"
    original = Rates("USD", date(2026, 12, 1), {"AED": Decimal("3.6725"), "JPY": Decimal("150")})
    save_rates(original, path)
    assert load_rates(path) == original
    assert not (tmp_path / "rates.toml.tmp").exists()


def test_load_accepts_integers_and_quoted_numbers(tmp_path):
    path = tmp_path / "rates.toml"
    path.write_text('base = "usd"\nas_of = 2026-12-01\n[rates]\nJPY = 150\nsar = "3.75"\n')
    loaded = load_rates(path)
    assert loaded.base == "USD"
    assert loaded.per_base == {"JPY": Decimal(150), "SAR": Decimal("3.75")}


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('base = "USD"\nas_of = 2026-12-01\n[rates]\nSAR = -3.75\n', "must be positive"),
        ('base = "USD"\nas_of = 2026-12-01\n[rates]\nSAR = "abc"\n', "expected a number"),
        ('base = "USD"\nas_of = 2026-12-01\n[rates]\nSAR = true\n', "expected a number"),
        ('base = "USD"\nas_of = 2026-12-01\n', "missing \\[rates\\]"),
        ("as_of = 2026-12-01\n[rates]\nSAR = 3.75\n", "base"),
        ('base = "USD"\n[rates]\nSAR = 3.75\n', "as_of"),
        ('base = "USD"\nas_of = 2026-12-01\n[rates]\nSAUDI = 3.75\n', "currency code"),
        ("base = \n", "rates.toml"),
    ],
)
def test_invalid_rates_files(tmp_path, body, message):
    path = tmp_path / "rates.toml"
    path.write_text(body)
    with pytest.raises(RatesError, match=message):
        load_rates(path)


def test_missing_rates_file(tmp_path):
    with pytest.raises(RatesError, match="not found"):
        load_rates(tmp_path / "nope.toml")


def fake_urlopen(payload):
    def opener(url, timeout):
        assert timeout > 0
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return io.BytesIO(body)

    return opener


def test_fetch_rates_parses_api_response(monkeypatch):
    payload = {
        "result": "success",
        "base_code": "USD",
        "time_last_update_unix": 1797724800,  # 2026-12-20 00:00 UTC
        "rates": {"USD": 1, "SAR": 3.75, "AED": 3.6725},
    }
    monkeypatch.setattr(rates_module, "urlopen", fake_urlopen(payload))
    fetched, unusable = fetch_rates("USD")
    assert fetched.as_of == date(2026, 12, 20)
    assert fetched.per_base == {"SAR": Decimal("3.75"), "AED": Decimal("3.6725")}
    assert unusable == []


def test_fetch_rates_skips_unusable_values_instead_of_failing(monkeypatch):
    payload = {
        "result": "success",
        "base_code": "USD",
        "time_last_update_unix": 1797724800,
        "rates": {"SAR": 3.75, "VES": None, "ZWL": 0, "XX": 2, "GBP": "n/a"},
    }
    monkeypatch.setattr(rates_module, "urlopen", fake_urlopen(payload))
    fetched, unusable = fetch_rates("USD")
    assert fetched.per_base == {"SAR": Decimal("3.75")}
    assert unusable == ["GBP", "VES", "XX", "ZWL"]


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (URLError("[Errno -3] Temporary failure in name resolution"), "could not reach"),
        (TimeoutError("timed out"), "could not reach"),
        (ConnectionResetError("reset by peer"), "could not reach"),
    ],
)
def test_fetch_rates_offline(monkeypatch, error, message):
    def offline(url, timeout):
        raise error

    monkeypatch.setattr(rates_module, "urlopen", offline)
    with pytest.raises(RatesError, match=message):
        fetch_rates("USD")


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"<html>maintenance</html>", "not JSON"),
        ({"result": "error", "error-type": "unsupported-code"}, "unsupported-code"),
        ({"result": "success", "rates": {"SAR": 3.75}}, "timestamp"),
        ({"result": "success", "time_last_update_unix": 0, "rates": {"SAR": 0}}, "no usable"),
        ({"result": "success", "time_last_update_unix": 0, "rates": {"USD": 1}}, "no usable"),
        ({"result": "success", "time_last_update_unix": 0}, "no rates"),
        (
            {"result": "success", "base_code": "EUR", "time_last_update_unix": 0, "rates": {}},
            "'EUR' instead of USD",
        ),
    ],
)
def test_fetch_rates_bad_responses(monkeypatch, payload, message):
    monkeypatch.setattr(rates_module, "urlopen", fake_urlopen(payload))
    with pytest.raises(RatesError, match=message):
        fetch_rates("USD")
