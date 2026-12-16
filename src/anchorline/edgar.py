"""SEC EDGAR source: recent Form 8-K filings for a fixed watchlist -> NewsItem.

Why EDGAR: free, official, timestamped by the SEC, each filing has a stable public URL (the evidence link).
Rules from the SEC's published fair-access page: declare a User-Agent with a contact, stay far under 10 requests/second
(we use at most ~4/s), fetch through the SSRF-safe fetcher restricted to sec.gov hosts.
UNVERIFIED (not checked against live responses): the field names under filings.recent (accessionNumber, form,
acceptanceDateTime, primaryDocument, items), which the SEC page does not list. Parsing is defensive: anything
missing or malformed skips that filing and is counted, never guessed.
Limit: 8-Ks are company-issued disclosures, not independent news. The scorer's corroboration rules still apply.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .clock import Clock
from .news import Asset, NewsItem
from .ssrf import SafeFetcher, UnsafeURL

SEC_DOMAINS = ("sec.gov",)
SOURCE_ID = "sec_edgar"
# ~100 large, liquid US names (hand-written; each is still checked against Alpaca's tradable list at startup).
DEFAULT_WATCHLIST = ("AAPL MSFT NVDA AMZN GOOGL META TSLA JPM V MA UNH XOM JNJ WMT PG HD COST ABBV BAC KO PEP MRK CVX AVGO LLY "
                     "ORCL CRM ADBE NFLX AMD INTC CSCO QCOM TXN IBM GE CAT HON UPS BA DE LMT RTX MMM NKE MCD SBUX DIS CMCSA T VZ "
                     "TMUS PFE TMO ABT DHR BMY AMGN GILD MDT ISRG CVS CI ELV WFC C GS MS AXP BLK SCHW USB PNC SPGI LOW TGT BKNG "
                     "MU AMAT LRCX NOW INTU PYPL UBER PLTR PANW SHOP COP SLB OXY NEE DUK SO LIN PM MO F GM").split()
INDEX_MAX_BYTES = 8_000_000  # JPMorgan's index alone exceeded 1 MB on 15 Dec 2026
ITEM_LABELS = {"1.01": "material agreement", "1.02": "agreement terminated", "2.01": "acquisition or disposition",
               "2.02": "results of operations", "2.05": "exit costs", "2.06": "impairments", "3.01": "delisting notice",
               "4.02": "non-reliance on financials", "5.02": "officer or director change", "7.01": "Reg FD disclosure",
               "8.01": "other events"}
EXHIBIT_ITEMS = {"2.02", "7.01", "8.01", "1.01"}
_EX99 = re.compile(r"(ex[-_]?99|exhibit99|d\d+dex99)", re.I)
_ACC = re.compile(r"^\d{10}-\d{2}-\d{6}$")
_DOC = re.compile(r"^[A-Za-z0-9._\-]{1,120}$")


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.out: List[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in ("p", "div", "br", "tr", "li", "h1", "h2", "h3"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(raw: str) -> str:
    p = _Text()
    p.feed(raw)
    t = "".join(p.out).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()


def parse_acceptance(s: str) -> Optional[datetime]:
    try:
        return datetime.strptime(s.replace("Z", "").split(".")[0], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except (ValueError, AttributeError):
        return None


def filing_url(cik: int, accession: str, doc: str) -> str:
    return "https://www.sec.gov/Archives/edgar/data/%d/%s/%s" % (cik, accession.replace("-", ""), doc)


class EdgarSource:
    def __init__(self, fetcher: SafeFetcher, clock: Clock, watchlist: Dict[str, Tuple[int, str]], max_age_hours: int = 24,
                 forms: Sequence[str] = ("8-K",), min_interval_s: float = 0.25, exhibits: bool = True,
                 min_poll_interval_s: float = 600.0,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.f, self.clock, self.watch = fetcher, clock, watchlist
        self.exhibits, self.min_poll, self._last_poll = exhibits, timedelta(seconds=min_poll_interval_s), None
        self.max_age, self.forms, self.gap, self.sleep = timedelta(hours=max_age_hours), tuple(forms), min_interval_s, sleep
        self.seen: set = set()
        self.stats: Dict[str, int] = {}

    def _count(self, k: str) -> None:
        self.stats[k] = self.stats.get(k, 0) + 1

    def _get(self, url: str, max_bytes: Optional[int] = None) -> Optional[bytes]:
        self.sleep(self.gap)
        try:
            r = self.f.fetch(url, max_bytes)
        except (UnsafeURL, OSError, ValueError):
            self._count("fetch_error")
            return None
        if r.status != 200:
            self._count("http_%d" % r.status)
            return None
        if r.truncated and max_bytes:  # a cut-off JSON index must never be parsed
            self._count("index_too_large")
            return None
        return r.body

    def _with_exhibits(self, cik: int, acc: str, main_doc: str, text: str, max_docs: int = 2) -> str:
        """Append press-release exhibit text (EX-99.x) found via the filing folder's index.json (documented by the SEC)."""
        raw = self._get("https://www.sec.gov/Archives/edgar/data/%d/%s/index.json" % (cik, acc.replace("-", "")))
        try:
            names = [i["name"] for i in json.loads(raw.decode("utf-8", "replace"))["directory"]["item"]] if raw else []
        except (ValueError, KeyError, TypeError):
            self._count("bad_folder_index")
            return text
        docs = [n for n in names if _EX99.search(n) and n != main_doc and n.lower().endswith((".htm", ".html"))][:max_docs]
        for n in docs:
            if not _DOC.match(n):
                continue
            b = self._get(filing_url(cik, acc, n))
            if b:
                text += "\n\n[Exhibit %s]\n%s" % (n, html_to_text(b.decode("utf-8", "replace")))
                self._count("exhibits")
        return text

    def assets(self) -> List[Asset]:
        """Watchlist as mapper assets. Tradability is ASSUMED here (PENDING: check against the broker's asset list)."""
        return [Asset(sym, name) for sym, (_cik, name) in sorted(self.watch.items())]

    def poll(self) -> List[NewsItem]:
        items: List[NewsItem] = []
        now = self.clock.now()
        if self._last_poll is not None and now - self._last_poll < self.min_poll:
            return items  # be gentle with the SEC: one sweep of the watchlist per interval
        self._last_poll = now
        for sym, (cik, name) in sorted(self.watch.items()):
            raw = self._get("https://data.sec.gov/submissions/CIK%010d.json" % cik, INDEX_MAX_BYTES)
            if raw is None:
                continue
            try:
                rec = json.loads(raw.decode("utf-8", "replace"))["filings"]["recent"]
                n = len(rec["accessionNumber"])
            except (ValueError, KeyError, TypeError):
                self._count("bad_index")
                continue
            for i in range(n):
                try:
                    form, acc, doc = rec["form"][i], rec["accessionNumber"][i], rec["primaryDocument"][i]
                    when = parse_acceptance(rec["acceptanceDateTime"][i])
                    its = str(rec.get("items", [""] * n)[i] or "")
                except (IndexError, KeyError, TypeError):
                    self._count("bad_row")
                    continue
                if form not in self.forms or when is None or now - when > self.max_age or when > now + timedelta(minutes=5):
                    continue
                if not (isinstance(acc, str) and _ACC.match(acc) and isinstance(doc, str) and _DOC.match(doc)):
                    self._count("bad_row")
                    continue
                if acc in self.seen:
                    continue
                url = filing_url(cik, acc, doc)
                body = self._get(url)
                if body is None:
                    continue
                text = html_to_text(body.decode("utf-8", "replace"))
                if self.exhibits and any(x.strip() in EXHIBIT_ITEMS for x in its.split(",")):
                    text = self._with_exhibits(cik, acc, doc, text)
                if len(text) < 200:
                    self._count("too_short")
                    continue
                self.seen.add(acc)
                labels = ", ".join(ITEM_LABELS.get(x.strip(), x.strip()) for x in its.split(",") if x.strip())
                items.append(NewsItem(SOURCE_ID, acc, url, "%s Form %s%s" % (name, form, (": " + labels) if labels else ""),
                                      "SEC EDGAR (issuer filing)", when, text, (sym,)))
                self._count("filings")
        return items


def load_watchlist(fetcher: SafeFetcher, tickers: Sequence[str]) -> Dict[str, Tuple[int, str]]:
    """Resolve tickers to (CIK, company name) via the SEC's company_tickers.json. Unknown tickers are dropped (and returned
    absent), never guessed. UNVERIFIED: the file layout (a dict of {cik_str, ticker, title}) is from memory, not the SEC page."""
    r = fetcher.fetch("https://www.sec.gov/files/company_tickers.json")
    if r.status != 200:
        raise RuntimeError("company_tickers.json unavailable: http %d" % r.status)
    data = json.loads(r.body.decode("utf-8", "replace"))
    rows = data.values() if isinstance(data, dict) else data
    want = {t.strip().upper() for t in tickers if t.strip()}
    out: Dict[str, Tuple[int, str]] = {}
    for row in rows:
        try:
            t = str(row["ticker"]).upper()
            if t in want:
                out[t] = (int(row["cik_str"]), str(row["title"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out
