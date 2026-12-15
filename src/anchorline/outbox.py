"""Transactional-style outbox: idempotent by key, retry with backoff, honest receipts.

'accepted' means the provider took the message. It is NEVER reported as 'delivered' unless the
provider says so. Timeouts are ambiguous: the retry reuses the same Message-ID.
"""
from __future__ import annotations

import re
from datetime import timedelta
from typing import Dict, List, Optional

from .clock import Clock
from .mail import MailError, MailTimeout, MailboxPort, OutboundMessage
from .store import Store

MAX_ATTEMPTS = 5
BACKOFF_BASE_S = 60
BACKOFF_CAP_S = 900


class Outbox:
    def __init__(self, store: Store, clock: Clock, mailbox: MailboxPort, domain: str = "anchorline.local") -> None:
        self.store, self.clock, self.mailbox, self.domain = store, clock, mailbox, domain

    def enqueue(self, key: str, kind: str, recipient: str, subject: str, text: str, html: Optional[str] = None) -> bool:
        """Idempotent: a second enqueue with the same key is ignored. Returns True if newly queued."""
        subject = re.sub(r"[\x00-\x1f\x7f\u2028\u2029]+", " ", subject).strip()[:200]  # never let inbound text inject headers
        if not re.match(r"^[^\s,;<>\"()]+@[^\s,;<>\"()]+$", recipient):
            raise ValueError("recipient must be exactly one plain address")
        mid = "<%s@%s>" % (key.replace(" ", "_").replace(":", "."), self.domain)
        return self.store.outbox_enqueue(self.clock.now(), key, kind, recipient, subject, text, html, mid)

    def deliver_pending(self) -> List[Dict[str, str]]:
        out = []
        for row in self.store.outbox_due(self.clock.now()):
            out.append({"key": row["key"], "status": self._send(row)})
        return out

    def _send(self, row: dict) -> str:
        now, key, attempts = self.clock.now(), row["key"], row["attempts"] + 1
        msg = OutboundMessage(row["message_id"], row["recipient"], row["subject"], row["body_text"], row["body_html"])
        try:
            rc = self.mailbox.send(msg)
        except MailTimeout as e:
            self.store.audit(now, "email_timeout_possible_duplicate_on_retry", None, key=key)
            return self._fail(key, attempts, "ambiguous timeout: %s" % e, now)
        except MailError as e:
            return self._fail(key, attempts, str(e), now)
        status = "delivered" if rc.delivered else "accepted"
        self.store.outbox_update(key, status=status, attempts=attempts, sent_at=now, next_attempt_at=None,
                                 receipt="%s:%s" % (status, rc.provider_id or ""), last_error=None)
        self.store.audit(now, "email_" + status, None, key=key, provider_id=rc.provider_id)
        return status

    def _fail(self, key: str, attempts: int, error: str, now) -> str:
        if attempts >= MAX_ATTEMPTS:
            self.store.outbox_update(key, status="failed", attempts=attempts, last_error=error[:200], next_attempt_at=None)
            self.store.incident_add(now, "email_failed:%s" % key, "email_failed", None, error=error[:200])
            return "failed"
        delay = min(BACKOFF_BASE_S * 2 ** (attempts - 1), BACKOFF_CAP_S)
        self.store.outbox_update(key, status="retry", attempts=attempts, last_error=error[:200],
                                 next_attempt_at=now + timedelta(seconds=delay))
        return "retry"
