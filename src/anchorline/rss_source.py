"""Issuer press releases from PR Newswire's public RSS feed -> NewsItem.

Why this is safe to trust at the mapping step: a company is matched ONLY when the feed's own `contributor` field (the
issuer name) equals exactly one tradable asset's normalised name. Names that appear inside headlines or bodies are never
used to pick a ticker, so a headline that merely mentions "Target" or "Apple" cannot buy that stock.
Limits (stated plainly): the press release is issuer-written, not independent reporting; PR Newswire's terms of use were
NOT read (the RSS page did not state storage/redistribution rules), so we store only the link, the extraction fields and a
short verbatim evidence excerpt, for non-commercial research; most issuers on this feed are small and will fail the
liquidity gate. Verified live 15-16 Dec 2026: feed 200 (20 items, fields title/link/guid/pubDate/description/contributor/
language), article pages fetchable.
"""
from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Dict, List, Optional, Sequence

from .clock import Clock
from .edgar import html_to_text
from .news import Asset, NewsItem, norm_name
from .ssrf import SafeFetcher, UnsafeURL

SOURCE_ID = "prnewswire"
DEFAULT_FEED = "https://www.prnewswire.com/rss/news-releases-list.rss"
_DATELINE = re.compile(r"/PRNewswire/\s*-*")


def issuer_index(assets: Sequence[Asset]) -> Dict[str, Asset]:
    """normalised issuer name -> asset, only where exactly one tradable asset has that name (share classes are ambiguous)."""
    groups: Dict[str, List[Asset]] = {}
    for a in assets:
        if a.tradable:
            groups.setdefault(norm_name(a.name), []).append(a)
    return {k: v[0] for k, v in groups.items() if len(k) >= 4 and len(v) == 1}


def article_body(text: str) -> str:
    m = _DATELINE.search(text)
    return text[max(0, m.start() - 80):] if m else text


class RssSource:
    def __init__(self, fetcher: SafeFetcher, clock: Clock, assets: Sequence[Asset], feeds: Sequence[str] = (DEFAULT_FEED,),
                 max_age_hours: int = 24, max_per_poll: int = 40, min_interval_s: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.f, self.clock, self.feeds = fetcher, clock, tuple(feeds)
        self.index = issuer_index(assets)
        self.max_age, self.cap, self.gap, self.sleep = timedelta(hours=max_age_hours), max_per_poll, min_interval_s, sleep
        self.seen: set = set()
        self.stats: Dict[str, int] = {}

    def assets(self) -> List[Asset]:
        return list(self.index.values())

    def _count(self, k: str) -> None:
        self.stats[k] = self.stats.get(k, 0) + 1

    def _get(self, url: str) -> Optional[bytes]:
        self.sleep(self.gap)
        try:
            r = self.f.fetch(url)
        except (UnsafeURL, OSError, ValueError):
            self._count("fetch_error")
            return None
        if r.status != 200:
            self._count("http_%d" % r.status)
            return None
        return r.body

    def poll(self) -> List[NewsItem]:
        out: List[NewsItem] = []
        now = self.clock.now()
        for feed in self.feeds:
            raw = self._get(feed)
            if raw is None:
                continue
            try:
                items = ET.fromstring(raw).findall("./channel/item")
            except ET.ParseError:
                self._count("bad_feed")
                continue
            for it in items:
                if len(out) >= self.cap:
                    return out
                guid, link = (it.findtext("guid") or "").strip(), (it.findtext("link") or "").strip()
                who = (it.findtext("{*}contributor") or it.findtext("contributor") or "").strip()
                lang = (it.findtext("{*}language") or it.findtext("language") or "en").lower()
                if not guid or not link or guid in self.seen:
                    continue
                self.seen.add(guid)  # decided once: a release that does not match is not re-examined every poll
                asset = self.index.get(norm_name(who))
                if asset is None or not lang.startswith("en"):
                    self._count("no_issuer_match" if asset is None else "not_english")
                    continue
                try:
                    when = parsedate_to_datetime(it.findtext("pubDate") or "")
                    when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError):
                    self._count("bad_date")
                    continue
                if now - when > self.max_age or when > now + timedelta(minutes=5):
                    continue
                page = self._get(link)
                if page is None:
                    self.seen.discard(guid)  # try again next poll
                    continue
                text = article_body(html_to_text(page.decode("utf-8", "replace")))
                if len(text) < 300:
                    self._count("too_short")
                    continue
                title = "%s: %s" % (who, (it.findtext("title") or "").strip())
                out.append(NewsItem(SOURCE_ID, guid, link, title, "PR Newswire (issuer press release)", when, text, (asset.symbol,)))
                self._count("releases")
        return out
