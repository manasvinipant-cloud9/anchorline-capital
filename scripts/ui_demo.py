"""Serve the dashboards on SYNTHETIC demo data, for visual QA only.

Isolation guarantees: the database is created fresh in a new temporary directory, it is filled through FakeBroker
(no broker, no network, no keys), and the server binds to 127.0.0.1. The data is obviously fake (tickers DEMO1..).
Never point this at the real local.db and never publish its output.

    PYTHONPATH=src python scripts/ui_demo.py --state full|empty|stale|down --port 8765
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import timedelta
from decimal import Decimal as D

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src"), os.path.join(ROOT, "tests")]

from anchorline.dashboard import AuthConfig, Principal  # noqa: E402
from anchorline.news_store import NewsRepo  # noqa: E402
from anchorline.phasec_store import PhaseCRepo  # noqa: E402
from anchorline.store import Store  # noqa: E402
from anchorline.web import create_app  # noqa: E402
from anchorline.worker import IntervalJob, Worker  # noqa: E402
from helpers import Rig, et  # noqa: E402

TOKENS = {"karthik": "demo-karthik-token-000000000000", "anand": "demo-anand-token-0000000000000", "family": "demo-family01-token-00000000000"}


def build(state: str):
    tmp = tempfile.mkdtemp(prefix="anchorline-ui-demo-")
    store = Store(os.path.join(tmp, "demo.db"))
    r = Rig(when=et(12, 16, 10, 0), store=store)
    for s in ("DEMO1", "DEMO2", "DEMO3", "DEMO4"):
        r.broker.set_price(s, "100")
    if state == "empty":
        return r, tmp
    repo = NewsRepo(store)
    repo.upsert_source("sec_edgar", "SEC EDGAR", "sec_filing")
    repo.upsert_source("prnewswire", "PR Newswire", "issuer_ir")
    now = r.clock.now()
    # equity history: real FakeBroker snapshots every 30 minutes as prices move
    px = [100, 100.4, 101.2, 100.8, 101.9, 102.4, 101.7, 103.1]
    for i, p in enumerate(px):
        r.clock.set(et(12, 16, 6, 30) + timedelta(minutes=30 * i))
        for s in ("DEMO1", "DEMO2"):
            r.broker.set_price(s, str(D(str(p)) + (D("0.6") if s == "DEMO2" else D(0))))
        if i == 2:
            r.enter("DEMO1", "e1", "101.2")
        if i == 4:
            r.enter("DEMO2", "e2", "102.9")
        store.insert_snapshot(r.clock.now(), r.broker.get_account(), r.broker.get_positions())
    r.clock.set(now)
    # news, clusters, signals (every decision code appears once)
    def ev(i, sym, title, src, status="accepted", reason=None):
        return repo._ins("news_event", source_id=src, provider_id="p%d" % i, canonical_url="https://example.com/demo/%d" % i, original_url="https://example.com/demo/%d" % i,
                         title=title, publisher="Demo Wire", original_publisher="Demo %s Inc" % (sym or "Co"), published_at=now - timedelta(hours=i), first_seen_at=now - timedelta(hours=i, minutes=-3),
                         fetched_at=now - timedelta(hours=i), content_hash="h%d" % i, body="Demo article body %d. Synthetic text for visual QA only. /PRNewswire/ DEMO announced results." % i,
                         symbol=sym, cluster_id=None, status=status, reject_reason=reason)
    rows = [(1, "DEMO1", "DEMO1 raises full-year guidance after record quarter", "sec_edgar", "accepted", None), (2, "DEMO2", "DEMO2 wins multi-year defence contract", "prnewswire", "accepted", None),
            (3, "DEMO3", "DEMO3 CFO resigns", "sec_edgar", "accepted", None), (4, "DEMO3", "DEMO3 files routine 8-K", "sec_edgar", "accepted", None), (5, "DEMO4", "DEMO4 announces buyback", "prnewswire", "accepted", None),
            (6, None, "Unmapped press release", "prnewswire", "rejected", "ambiguous_company"), (7, "DEMO2", "Old DEMO2 note", "sec_edgar", "rejected", "stale"), (8, "DEMO4", "DEMO4 partnership update", "sec_edgar", "accepted", None),
            (9, "DEMO1", "DEMO1 analyst day schedule", "prnewswire", "accepted", None), (10, "DEMO3", "DEMO3 equity raise", "sec_edgar", "accepted", None)]
    ids = {i: ev(i, sym, t, s, st, rs) for i, sym, t, s, st, rs in rows}
    def sig(i, sym, decision, score, **kw):
        cid = repo._ins("event_cluster", symbol=sym, first_seen_at=now, last_seen_at=now, title_tokens="x", n_events=1, n_independent=1, evaluated=1, attempts=1)
        base = dict(cluster_id=cid, event_id=ids[i], symbol=sym, event_type=kw.pop("event_type", "guidance_raise"), direction=kw.pop("direction", "positive"), claim=kw.pop("claim", "Synthetic claim for %s" % sym),
                    evidence_excerpt="synthetic verbatim evidence", url="https://example.com/demo/%d" % i, published_at=now - timedelta(hours=i), thesis="Synthetic thesis.", counter_thesis="Synthetic counter-thesis.",
                    score=score, threshold="0.70" if score else None, components=json.dumps({"materiality": 0.8, "novelty": 0.7, "liquidity": 0.9}) if score else None, model="demo-model", decision=decision, created_at=now - timedelta(hours=i))
        base.update(kw)
        return repo._ins("signal", **base)
    sig(1, "DEMO1", "entered", "0.8100", trade_id=1, last_gate="entered")
    sig(2, "DEMO2", "entered", "0.7600", trade_id=2, last_gate="entered", event_type="contract_win")
    sig(3, "DEMO3", "rejected", None, direction="negative", reject_reason="negative_event", event_type="executive_departure")
    sig(4, "DEMO3", "rejected", None, direction="neutral", reject_reason="neutral_event", event_type="routine_filing")
    sig(5, "DEMO4", "candidate", "0.7400", last_gate="no_quote", event_type="buyback")
    sig(8, "DEMO4", "rejected", "0.5500", reject_reason="below_threshold", event_type="partnership")
    sig(9, "DEMO1", "rejected", None, reject_reason="llm_invalid_output:evidence_not_verbatim", direction=None, claim=None, event_type=None)
    sig(10, "DEMO3", "candidate", "0.7200", last_gate="risk:position_cap", event_type="equity_raise")
    # news-intelligence layer: SYNTHETIC rows for visual QA only (DEMO tickers; nothing here came from a real provider)
    from anchorline.news_classify import CLASS_VERSION, classify
    from anchorline.news_intel_store import NewsIntelRepo
    intel = NewsIntelRepo(store)
    for e in repo.all_events():
        c = classify(e["title"], e["body"], "sec_filing" if e["source_id"] == "sec_edgar" else "issuer_ir", bool(e["symbol"]))
        if e["status"] == "accepted":
            intel.put_class(e["id"], c["category"], c["importance"], c["scope"], list(c["matched"]) + [c["status"]], CLASS_VERSION, now)
        intel.put_meta(e["id"], e["source_id"], e["provider_id"], "en", None, [e["symbol"]] if e["symbol"] else [], None, None, None, "ok")
    for eid, a60, pre, ex, vr in ((1, "2.40", "0.10", "2.10", "1.80"), (2, "0.30", "0.60", "0.10", "0.90"), (5, "-0.20", "0.00", "-0.40", "1.10")):
        intel.put_reaction(eid, repo.get_event(eid)["symbol"], "ok", now, ref_ts=now - timedelta(hours=eid), ref_price="100.00", pre_pct=pre, after_15m_pct=a60, after_60m_pct=a60, volume_ratio=vr,
                           bench_symbol="SPY", bench_after_60m_pct="0.30", excess_60m_pct=ex, reaction_min=4, pattern="moved_after_news" if abs(float(a60)) >= 1 else "no_notable_move", bars_used=140)
    intel.put_reaction(3, "DEMO3", "insufficient_data", now, note="no price bar within 10 minutes before the news (market closed or thin trading)")
    intel.put_reaction(4, "DEMO3", "pending", now, note="hour after the news is not complete yet")
    for k, (sid, st, n, calls, lat, err) in enumerate((("alpaca_news", "ok", 12, 2, 240, None), ("alpaca_news", "ok", 9, 2, 310, None), ("finnhub", "not_configured", 0, 0, None, None),
                                                      ("benzinga", "disabled", 0, 0, None, None), ("massive_news", "rate_limited", 0, 1, 90, "http_429"))):
        intel.add_run(now - timedelta(minutes=5 * (5 - k)), sid, st, n, n // 2, 0, n // 3, lat, calls, err)
    for sg in repo.signals():
        intel.add_evidence(sg["id"], sg["event_id"], "primary")
    PhaseCRepo(store).insert_policy_version(version=1, effective_at=now - timedelta(days=1), policy_json=json.dumps({"max_position_pct": "10", "cash_reserve_pct": "5"}), message_id=None, content_hash=None, previous_version=None,
                                            changes_json="{}", sender_evidence="initial defaults (no email)", validation="ok", created_at=now - timedelta(days=1))
    store.incident_add(now - timedelta(hours=2), "demo-1", "reconcile_mismatch_resolved", 1, note="synthetic")
    Worker(store, r.clock, [IntervalJob("cycle", 60, lambda: "ok"), IntervalJob("news_poll", 300, lambda: "polled=8")], "demo", r.tm).tick()
    if state == "stale":
        r.clock.advance(timedelta(minutes=40))
    return r, tmp


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", choices=("full", "empty", "stale", "down"), default="full")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    r, tmp = build(a.state)
    auth = AuthConfig({TOKENS["karthik"]: Principal("karthik"), TOKENS["anand"]: Principal("anand"), TOKENS["family"]: Principal("family", "f01")}, "demo-secret-" + "x" * 30)
    store = r.store
    if a.state == "down":
        class Broken(Store):  # simulates a database that stops answering
            def _q(self, *args, **kw):
                raise RuntimeError("database disconnected")
        store = Broken(os.path.join(tmp, "demo.db"))
    app = create_app(store, r.clock, entries_enabled=a.state != "empty", auth=auth)
    import uvicorn
    print("DEMO (synthetic data) on http://127.0.0.1:%d  state=%s  db=%s" % (a.port, a.state, tmp), flush=True)
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
