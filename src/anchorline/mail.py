"""Mail ports, RFC822 parsing, sender authentication, recipient policy, fake mailbox, SMTP/IMAP adapter.

Trust model: the From header is NOT trusted. A sender is verified only when the receiving provider's
own Authentication-Results header (matching the configured authserv-id, topmost one wins) shows
dkim=pass aligned with the From domain AND dmarc=pass. Anything else is not verified.
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import hashlib
import imaplib
import re
import smtplib
import socket
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Dict, List, Optional

KARTHIK_ADDRESS = "squad_1@pg27.mesaschool.co"


class MailError(RuntimeError):
    """Definite failure: nothing was sent."""


class MailTimeout(MailError):
    """Ambiguous: the provider may have accepted the message."""


class RecipientBlocked(MailError):
    pass


@dataclass(frozen=True)
class OutboundMessage:
    message_id: str
    to: str
    subject: str
    text: str
    html: Optional[str] = None


@dataclass(frozen=True)
class SendReceipt:
    accepted: bool
    provider_id: Optional[str] = None
    delivered: bool = False  # True ONLY if the provider confirmed delivery (DSN); acceptance is not delivery
    detail: str = ""


@dataclass(frozen=True)
class RawInbound:
    uid: int
    raw: bytes


class MailboxPort:
    def send(self, msg: OutboundMessage) -> SendReceipt:
        raise NotImplementedError

    def fetch_new(self, after_uid: int) -> List[RawInbound]:
        raise NotImplementedError


# ---- recipient policy ---------------------------------------------------------------------
@dataclass(frozen=True)
class RecipientPolicy:
    """Faculty address is used only when explicitly allowed; otherwise reports go to a test address.
    No safe recipient configured => fail closed. Email can never change this (immutable)."""
    faculty_address: str = KARTHIK_ADDRESS
    test_recipient: Optional[str] = None
    allow_faculty: bool = False

    def report_to(self) -> str:
        if self.allow_faculty:
            return self.faculty_address
        if self.test_recipient and self.test_recipient.lower() != self.faculty_address.lower():
            return self.test_recipient
        raise RecipientBlocked("no safe report recipient: set MAIL_TEST_RECIPIENT or MAIL_ALLOW_FACULTY=true")

    @property
    def is_test(self) -> bool:
        return not self.allow_faculty


# ---- parsing ------------------------------------------------------------------------------
class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return re.sub(r"\s+", " ", " ".join(p.parts)).strip()


@dataclass
class Inbound:
    message_id: str
    uid: int = 0
    from_headers: List[str] = field(default_factory=list)
    from_addr: Optional[str] = None  # None when missing, duplicated or multiple addresses
    from_display: str = ""
    subject: str = ""
    auth_results: List[str] = field(default_factory=list)  # topmost first
    text: str = ""
    has_html: bool = False
    html_text: str = ""
    attachments: int = 0
    headers: Dict[str, List[str]] = field(default_factory=dict)

    @property
    def from_domain(self) -> Optional[str]:
        return self.from_addr.rsplit("@", 1)[1] if self.from_addr else None


def parse_raw_email(raw: bytes, uid: int = 0) -> Inbound:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    froms = [str(h) for h in (msg.get_all("From") or [])]
    addrs = email.utils.getaddresses(froms) if len(froms) == 1 else []
    ok = len(addrs) == 1 and "@" in addrs[0][1]
    body = msg.get_body(preferencelist=("plain",))
    hbody = msg.get_body(preferencelist=("html",))
    headers: Dict[str, List[str]] = {}
    for k in msg.keys():
        headers.setdefault(k.lower(), []).append(str(msg[k]))
    mid = str(msg.get("Message-ID") or "").strip()
    text = body.get_content() if body is not None else ""
    html_text = html_to_text(hbody.get_content()) if hbody is not None else ""
    return Inbound(
        message_id=mid or "nomid-" + hashlib.sha256(raw).hexdigest()[:24],
        uid=uid, from_headers=froms,
        from_addr=addrs[0][1].strip().lower() if ok else None,
        from_display=addrs[0][0] if ok else "",
        subject=str(msg.get("Subject") or ""),
        auth_results=[str(h) for h in (msg.get_all("Authentication-Results") or [])],
        text=text if text else html_text, has_html=hbody is not None, html_text=html_text,
        attachments=sum(1 for _ in msg.iter_attachments()), headers=headers,
    )


# ---- sender authentication ---------------------------------------------------------------------
@dataclass(frozen=True)
class TrustConfig:
    karthik_address: str = KARTHIK_ADDRESS
    trusted_authserv_id: Optional[str] = None  # the receiving provider's own id, e.g. "mx.google.com"


@dataclass(frozen=True)
class AuthResult:
    status: str  # verified | failed | unavailable
    reasons: List[str]

    @property
    def verified(self) -> bool:
        return self.status == "verified"


_COMMENT = re.compile(r"\([^)]*\)")
_PROP = re.compile(r"([A-Za-z][\w.-]*)=(\S+)")


def _clauses(header: str):
    parts = [p.strip() for p in _COMMENT.sub(" ", header).split(";")]
    authserv = parts[0].split()[0].lower() if parts and parts[0].split() else ""
    out = []
    for c in parts[1:]:
        m = re.match(r"([A-Za-z]+)\s*=\s*([A-Za-z]+)(.*)", c)
        if m:
            props = {k.lower(): v.strip("<>;").lower() for k, v in _PROP.findall(m.group(3))}
            out.append((m.group(1).lower(), m.group(2).lower(), props))
    return authserv, out


def _aligned(signing: str, from_domain: str) -> bool:
    signing = signing.lstrip("@").lower()
    return from_domain == signing or from_domain.endswith("." + signing)  # relaxed alignment


def evaluate_auth(m: Inbound, trust: TrustConfig) -> AuthResult:
    reasons: List[str] = []
    if len(m.from_headers) != 1:
        reasons.append("missing_or_multiple_from_headers")
    if m.from_addr is None and not reasons:
        reasons.append("from_not_a_single_address")
    if m.from_addr and m.from_addr != trust.karthik_address.lower():
        reasons.append("from_address_not_authorised_sender")
    if reasons:
        return AuthResult("failed", reasons)
    if not trust.trusted_authserv_id:
        return AuthResult("unavailable", ["no_trusted_authserv_id_configured"])
    want = trust.trusted_authserv_id.lower()
    mine = None
    for h in m.auth_results:  # topmost matching header is the one our provider added
        authserv, clauses = _clauses(h)
        if authserv == want:
            mine = clauses
            break
    if mine is None:
        return AuthResult("unavailable", ["no_authentication_results_from_trusted_provider"])
    dom = m.from_domain or ""
    dkim_ok = any(meth == "dkim" and res == "pass" and
                  _aligned(p.get("header.d") or p.get("header.i", ""), dom) for meth, res, p in mine)
    dmarc_ok = any(meth == "dmarc" and res == "pass" and p.get("header.from", dom) == dom for meth, res, p in mine)
    if not dkim_ok:
        reasons.append("dkim_not_pass_and_aligned")
    if not dmarc_ok:
        reasons.append("dmarc_not_pass")
    return AuthResult("verified" if not reasons else "failed", reasons)


def body_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


# ---- fake mailbox (tests and local dev) ----------------------------------------------------------
class FakeMailbox(MailboxPort):
    def __init__(self) -> None:
        self.sent: List[OutboundMessage] = []
        self.inbox: List[RawInbound] = []
        self._faults: Dict[str, str] = {}
        self.confirm_delivery = False
        self._uid = 0

    def fail_next(self, method: str, kind: str) -> None:
        """kind: error | timeout_before | timeout_after"""
        self._faults[method] = kind

    def deliver(self, raw: bytes) -> int:
        self._uid += 1
        self.inbox.append(RawInbound(self._uid, raw))
        return self._uid

    def send(self, msg: OutboundMessage) -> SendReceipt:
        kind = self._faults.pop("send", None)
        if kind == "error":
            raise MailError("smtp rejected")
        if kind == "timeout_before":
            raise MailTimeout("timeout before send")
        self.sent.append(msg)
        if kind == "timeout_after":
            raise MailTimeout("timeout after provider accepted")
        return SendReceipt(True, "fake-%d" % len(self.sent), self.confirm_delivery, "250 ok")

    def fetch_new(self, after_uid: int) -> List[RawInbound]:
        if self._faults.pop("fetch", None):
            raise MailError("imap down")
        return [r for r in self.inbox if r.uid > after_uid]


# ---- real SMTP/IMAP adapter (PENDING live verification: no mailbox configured yet) -----------------
class ImapSmtpMailbox(MailboxPort):  # pragma: no cover - needs a real mailbox
    def __init__(self, smtp_host: str, smtp_port: int, imap_host: str, imap_port: int, user: str,
                 password: str, from_addr: str, timeout: float = 20.0) -> None:
        self.cfg = (smtp_host, smtp_port, imap_host, imap_port, user, from_addr, timeout)
        self._password = password

    def __repr__(self) -> str:
        return "ImapSmtpMailbox(user=%s)" % self.cfg[4]

    def send(self, msg: OutboundMessage) -> SendReceipt:
        from email.message import EmailMessage
        smtp_host, smtp_port, _, _, user, from_addr, timeout = self.cfg
        m = EmailMessage()
        m["From"], m["To"], m["Subject"], m["Message-ID"] = from_addr, msg.to, msg.subject, msg.message_id
        m["Auto-Submitted"] = "auto-generated"  # never trigger auto-reply loops
        m.set_content(msg.text)
        if msg.html:
            m.add_alternative(msg.html, subtype="html")
        try:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=timeout) as s:
                s.login(user, self._password)
                s.send_message(m)
        except (socket.timeout, TimeoutError) as e:
            raise MailTimeout("smtp timeout") from e
        except (smtplib.SMTPException, OSError) as e:
            raise MailError("smtp error: %s" % type(e).__name__) from e
        return SendReceipt(True, msg.message_id, False, "accepted by SMTP server")

    def fetch_new(self, after_uid: int) -> List[RawInbound]:
        _, _, imap_host, imap_port, user, _, timeout = self.cfg
        try:
            with imaplib.IMAP4_SSL(imap_host, imap_port, timeout=timeout) as im:
                im.login(user, self._password)
                im.select("INBOX", readonly=True)
                typ, data = im.uid("SEARCH", None, "UID %d:*" % (after_uid + 1))
                out = []
                for u in (data[0].split() if typ == "OK" and data and data[0] else []):
                    if int(u) <= after_uid:
                        continue
                    typ, msgdata = im.uid("FETCH", u, "(BODY.PEEK[])")
                    if typ == "OK" and msgdata and isinstance(msgdata[0], tuple):
                        out.append(RawInbound(int(u), msgdata[0][1]))
                return out
        except (imaplib.IMAP4.error, OSError) as e:
            raise MailError("imap error: %s" % type(e).__name__) from e
