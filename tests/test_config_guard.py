import pytest

from anchorline.config import (
    PaperGuardError,
    assert_host_allowed,
    load_settings,
    validate_broker_url,
    validate_key_id,
)

PAPER = "https://paper-api.alpaca.markets"


def test_paper_url_ok():
    assert validate_broker_url(PAPER) == PAPER
    assert validate_broker_url(PAPER + "/v2") == PAPER + "/v2"


@pytest.mark.parametrize(
    "url",
    [
        "https://api.alpaca.markets",  # live
        "http://paper-api.alpaca.markets",  # no TLS
        "https://paper-api.alpaca.markets.evil.com",  # lookalike
        "https://evil.com/paper-api.alpaca.markets",
        "https://user:pw@paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets:8443",
        "",
        "not a url",
    ],
)
def test_non_paper_url_fails_closed(url):
    with pytest.raises(PaperGuardError):
        validate_broker_url(url)


def test_paper_key_ok():
    validate_key_id("PKABCDEFGHIJ1234")


@pytest.mark.parametrize("key", ["AKABCDEFGHIJ1234", "XXABCDEFGHIJ1234", "PK12", ""])
def test_live_or_odd_key_fails_closed(key):
    with pytest.raises(PaperGuardError):
        validate_key_id(key)


def test_network_allowlist():
    assert_host_allowed("https://paper-api.alpaca.markets/v2/account")
    assert_host_allowed("https://data.alpaca.markets/v2/stocks")
    with pytest.raises(PaperGuardError):
        assert_host_allowed("https://api.alpaca.markets/v2/account")
    with pytest.raises(PaperGuardError):
        assert_host_allowed("https://169.254.169.254/latest/meta-data")


def test_defaults_are_safe():
    s = load_settings({})
    assert s.entries_enabled is False
    assert s.broker_base_url == PAPER


def test_live_url_env_fails_startup():
    with pytest.raises(PaperGuardError):
        load_settings({"ALPACA_BASE_URL": "https://api.alpaca.markets"})


def test_live_key_env_fails_startup():
    with pytest.raises(PaperGuardError):
        load_settings({"ALPACA_KEY_ID": "AKLIVEKEY123456", "ALPACA_SECRET_KEY": "x"})


def test_paper_flag_off_fails_startup():
    with pytest.raises(PaperGuardError):
        load_settings({"ALPACA_PAPER": "false"})


def test_require_keys():
    with pytest.raises(PaperGuardError):
        load_settings({}, require_keys=True)


def test_entries_enabled_parse():
    assert load_settings({"ENTRIES_ENABLED": "true"}).entries_enabled is True
    assert load_settings({"ENTRIES_ENABLED": "yes please"}).entries_enabled is False


def test_secrets_not_in_repr():
    s = load_settings({"ALPACA_KEY_ID": "PKABCDEFGHIJ1234", "ALPACA_SECRET_KEY": "supersecretvalue"})
    text = repr(s) + str(s)
    assert "supersecretvalue" not in text
    assert "PKABCDEFGHIJ1234" not in text
