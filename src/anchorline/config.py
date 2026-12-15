"""Settings and the paper-only guard. Fails closed on anything that is not Alpaca PAPER."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Mapping, Optional
from urllib.parse import urlparse

PAPER_HOST = "paper-api.alpaca.markets"
PAPER_BASE_URL = "https://" + PAPER_HOST
# Network-layer allowlist: the only broker-side hosts this system may call.
ALLOWED_BROKER_HOSTS = frozenset({PAPER_HOST, "data.alpaca.markets"})
_PAPER_KEY = re.compile(r"^PK[A-Z0-9]{8,}$")


class PaperGuardError(RuntimeError):
    """Raised when configuration could touch anything other than the paper account."""


def validate_broker_url(url: str) -> str:
    try:
        p = urlparse(url or "")
        port = p.port
    except ValueError as exc:
        raise PaperGuardError("unparseable broker URL") from exc
    if p.scheme != "https":
        raise PaperGuardError("broker URL must be https")
    if p.hostname != PAPER_HOST:
        raise PaperGuardError("broker host is not the Alpaca paper host")
    if p.username or p.password:
        raise PaperGuardError("credentials in broker URL are not allowed")
    if port not in (None, 443):
        raise PaperGuardError("unexpected broker port")
    if p.path not in ("", "/", "/v2") or p.query or p.fragment:
        raise PaperGuardError("unexpected broker URL path")
    return url


def validate_key_id(key_id: str) -> str:
    if key_id.startswith("AK"):
        raise PaperGuardError("key looks like a LIVE Alpaca key; refusing to start")
    if not _PAPER_KEY.match(key_id):
        raise PaperGuardError("key id does not look like an Alpaca paper key")
    return key_id


def assert_host_allowed(url: str) -> None:
    host = urlparse(url).hostname
    if host not in ALLOWED_BROKER_HOSTS:
        raise PaperGuardError("host %r is not on the broker allowlist" % (host,))


@dataclass(frozen=True)
class Settings:
    broker_base_url: str = PAPER_BASE_URL
    alpaca_key_id: Optional[str] = field(default=None, repr=False)
    alpaca_secret_key: Optional[str] = field(default=None, repr=False)
    database_url: str = "sqlite:///./local.db"
    entries_enabled: bool = False  # stop-ship default

    def __str__(self) -> str:
        return "Settings(broker=%s, db=%s, entries_enabled=%s, keys=%s)" % (
            self.broker_base_url,
            self.database_url.split("@")[-1],
            self.entries_enabled,
            "set" if self.alpaca_key_id else "unset",
        )


def load_settings(env: Optional[Mapping[str, str]] = None, require_keys: bool = False) -> Settings:
    env = os.environ if env is None else env
    if env.get("ALPACA_PAPER", "true").strip().lower() not in ("true", "1"):
        raise PaperGuardError("ALPACA_PAPER must be true")
    base = validate_broker_url(env.get("ALPACA_BASE_URL", PAPER_BASE_URL))
    key = env.get("ALPACA_KEY_ID") or None
    secret = env.get("ALPACA_SECRET_KEY") or None
    if key:
        validate_key_id(key)
    if require_keys and not (key and secret):
        raise PaperGuardError("paper keys required but not set")
    return Settings(
        broker_base_url=base,
        alpaca_key_id=key,
        alpaca_secret_key=secret,
        database_url=env.get("DATABASE_URL", "sqlite:///./local.db"),
        entries_enabled=env.get("ENTRIES_ENABLED", "false").strip().lower() == "true",
    )
