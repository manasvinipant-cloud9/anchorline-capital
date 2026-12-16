"""Modular news-provider adapters. Each adapter turns one provider's API into `NewsItem`s for the existing Ingestor, so every
existing safeguard still applies (https-only links, timestamp checks, de-duplication, exactly-one-tradable-ticker mapping,
prompt-injection flag, clustering). Adapters never place orders, never touch the broker, and never see secrets of other systems.

Rules every adapter follows
- Official API only (no scraping). Credentials come from environment variables, are sent in a header, and are never logged,
  stored, or included in an error message (errors are reduced to a short class name).
- Aggregators are NOT independent corroboration: every aggregated item carries `original_publisher`, so the existing logic
  treats it as a syndicated copy and it never raises the independent-source count that feeds the score.
- Only the provider's short summary is stored (capped), never the full article text. If there is no summary the headline is
  the body and the record is marked 'headline_only'. Nothing is invented.
- A provider that is switched off or has no credential reports NOT CONFIGURED and makes no network call.
- A failure, timeout or rate limit in one provider is recorded and isolated; the others keep working.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .clock import Clock
from .news import NewsItem

SUMMARY_CAP = 600
Transport = Callable[[str, Dict[str, str], float], Tuple[int, Dict[str, str], Any]]


def urllib_transport(url: str, headers: Dict[str, str], timeout: float) -> Tuple[int, Dict[str, str], Any]:
    """GET only. Returns (status, lowercase headers, parsed JSON or None). Network failures raise OSError."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (https allow-listed by the caller)
            raw = r.read(4_000_000)
            return r.status, {k.lower(): v for k, v in r.headers.items()}, _json(raw)
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, None


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None


