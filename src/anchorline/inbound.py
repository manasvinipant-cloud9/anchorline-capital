"""Inbound poller. Step 6 only authenticates, classifies and records. It never changes policy and
never sends mail (acknowledgements and policy application are Phase C). Quarantine by default."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .clock import Clock
from .mail import (
    Inbound, MailboxPort, TrustConfig, body_hash, evaluate_auth, parse_raw_email,
)
from .store import Store

_AUTO_SUBJECT = re.compile(r"^\s*(automatic reply|auto[- ]?reply|out of office|undeliverable|delivery status)", re.I)
_FWD_BODY = re.compile(r"(-{3,}\s*forwarded message|begin forwarded message|^>\s)", re.I | re.M)
_SPOOF_NAME = re.compile(r"karthik|squad_1|anchorline", re.I)
_FWD_SUBJECT = re.compile(r"^\s*(fwd?|forwarded):", re.I)


def classify(m: Inbound) -> List[str]:
    """Flags only; flags never grant authority."""
    f: List[str] = []
    h = m.headers
    auto = [v.lower() for v in h.get("auto-submitted", [])]
    prec = [v.lower() for v in h.get("precedence", [])]
    if any(a != "no" for a in auto) or any(p in ("bulk", "junk", "list", "auto_reply") for p in prec) or \
            "list-unsubscribe" in h or "list-id" in h or "x-autoreply" in h or "x-autorespond" in h or \
            _AUTO_SUBJECT.search(m.subject) or (m.from_addr or "").split("@")[0] in ("mailer-daemon", "postmaster", "noreply", "no-reply") or \
            any("multipart/report" in v.lower() for v in h.get("content-type", [])):
        f.append("auto_generated")
    if _FWD_SUBJECT.search(m.subject) or _FWD_BODY.search(m.text):
        f.append("forwarded_or_quoted")
    if m.has_html and m.html_text and m.html_text not in m.text:
        f.append("html_differs_from_plain")
    if m.attachments:
        f.append("has_attachments")
    return f


class InboundPoller:
    def __init__(self, store: Store, clock: Clock, mailbox: MailboxPort, trust: TrustConfig,
                 job: str = "email_poll") -> None:
        self.store, self.clock, self.mailbox, self.trust, self.job = store, clock, mailbox, trust, job

    def _cursor(self) -> int:
        st = self.store.get_job_state(self.job, "cursor")
        return int(st["last_result"]) if st else 0

    def _save_cursor(self, uid: int) -> None:
        self.store.put_job_state(self.job, "cursor", "ok", 0, None, str(uid), self.clock.now())

    def poll(self) -> Dict[str, Any]:
        now, cursor = self.clock.now(), self._cursor()
        raws = self.mailbox.fetch_new(cursor)
        summary = {"new": 0, "duplicates": 0, "authenticated": 0, "quarantined": 0, "ignored": 0}
        for raw in sorted(raws, key=lambda r: r.uid):
            m = parse_raw_email(raw.raw, raw.uid)
            auth = evaluate_auth(m, self.trust)
            flags = classify(m)
            from_karthik = m.from_addr == self.trust.karthik_address.lower()
            if "auto_generated" in flags:
                status, klass = "ignored_auto_generated", "auto_generated"
            elif from_karthik and auth.verified and "forwarded_or_quoted" in flags:
                status, klass = "ignored_forwarded_or_quoted", "karthik_verified_forwarded"
            elif from_karthik and auth.verified:
                status, klass = "authenticated_pending_review", "karthik_verified"  # Phase C may parse it
            elif from_karthik:
                status, klass = "quarantined", "claims_karthik_unverified"
            elif m.from_addr is None:
                status, klass = "quarantined", "malformed_from"
            elif _SPOOF_NAME.search(m.from_display):
                status, klass = "quarantined", "display_name_impersonation"
            else:
                status, klass = "ignored_other_sender", "other_sender"
            added = self.store.inbound_add(
                message_id=m.message_id, uid=raw.uid, from_addr=m.from_addr or "", from_display=m.from_display,
                subject=m.subject[:200], received_at=now, auth_status=auth.status, auth_detail=",".join(auth.reasons),
                classification=klass, status=status, flags=",".join(flags), body_hash=body_hash(m.text),
                excerpt=m.text[:500], attachments=m.attachments,
                body=m.text[:4000] if status == "authenticated_pending_review" else None)
            if not added:
                summary["duplicates"] += 1
            else:
                summary["new"] += 1
                bucket = {"authenticated_pending_review": "authenticated", "quarantined": "quarantined"}.get(status, "ignored")
                summary[bucket] += 1
                if status == "quarantined":
                    self.store.incident_add(now, "inbound_unverified:%s" % m.message_id, "inbound_unverified_control_email",
                                            None, from_addr=m.from_addr, display=m.from_display, reasons=auth.reasons)
                    self.store.audit(now, "inbound_quarantined", None, message_id=m.message_id, reasons=auth.reasons)
                else:
                    self.store.audit(now, "inbound_recorded", None, message_id=m.message_id, status=status)
            self._save_cursor(max(cursor, raw.uid))
            cursor = max(cursor, raw.uid)
        return summary
