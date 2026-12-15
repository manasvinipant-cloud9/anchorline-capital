"""Pilot end: after the final close, reconcile with the broker, cancel anything still working, verify the account is
flat, record a final snapshot and send the FINAL report (an additional deliverable, not a substitute for the daily one).

Honesty rules: "flat" is claimed only if the broker shows no positions and no open orders AND no local trade is still
active. Anything left is listed with its status; a retry is labelled PLANNED, never described as done."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, List

from . import calendar_xnys as cal
from .clock import Clock
from .lifecycle import TradeManager
from .mail import RecipientPolicy
from .outbox import Outbox
from .pilot import PILOT_END
from .report import build_report, fdt
from .store import TERMINAL_ORDER, Store

ACTIVE = ("entry_pending", "open", "exit_pending", "unknown")


def final_due_time() -> datetime:
    return cal.session_close(PILOT_END) + timedelta(minutes=15)


def make_final_handler(tm: TradeManager, store: Store, clock: Clock, outbox: Outbox, recipients: RecipientPolicy,
                       policy_state: Callable[[], dict]) -> Callable[[datetime], str]:
    def handler(due: datetime) -> str:
        tm.require_leader("final reconcile")
        now = clock.now()
        to = recipients.report_to()  # fails closed: nothing is claimed or sent without a safe recipient
        key = "final_report:%s" % to
        if store.outbox_get(key) is None:
            tm.reconcile()
            cancelled: List[str] = []
            for o in store.nonterminal_orders():
                if o["purpose"] == "entry" and o["broker_order_id"]:
                    try:
                        tm.broker.cancel_order(o["broker_order_id"])
                        cancelled.append(o["symbol"])
                        store.audit(now, "entry_canceled_pilot_end", o["trade_id"], client_order_id=o["client_order_id"])
                    except Exception as e:
                        store.audit(now, "cancel_failed", o["trade_id"], error=str(e)[:200])
            if cancelled:
                tm.reconcile()
            positions = [p for p in tm.broker.get_positions() if p.qty != 0]
            open_orders = tm.broker.list_open_orders()
            active = store.trades_in_states(ACTIVE)
            quarantined = store.quarantine_list()
            tm.store.insert_snapshot(now, tm.broker.get_account(), positions)
            flat = not positions and not open_orders and not active
            L: List[str] = []
            if flat and not quarantined:
                L.append("  Verified at %s: the broker account holds NO positions and NO open orders, and no local trade is still active." % fdt(now))
            else:
                L.append("  NOT FLAT at %s. Remaining items:" % fdt(now))
                for p in positions:
                    L.append("    - broker position: %s x%s" % (p.symbol, p.qty))
                for o in open_orders:
                    L.append("    - broker open order: %s %s %s" % (o.symbol, o.side, o.qty))
                for t in active:
                    L.append("    - local trade %d (%s) still in state '%s'" % (t["id"], t["symbol"], t["state"]))
                for q in quarantined:
                    L.append("    - quarantined unexplained position (never traded by this system): %s x%s" % (q["symbol"], q["qty"]))
                if positions or open_orders or active:
                    L.append("  PLANNED (not done): exit attempts continue at the next market open while the system keeps running. "
                             "A halt, closed market or broker problem can prevent an exit; this is a recorded breach, not a claim of compliance.")
                    store.incident_add(now, "pilot_end_not_flat:%s" % PILOT_END, "pilot_end_not_flat", None,
                                       positions=len(positions), open_orders=len(open_orders), active_trades=len(active))
            if cancelled:
                L.append("  Unfilled entry orders cancelled at pilot end: %s." % ", ".join(sorted(set(cancelled))))
            ps = policy_state()
            rep = build_report(store, PILOT_END, now, ps["entries_enabled"], ps.get("paused", False), ps.get("version", 1),
                               test=recipients.is_test, final=L)
            outbox.enqueue(key, "final_report", to, rep.subject, rep.text, rep.html)
            store.audit(now, "pilot_final_reconciled", None, flat=flat, quarantined=len(quarantined))
        outbox.deliver_pending()
        row = store.outbox_get(key)
        if row["status"] not in ("accepted", "delivered"):
            raise RuntimeError("final report not yet accepted by mail provider (status=%s)" % row["status"])
        return "%s:%s" % (key, row["status"])

    return handler