def parse_dt(v: Any, fmt: str = "auto") -> Optional[datetime]:
    """Any provider timestamp -> aware UTC datetime, or None. Never guesses a missing time."""
    try:
        if v in (None, ""):
            return None
        if fmt == "unix" or (fmt == "auto" and isinstance(v, (int, float))):
            n = float(v)
            return datetime.fromtimestamp(n / 1000 if n > 1e12 else n, tz=timezone.utc)
        s = str(v).strip()
        if fmt == "rfc2822":
            d = parsedate_to_datetime(s)
        elif fmt == "av":  # Alpha Vantage: 20241231T153000
            d = datetime.strptime(s[:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        else:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is None:
            return None  # a time with no zone is ambiguous: refuse it rather than assume
        return d.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def clean(s: Any, cap: int = SUMMARY_CAP) -> str:
    """Plain text only: tags and control characters removed, whitespace collapsed, capped. HTML is never passed through."""
    import re
    t = re.sub(r"<[^>]*>", " ", str(s or ""))
    t = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:cap]


@dataclass
class RunInfo:
    status: str = "ok"          # ok | failed | not_configured | disabled | rate_limited
    calls: int = 0
    latency_ms: Optional[int] = None
    error: Optional[str] = None


class NewsProvider:
    """Base adapter. Subclasses set the class attributes and implement `_requests()` and `_parse()`."""
    source_id = ""
    display_name = ""
    kind = "licensed_news"
    env_flag = ""                 # e.g. NEWS_FINNHUB_ENABLED
    env_keys: Tuple[str, ...] = ()  # credential variable names (values are never read into logs)
    hosts: Tuple[str, ...] = ()   # the only hosts this adapter may call
    min_interval_s = 1.0
    max_pages = 2
    batch = 8                     # symbols per poll (round-robin) for per-symbol APIs
    cost_note = "price not recorded"

    def __init__(self, env: Mapping[str, str], clock: Clock, symbols: Sequence[str] = (), transport: Transport = urllib_transport,
                 sleep: Callable[[float], None] = time.sleep, timeout: float = 10.0, max_age_hours: int = 24) -> None:
        self.env, self.clock, self.symbols, self.t, self.sleep, self.timeout = env, clock, list(symbols), transport, sleep, timeout
        self.max_age = timedelta(hours=max_age_hours)
        self.run = RunInfo()
        self._cursor = 0
        self.seen: set = set()

    # ---- configuration ---------------------------------------------------------------------
    def enabled(self) -> bool:
        return self.env.get(self.env_flag, "false").strip().lower() == "true"

    def secrets(self) -> Dict[str, str]:
        return {k: self.env.get(k, "") for k in self.env_keys}

    def configured(self) -> bool:
        return all(self.env.get(k) for k in self.env_keys)

    def state(self) -> str:
        """disabled | not_configured | ready  (what the dashboard shows before any call)."""
        if not self.enabled():
            return "disabled"
        return "ready" if self.configured() else "not_configured"

    def assets(self) -> list:
        return []  # the ticker universe comes from EDGAR / PR Newswire; aggregators only add articles

    # ---- to implement ----------------------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        raise NotImplementedError

    def _requests(self, since: datetime, syms: Sequence[str]) -> List[str]:
        raise NotImplementedError

    def _next(self, payload: Any, url: str) -> Optional[str]:
        return None

    def _parse(self, payload: Any) -> List[NewsItem]:
        raise NotImplementedError

    # ---- common machinery ------------------------------------------------------------------
    def _allowed(self, url: str) -> bool:
        p = urllib.parse.urlparse(url)
        return p.scheme == "https" and p.hostname in self.hosts and not p.username and p.port in (None, 443)

    def _fetch(self, url: str) -> Optional[Any]:
        """One GET with a timeout, up to two retries on network errors / 5xx, and clean handling of 401/403/429. Returns JSON or None."""
        if not self._allowed(url):
            self.run.status, self.run.error = "failed", "host_not_allowed"
            return None
        for attempt in range(3):
            self.sleep(self.min_interval_s)
            self.run.calls += 1
            t0 = time.monotonic()
            try:
                status, hdrs, data = self.t(url, self._headers(), self.timeout)
            except (OSError, ValueError) as e:  # timeouts, DNS, TLS: class name only, never the message
                self.run.error = type(e).__name__
                if attempt < 2:
                    self.sleep(2 ** attempt)
                    continue
                self.run.status = "failed"
                return None
            self.run.latency_ms = int((time.monotonic() - t0) * 1000)
            if status == 200 and data is not None:
                return data
            if status == 429:
                self.run.status, self.run.error = "rate_limited", "http_429"
                try:
                    self.sleep(min(float(hdrs.get("retry-after", "1")), 5.0))
                except ValueError:
                    pass
                return None
            if status in (401, 403):
                self.run.status, self.run.error = "failed", "http_%d_check_credential_or_plan" % status
                return None
            if status >= 500 and attempt < 2:
                self.run.error = "http_%d" % status
                self.sleep(2 ** attempt)
                continue
            self.run.status, self.run.error = "failed", "http_%d" % status if status != 200 else "bad_json"
            return None
        return None

    def _take_symbols(self) -> List[str]:
        if not self.symbols:
            return []
        n = len(self.symbols)
        out = [self.symbols[(self._cursor + i) % n] for i in range(min(self.batch, n))]
        self._cursor = (self._cursor + self.batch) % n
        return out

    def poll(self) -> List[NewsItem]:
        self.run = RunInfo()
        if not self.enabled():
            self.run.status = "disabled"
            return []
        if not self.configured():
            self.run.status = "not_configured"  # no network call is made without a credential
            return []
        now = self.clock.now()
        out: List[NewsItem] = []
        for url in self._requests(now - self.max_age, self._take_symbols()):
            pages = 0
            while url and pages < self.max_pages:
                payload = self._fetch(url)
                if payload is None:
                    break
                for it in self._parse(payload):
                    key = (it.source_id, it.provider_id)
                    if key not in self.seen:
                        self.seen.add(key)
                        out.append(it)
                url, pages = self._next(payload, url), pages + 1
            if self.run.status == "rate_limited":
                break  # stop hammering a provider that said slow down
        return out

    # ---- helpers for subclasses ------------------------------------------------------------
    def _item(self, ref: Any, url: Any, title: Any, publisher: Any, when: Optional[datetime], summary: Any, tickers: Sequence[str],
              category: Any = None, sentiment: Any = None, sector: Any = None, language: str = "en") -> Optional[NewsItem]:
        title_s, link = clean(title, 300), str(url or "").strip()
        if ref in (None, "") or not title_s or not link:
            return None
        summ = clean(summary)
        pub = clean(publisher, 80) or self.display_name
        syms = tuple(sorted({str(t).upper() for t in tickers if t and str(t).replace(".", "").replace("-", "").isalnum() and len(str(t)) <= 6}))
        return NewsItem(self.source_id, str(ref), link, title_s, "%s (via %s)" % (pub, self.display_name) if pub != self.display_name else pub,
                        when, summ or title_s, (syms[0],) if len(syms) == 1 else syms, original_publisher=pub,
                        summary=summ or None, language=language, related=syms, sector=clean(sector, 60) or None,
                        category=clean(category, 60) or None, sentiment=clean(sentiment, 40) or None)


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# =============================================================================================================
class AlpacaNews(NewsProvider):
    """Alpaca's News API (stated by Alpaca to be provided by Benzinga). Same account and host as market data, so no new vendor.
    Plan eligibility for news is NOT stated on the pages reviewed: a 403 is reported as 'check credential or plan', not hidden."""
    source_id, display_name, env_flag = "alpaca_news", "Alpaca News (Benzinga)", "NEWS_ALPACA_ENABLED"
    env_keys = ("ALPACA_KEY_ID", "ALPACA_SECRET_KEY")
    hosts = ("data.alpaca.markets",)
    min_interval_s, cost_note = 0.5, "included with Alpaca market-data plan? not stated on the pages reviewed"

    def _headers(self) -> Dict[str, str]:
        s = self.secrets()
        return {"APCA-API-KEY-ID": s["ALPACA_KEY_ID"], "APCA-API-SECRET-KEY": s["ALPACA_SECRET_KEY"], "Accept": "application/json", "User-Agent": "anchorline-pilot/0.2"}

    def _requests(self, since: datetime, syms: Sequence[str]) -> List[str]:
        q = {"start": _iso(since), "limit": "50", "sort": "desc", "exclude_contentless": "true", "include_content": "false"}
        if syms:
            q["symbols"] = ",".join(syms)
        return ["https://data.alpaca.markets/v1beta1/news?" + urllib.parse.urlencode(q)]

    def _next(self, payload: Any, url: str) -> Optional[str]:
        tok = payload.get("next_page_token") if isinstance(payload, dict) else None
        if not tok:
            return None
        parts = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(parts.query))
        q["page_token"] = str(tok)
        return urllib.parse.urlunparse(parts._replace(query=urllib.parse.urlencode(q)))

    def _parse(self, payload: Any) -> List[NewsItem]:
        rows = payload.get("news") if isinstance(payload, dict) else None
        out = []
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            it = self._item(r.get("id"), r.get("url"), r.get("headline"), (r.get("source") or "benzinga").title(), parse_dt(r.get("created_at")),
                            r.get("summary"), r.get("symbols") or [])
            if it:
                out.append(it)
        return out


