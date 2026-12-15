"""Glue: the scheduled job that builds, enqueues (idempotently) and delivers the daily report."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable

from . import calendar_xnys as cal
from .clock import Clock
from .mail import RecipientPolicy
from .outbox import Outbox
from .report import build_report, fdt
from .store import Store


def make_report_handler(store: Store, clock: Clock, outbox: Outbox, recipients: RecipientPolicy,
                        policy_state: Callable[[], dict]) -> Callable[[datetime], str]:
    """policy_state() -> {"entries_enabled": bool, "paused": bool, "version": int}"""

    def handler(due: datetime) -> str:
        session = due.astimezone(cal.NY).date()
        to = recipients.report_to()  # raises RecipientBlocked => job fails closed, nothing is sent
        key = "report:%s:%s" % (session.isoformat(), to)
        if store.outbox_get(key) is None:
            ps = policy_state()
            late = clock.now() - due > timedelta(minutes=5)
            note = ("this report is being sent late: it was due %s and the system was not running or could not send "
                    "it then." % fdt(due)) if late else None
            rep = build_report(store, session, clock.now(), ps["entries_enabled"], ps.get("paused", False),
                               ps.get("version", 1), test=recipients.is_test, late_note=note)
            outbox.enqueue(key, "daily_report", to, rep.subject, rep.text, rep.html)
        outbox.deliver_pending()
        row = store.outbox_get(key)
        if row["status"] not in ("accepted", "delivered"):
            raise RuntimeError("report %s not yet accepted by mail provider (status=%s)" % (key, row["status"]))
        return "%s:%s" % (key, row["status"])

    return handler
