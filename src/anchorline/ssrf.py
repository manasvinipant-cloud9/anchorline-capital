"""SSRF-safe fetching for news/evidence links.

Every hop (including each redirect) is validated: https only, no userinfo, port 443, no IP literals,
every resolved address must be globally routable (no private, loopback, link-local, metadata, CGNAT).
KNOWN LIMIT: the HTTP client re-resolves the name, so a DNS-rebinding race between our check and the
connect is not fully closed; mitigated by validating all A/AAAA records and by an optional domain allowlist.
"""
from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

ALLOWED_CONTENT = ("text/html", "text/plain", "application/json", "application/xml", "text/xml",
                   "application/atom+xml", "application/rss+xml", "application/xhtml+xml")
_BAD_SUFFIX = (".local", ".internal", ".localdomain", ".lan", ".home", ".corp", ".localhost")


class UnsafeURL(ValueError):
    pass


Resolver = Callable[[str], List[str]]
Transport = Callable[[str, float, int], Tuple[int, Dict[str, str], bytes]]


def default_resolver(host: str) -> List[str]:
    return sorted({i[4][0] for i in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})


def _public(ip_s: str) -> bool:
    ip = ipaddress.ip_address(ip_s.split("%")[0])
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return ip.is_global and not ip.is_multicast


def check_url(url: str, resolver: Resolver = default_resolver, allowed_domains: Optional[Sequence[str]] = None) -> List[str]:
    try:
        p = urllib.parse.urlparse(url)
        port = p.port
    except ValueError as e:
        raise UnsafeURL("unparseable url") from e
    if p.scheme != "https":
        raise UnsafeURL("only https is allowed")
    host = (p.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURL("no host")
    if p.username or p.password:
        raise UnsafeURL("credentials in url")
    if port not in (None, 443):
        raise UnsafeURL("non-standard port")
    try:
        ipaddress.ip_address(host)
        raise UnsafeURL("ip literals are not allowed")
    except ValueError as e:
        if isinstance(e, UnsafeURL):
            raise
    if host == "localhost" or host.endswith(_BAD_SUFFIX) or "." not in host:
        raise UnsafeURL("internal hostname")
    if allowed_domains and not any(host == d or host.endswith("." + d) for d in allowed_domains):
        raise UnsafeURL("domain not on allowlist")
    try:
        ips = resolver(host)
    except OSError as e:
        raise UnsafeURL("dns resolution failed") from e
    if not ips:
        raise UnsafeURL("no addresses")
    for ip in ips:
        if not _public(ip):
            raise UnsafeURL("resolves to a non-public address")
    return ips


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # surface redirects to us so each hop is re-validated
        return None


def urllib_transport(url: str, timeout: float, max_bytes: int) -> Tuple[int, Dict[str, str], bytes]:  # pragma: no cover
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "anchorline-pilot/0.1 (research prototype)"})
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(max_bytes + 1)
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, b""


def make_urllib_transport(user_agent: str) -> Transport:  # pragma: no cover - network
    """Same as urllib_transport but with a caller-declared User-Agent (SEC requires a contact)."""
    def transport(url: str, timeout: float, max_bytes: int) -> Tuple[int, Dict[str, str], bytes]:
        opener = urllib.request.build_opener(_NoRedirect)
        req = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept-Encoding": "identity"})
        try:
            with opener.open(req, timeout=timeout) as r:
                return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(max_bytes + 1)
        except urllib.error.HTTPError as e:
            return e.code, {k.lower(): v for k, v in e.headers.items()}, b""
    return transport


@dataclass(frozen=True)
class FetchResult:
    status: int
    final_url: str
    content_type: str
    body: bytes
    truncated: bool


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    reason: str
    status: int = 0
    final_url: str = ""


class SafeFetcher:
    def __init__(self, transport: Transport = urllib_transport, resolver: Resolver = default_resolver,
                 allowed_domains: Optional[Sequence[str]] = None, max_bytes: int = 1_000_000,
                 max_redirects: int = 3, timeout: float = 10.0) -> None:
        self.transport, self.resolver, self.allowed = transport, resolver, allowed_domains
        self.max_bytes, self.max_redirects, self.timeout = max_bytes, max_redirects, timeout

    def fetch(self, url: str, max_bytes: Optional[int] = None) -> FetchResult:
        limit = max_bytes or self.max_bytes
        cur = url
        for _ in range(self.max_redirects + 1):
            check_url(cur, self.resolver, self.allowed)
            status, headers, body = self.transport(cur, self.timeout, limit)
            if status in (301, 302, 303, 307, 308):
                loc = headers.get("location")
                if not loc:
                    raise UnsafeURL("redirect without location")
                cur = urllib.parse.urljoin(cur, loc)
                continue
            ctype = headers.get("content-type", "").split(";")[0].strip().lower()
            if status == 200 and ctype not in ALLOWED_CONTENT:
                raise UnsafeURL("content type not allowed")
            return FetchResult(status, cur, ctype, body[:limit], len(body) > limit)
        raise UnsafeURL("too many redirects")

    def probe(self, url: str) -> ProbeResult:
        """Is the evidence link actually reachable and readable? Required before any entry."""
        try:
            r = self.fetch(url)
        except UnsafeURL as e:
            return ProbeResult(False, "unsafe:%s" % e)
        except Exception as e:  # network errors: do not enter on an unverifiable link
            return ProbeResult(False, "fetch_error:%s" % type(e).__name__)
        if r.status != 200:
            return ProbeResult(False, "http_%d" % r.status, r.status, r.final_url)
        if not r.body.strip():
            return ProbeResult(False, "empty_body", r.status, r.final_url)
        return ProbeResult(True, "ok", r.status, r.final_url)