class BenzingaDirect(NewsProvider):
    """Benzinga's own News API. Key is created in their developer dashboard; commercial/licence terms are by contact with Benzinga
    (pricing and redistribution terms are NOT stated on the public docs pages reviewed)."""
    source_id, display_name, env_flag = "benzinga", "Benzinga", "NEWS_BENZINGA_ENABLED"
    env_keys = ("BENZINGA_API_KEY",)
    hosts = ("api.benzinga.com",)
    min_interval_s = 0.5

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": "token " + self.secrets()["BENZINGA_API_KEY"], "accept": "application/json", "User-Agent": "anchorline-pilot/0.2"}

    def _requests(self, since: datetime, syms: Sequence[str]) -> List[str]:
        q = {"pageSize": "50", "page": "0", "displayOutput": "abstract", "sort": "created:desc", "publishedSince": str(int(since.timestamp()))}
        if syms:
            q["tickers"] = ",".join(syms)
        return ["https://api.benzinga.com/api/v2/news?" + urllib.parse.urlencode(q)]

    def _parse(self, payload: Any) -> List[NewsItem]:
        out = []
        for r in payload if isinstance(payload, list) else []:
            if not isinstance(r, dict):
                continue
            tickers = [s.get("name") for s in (r.get("stocks") or []) if isinstance(s, dict)]
            chans = ", ".join(c.get("name", "") for c in (r.get("channels") or []) if isinstance(c, dict))
            it = self._item(r.get("id"), r.get("url"), r.get("title"), r.get("author") or "Benzinga", parse_dt(r.get("created"), "rfc2822"),
                            r.get("teaser"), tickers, category=chans)
            if it:
                out.append(it)
        return out


