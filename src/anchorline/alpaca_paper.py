"""Alpaca PAPER adapter using plain HTTPS (no SDK, so no invented SDK methods).

Endpoints used (Alpaca Trading API v2): GET /v2/account, /v2/positions, /v2/orders,
/v2/orders:by_client_order_id, /v2/account/activities/FILL, /v2/clock;
POST /v2/orders; DELETE /v2/orders/{id}.
PENDING: re-verify field names against docs.alpaca.markets before the first live paper call.
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from decimal import Decimal
from typing import Any, Callable, List, Optional, Tuple

from .broker import (
    Account,
    BrokerError,
    BrokerPort,
    BrokerTimeout,
    DuplicateOrderError,
    Fill,
    MarketClock,
    Order,
    Position,
)
from .config import PaperGuardError, Settings, assert_host_allowed, validate_broker_url

Transport = Callable[[str, str, dict, Optional[bytes], float], Tuple[int, Any]]


def _urllib_transport(method: str, url: str, headers: dict, body: Optional[bytes], timeout: float):
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else None
        except ValueError:
            return e.code, None
    except (socket.timeout, TimeoutError) as e:
        raise BrokerTimeout("request timed out") from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)):
            raise BrokerTimeout("request timed out") from e
        raise BrokerError("network error") from e


def _dt(s: str) -> datetime:
    s = s.replace("Z", "+00:00")
    if "." in s:  # Alpaca uses nanoseconds; datetime accepts microseconds
        head, rest = s.split(".", 1)
        frac, tz = rest[:-6], rest[-6:]
        s = head + "." + frac[:6].ljust(6, "0") + tz
    return datetime.fromisoformat(s)


def _order(j: dict) -> Order:
    lp = j.get("limit_price")
    fp = j.get("filled_avg_price")
    return Order(
        client_order_id=j["client_order_id"],
        broker_order_id=j["id"],
        symbol=j["symbol"],
        side=j["side"],
        qty=Decimal(j["qty"]),
        limit_price=Decimal(lp) if lp else None,
        status=j["status"],
        filled_qty=Decimal(j.get("filled_qty") or "0"),
        filled_avg_price=Decimal(fp) if fp else None,
    )


class AlpacaPaper(BrokerPort):
    def __init__(
        self,
        settings: Settings,
        read_only: bool = True,
        transport: Optional[Transport] = None,
        timeout: float = 10.0,
    ) -> None:
        if not (settings.alpaca_key_id and settings.alpaca_secret_key):
            raise PaperGuardError("paper keys not configured")
        self._base = validate_broker_url(settings.broker_base_url).rstrip("/")
        if self._base.endswith("/v2"):
            self._base = self._base[:-3]
        self._headers = {
            "APCA-API-KEY-ID": settings.alpaca_key_id,
            "APCA-API-SECRET-KEY": settings.alpaca_secret_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "anchorline-pilot/0.1",
        }
        self.read_only = read_only
        self._transport = transport or _urllib_transport
        self._timeout = timeout

    def __repr__(self) -> str:
        return "AlpacaPaper(base=%s, read_only=%s)" % (self._base, self.read_only)

    def _call(self, method: str, path: str, body: Optional[dict] = None, ok=(200,)):
        if method != "GET" and self.read_only:
            raise PaperGuardError("adapter is read-only")
        url = self._base + path
        assert_host_allowed(url)
        data = json.dumps(body).encode() if body is not None else None
        status, payload = self._transport(method, url, self._headers, data, self._timeout)
        if status in ok:
            return payload
        msg = payload.get("message") if isinstance(payload, dict) else None
        if status == 422 and msg and "client_order_id" in msg:
            raise DuplicateOrderError(msg)
        raise BrokerError("HTTP %d: %s" % (status, msg or "error"))

    def get_account(self) -> Account:
        j = self._call("GET", "/v2/account")
        return Account(Decimal(j["equity"]), Decimal(j["cash"]), Decimal(j["buying_power"]), j.get("status", ""))

    def get_positions(self) -> List[Position]:
        return [
            Position(j["symbol"], Decimal(j["qty"]), Decimal(j["avg_entry_price"]), Decimal(j["current_price"]))
            for j in self._call("GET", "/v2/positions")
        ]

    def list_open_orders(self) -> List[Order]:
        return [_order(j) for j in self._call("GET", "/v2/orders?status=open&limit=500")]

    def get_order_by_client_id(self, client_order_id: str) -> Optional[Order]:
        q = urllib.parse.urlencode({"client_order_id": client_order_id})
        try:
            return _order(self._call("GET", "/v2/orders:by_client_order_id?" + q))
        except BrokerError as e:
            if str(e).startswith("HTTP 404"):
                return None
            raise

    def submit_limit_order(self, client_order_id, symbol, side, qty, limit_price) -> Order:
        body = {
            "symbol": symbol,
            "qty": str(qty),
            "side": side,
            "type": "limit",
            "time_in_force": "day",
            "limit_price": str(limit_price),
            "client_order_id": client_order_id,
        }
        return _order(self._call("POST", "/v2/orders", body, ok=(200, 201)))

    def cancel_order(self, broker_order_id: str) -> None:
        self._call("DELETE", "/v2/orders/" + urllib.parse.quote(broker_order_id, safe=""), ok=(200, 204))

    def list_fills(self, since: Optional[datetime] = None) -> List[Fill]:
        path = "/v2/account/activities/FILL"
        if since is not None:
            path += "?" + urllib.parse.urlencode({"after": since.isoformat()})
        return [
            Fill(
                j["id"], j["order_id"], j["symbol"], j["side"], Decimal(j["qty"]), Decimal(j["price"]),
                _dt(j["transaction_time"]),
            )
            for j in self._call("GET", path)
        ]

    def get_clock(self) -> MarketClock:
        j = self._call("GET", "/v2/clock")
        return MarketClock(_dt(j["timestamp"]), bool(j["is_open"]))
