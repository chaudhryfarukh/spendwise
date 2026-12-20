import pytest

from spendwise.config import load_config
from spendwise.errors import ConfigError


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("SPENDWISE_HOME", "SPENDWISE_DB", "SPENDWISE_BASE_CURRENCY"):
        monkeypatch.delenv(name, raising=False)


def test_first_run_writes_defaults(tmp_path):
    config = load_config(tmp_path / "home")
    assert config.base_currency == "USD"
    assert config.db_path == tmp_path / "home" / "spendwise.db"
    assert (tmp_path / "home" / "config.toml").exists()
    assert config.rates_path.read_text().startswith("# Exchange rates")


def test_existing_files_are_left_alone(tmp_path):
    (tmp_path / "config.toml").write_text('base_currency = "sar"\n')
    (tmp_path / "rates.toml").write_text("mine")
    config = load_config(tmp_path)
    assert config.base_currency == "SAR"
    assert (tmp_path / "rates.toml").read_text() == "mine"


def test_home_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SPENDWISE_HOME", str(tmp_path / "elsewhere"))
    assert load_config().home == tmp_path / "elsewhere"


def test_environment_overrides_settings(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text('base_currency = "SAR"\n')
    monkeypatch.setenv("SPENDWISE_DB", str(tmp_path / "scratch.db"))
    monkeypatch.setenv("SPENDWISE_BASE_CURRENCY", "aed")
    config = load_config(tmp_path)
    assert config.db_path == tmp_path / "scratch.db"
    assert config.base_currency == "AED"


def test_relative_and_absolute_paths(tmp_path):
    (tmp_path / "config.toml").write_text(
        f'db_path = "data/money.db"\nrates_path = "{tmp_path / "r.toml"}"\n'
    )
    config = load_config(tmp_path)
    assert config.db_path == tmp_path / "data" / "money.db"
    assert config.rates_path == tmp_path / "r.toml"


def test_rates_max_age(tmp_path):
    assert load_config(tmp_path / "default").rates_max_age_days == 30
    (tmp_path / "config.toml").write_text("rates_max_age_days = 0\n")
    assert load_config(tmp_path).rates_max_age_days == 0


def test_category_rules_are_case_insensitive(tmp_path):
    (tmp_path / "config.toml").write_text('[category_rules]\n"CARREFOUR" = "groceries"\n')
    assert load_config(tmp_path).category_rules == {"carrefour": "groceries"}


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('base_currency = "riyal"\n', "base_currency"),
        ("base_currency = \n", "config.toml"),
        ("[category_rules]\ncarrefour = 1\n", "category_rules"),
        ("rates_max_age_days = -1\n", "rates_max_age_days"),
        ('rates_max_age_days = "30"\n', "rates_max_age_days"),
        ("rates_max_age_days = true\n", "rates_max_age_days"),
        ("rates_max_age_days = 7.5\n", "rates_max_age_days"),
    ],
)
def test_invalid_config(tmp_path, body, message):
    (tmp_path / "config.toml").write_text(body)
    with pytest.raises(ConfigError, match=message):
        load_config(tmp_path)