class MassiveNews(NewsProvider):
    """Massive (formerly Polygon.io) ticker news. Free tier: 5 requests/minute, news 'updates hourly' per the docs. The individual-plan
    terms are personal, non-commercial use; showing data to other viewers is likely to need a Business plan (confirm with Massive)."""
    source_id, display_name, env_flag = "massive_news", "Massive", "NEWS_MASSIVE_ENABLED"
    env_keys = ("MASSIVE_API_KEY",)
    hosts = ("api.massive.com",)
    min_interval_s, batch, max_pages = 13.0, 4, 1  # stays under 5 requests/minute

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": "Bearer " + self.secrets()["MASSIVE_API_KEY"], "Accept": "application/json", "User-Agent": "anchorline-pilot/0.2"}

    def _requests(self, since: datetime, syms: Sequence[str]) -> List[str]:
        base = {"published_utc.gte": _iso(since), "order": "desc", "sort": "published_utc", "limit": "50"}
        return ["https://api.massive.com/v2/reference/news?" + urllib.parse.urlencode(dict(base, ticker=s)) for s in syms]

    def _next(self, payload: Any, url: str) -> Optional[str]:
        nxt = payload.get("next_url") if isinstance(payload, dict) else None
        return str(nxt) if nxt and self._allowed(str(nxt)) else None

    def _parse(self, payload: Any) -> List[NewsItem]:
        out = []
        rows = payload.get("results") if isinstance(payload, dict) else None
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            tickers = r.get("tickers") or []
            sent = None
            ins = [i for i in (r.get("insights") or []) if isinstance(i, dict)]
            if len(tickers) == 1 and ins and ins[0].get("ticker") == tickers[0]:
                sent = ins[0].get("sentiment")
            pub = (r.get("publisher") or {}).get("name") if isinstance(r.get("publisher"), dict) else None
            it = self._item(r.get("id"), r.get("article_url"), r.get("title"), pub or r.get("author"), parse_dt(r.get("published_utc")),
                            r.get("description"), tickers, sentiment=sent)
            if it:
                out.append(it)
        return out


class Finnhub(NewsProvider):
    """Finnhub company news (free tier: 60 calls/min, about 1 year of company news). Its terms say plans are for personal use and
    forbid sharing data or derived results with third parties without written approval, so this adapter is OFF by default and its
    items must not be shown on a public link until Finnhub approves (see docs/NEWS_PROVIDER_EVALUATION.md)."""
    source_id, display_name, env_flag = "finnhub", "Finnhub", "NEWS_FINNHUB_ENABLED"
    env_keys = ("FINNHUB_API_KEY",)
    hosts = ("finnhub.io",)
    min_interval_s, batch, max_pages = 1.1, 8, 1

    def _headers(self) -> Dict[str, str]:
        return {"X-Finnhub-Token": self.secrets()["FINNHUB_API_KEY"], "Accept": "application/json", "User-Agent": "anchorline-pilot/0.2"}

    def _requests(self, since: datetime, syms: Sequence[str]) -> List[str]:
        now = self.clock.now()
        base = {"from": since.strftime("%Y-%m-%d"), "to": now.strftime("%Y-%m-%d")}
        return ["https://finnhub.io/api/v1/company-news?" + urllib.parse.urlencode(dict(base, symbol=s)) for s in syms]

    def _parse(self, payload: Any) -> List[NewsItem]:
        out = []
        for r in payload if isinstance(payload, list) else []:
            if not isinstance(r, dict):
                continue
            rel = [x.strip() for x in str(r.get("related") or "").split(",") if x.strip()]
            it = self._item(r.get("id"), r.get("url"), r.get("headline"), r.get("source"), parse_dt(r.get("datetime"), "unix"),
                            r.get("summary"), rel, category=r.get("category"))
            if it:
                out.append(it)
        return out


class AlphaVantage(NewsProvider):
    """Alpha Vantage NEWS_SENTIMENT. The docs label it premium and the free key is 25 requests/day, so one request per poll is
    made at most (and the poll interval should be long). The key can only go in the query string, so URLs are never logged.
    Sentiment is stored only because the provider supplies it, and is labelled as the provider's."""
    source_id, display_name, env_flag = "alpha_vantage", "Alpha Vantage", "NEWS_ALPHA_VANTAGE_ENABLED"
    env_keys = ("ALPHA_VANTAGE_API_KEY",)
    hosts = ("www.alphavantage.co",)
    min_interval_s, batch, max_pages = 1.0, 3, 1

    def _headers(self) -> Dict[str, str]:
        return {"Accept": "application/json", "User-Agent": "anchorline-pilot/0.2"}

    def _requests(self, since: datetime, syms: Sequence[str]) -> List[str]:
        q = {"function": "NEWS_SENTIMENT", "sort": "LATEST", "limit": "50", "time_from": since.strftime("%Y%m%dT%H%M"),
             "apikey": self.secrets()["ALPHA_VANTAGE_API_KEY"]}
        if syms:
            q["tickers"] = ",".join(syms[:1])  # AV requires ALL listed tickers in an article, so ask for one at a time
        return ["https://www.alphavantage.co/query?" + urllib.parse.urlencode(q)]

    def _parse(self, payload: Any) -> List[NewsItem]:
        if isinstance(payload, dict) and ("Information" in payload or "Note" in payload or "Error Message" in payload):
            # AV signals limits / premium-only with HTTP 200 and a text key; the text itself is not stored
            self.run.status, self.run.error = "rate_limited", "provider_limit_or_premium_required"
            return []
        out = []
        feed = payload.get("feed") if isinstance(payload, dict) else None
        for r in feed if isinstance(feed, list) else []:
            if not isinstance(r, dict):
                continue
            ts = [x for x in (r.get("ticker_sentiment") or []) if isinstance(x, dict)]
            tickers = [x.get("ticker") for x in ts if str(x.get("ticker", "")).isalpha()]
            sent = r.get("overall_sentiment_label") if r.get("overall_sentiment_label") else None
            url = r.get("url")
            it = self._item(url, url, r.get("title"), r.get("source") or r.get("source_domain"), parse_dt(r.get("time_published"), "av"),
                            r.get("summary"), tickers, category=r.get("category_within_source"), sentiment=sent)
            if it:
                out.append(it)
        return out


class Quartr(NewsProvider):
    """Quartr API: sales-led contract, no public pricing, and its internal-use terms bar displaying data to other people and
    'systematically caching' it. No verified base URL / endpoint was available, so NO request is ever made: this adapter only
    reports NOT CONFIGURED so the dashboard is honest. Implement it only after a contract and the exact docs are in hand."""
    source_id, display_name, env_flag = "quartr", "Quartr", "NEWS_QUARTR_ENABLED"
    env_keys = ("QUARTR_API_KEY",)
    hosts = ()

    def configured(self) -> bool:
        return False  # never configured, even with a key: the adapter is a placeholder

    def poll(self) -> List[NewsItem]:
        self.run = RunInfo("disabled" if not self.enabled() else "not_configured", 0, None,
                           None if not self.enabled() else "adapter_not_implemented_contract_required")
        return []


PROVIDERS = (AlpacaNews, BenzingaDirect, MassiveNews, Finnhub, AlphaVantage, Quartr)


def build_providers(env: Mapping[str, str], clock: Clock, symbols: Sequence[str] = (), transport: Transport = urllib_transport,
                    sleep: Callable[[float], None] = time.sleep) -> List[NewsProvider]:
    return [cls(env, clock, symbols, transport, sleep) for cls in PROVIDERS]
