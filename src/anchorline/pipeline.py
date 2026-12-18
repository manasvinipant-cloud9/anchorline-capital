"""Signal engine (cluster -> extraction -> verification -> score -> logged signal) and entry engine
(ranked candidates -> time rules -> URL probe -> quote -> risk gate -> persisted intent -> order).

Every candidate is logged with its reasons, rejected ones included. The LLM never reaches the order path.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Callable, Dict, List, Optional, Tuple

from . import calendar_xnys as cal
from .clock import Clock
from .extract import (PROMPT_VERSION, repair_note, Extractor, ExtractorError, ValidationFailure, build_extraction_prompt,
                      validate_extraction)
from .lifecycle import TradeManager
from .news_store import NewsRepo
from .pilot import MISSED_SESSIONS, PILOT_END, PILOT_START
from .risk import Quote, RiskEngine
from .scoring import MarketContext, ScoringConfig, score_signal
from .ssrf import SafeFetcher
from .store import Store

D = Decimal
MAX_ATTEMPTS = 3
# A wide spread is usually a pre-open or open-auction condition, not a verdict on the news. Re-check the same rule
# with fresh quotes once per pass (about every 2 minutes) while the market is open. No threshold is changed.
SPREAD_RETRIES = 20
MarketFn = Callable[[str], Optional[MarketContext]]
QuoteFn = Callable[[str], Optional[Quote]]


class SignalEngine:
    def __init__(self, store: Store, clock: Clock, extractor: Extractor, market: MarketFn,
                 cfg: Optional[ScoringConfig] = None, reliability: Callable[[str], float] = lambda source_id: 1.0,
                 ledger=None, prices=None) -> None:
        self.ledger, self.prices = ledger, prices
        self.store, self.clock, self.extractor, self.market = store, clock, extractor, market
        self.cfg, self.reliability, self.repo = cfg or ScoringConfig(), reliability, NewsRepo(store)

    def evaluate_pending(self) -> List[int]:
        out = []
        for c in self.repo.unevaluated_clusters():
            sid = self._evaluate(c)
            if sid is not None:
                out.append(sid)
        return out

    def _primary(self, cid: int) -> dict:
        evs = self.repo.events_for_cluster(cid)
        originals = [e for e in evs if not e["syndicated"]] or evs
        return min(originals, key=lambda e: (e["published_at"], e["id"]))

    def _finish(self, c: dict, ev: dict, decision: str, reason: Optional[str], **extra) -> int:
        sid = self.repo.insert_signal(cluster_id=c["id"], event_id=ev["id"], symbol=c["symbol"], url=ev["original_url"],
                                      published_at=ev["published_at"], decision=decision, reject_reason=reason,
                                      created_at=self.clock.now(), scoring_version=self.cfg.version,
                                      prompt_version=PROMPT_VERSION, **extra)
        self.repo.update_cluster(c["id"], evaluated=1)
        self._record_evidence(sid, c, ev)
        self.store.audit(self.clock.now(), "signal_logged", None, signal=sid, symbol=c["symbol"], decision=decision,
                         reason=reason)
        return sid

    def _record_evidence(self, sid: int, c: dict, ev: dict) -> None:
        """Traceability only: which articles stood behind this decision. Nothing here feeds the score or any gate."""
        try:
            from .news_intel_store import NewsIntelRepo
            intel = NewsIntelRepo(self.store)
            intel.add_evidence(sid, ev["id"], "primary")
            for e in self.repo.events_for_cluster(c["id"]):
                if e["id"] != ev["id"]:
                    intel.add_evidence(sid, e["id"], "corroborating")
            since = (self.clock.now() - timedelta(hours=24)).isoformat()
            for e in [x for x in self.repo.all_events() if x["symbol"] == c["symbol"] and x["status"] == "accepted"
                      and x["cluster_id"] != c["id"] and x["published_at"] >= since][-5:]:
                intel.add_evidence(sid, e["id"], "context")
        except Exception:  # an audit-trail problem must never change a trading decision
            self.store.audit(self.clock.now(), "evidence_trace_failed", None, signal=sid)

    def _retry_or_give_up(self, c: dict, ev: dict, why: str) -> Optional[int]:
        attempts = c["attempts"] + 1
        self.repo.update_cluster(c["id"], attempts=attempts)
        if attempts >= MAX_ATTEMPTS:
            return self._finish(c, ev, "rejected", why + "_gave_up")
        return None  # stays unevaluated; retried next cycle

    def _evaluate(self, c: dict) -> Optional[int]:
        now, ev = self.clock.now(), self._primary(c["id"])
        if c["attempts"] > 0 and not cal.is_market_open(now):
            return None  # a deferred item waits for the open: nothing can be bought before it, so do not burn attempts
        repair = None  # at most ONE repair call, and the same strict validator judges it
        for pass_no in (0, 1):
            system, user = build_extraction_prompt(ev["title"], ev["publisher"], ev["published_at"], ev["body"], repair)
            try:
                reply = self.extractor.extract(system, user)
            except ExtractorError as e:
                self.store.audit(now, "extractor_unavailable", None, cluster=c["id"], error=str(e)[:200])
                return self._retry_or_give_up(c, ev, "llm_unavailable")
            if self.ledger is not None:  # cost is recorded per call whether or not the output is usable
                from .costs import PriceTable
                self.ledger.record_llm(reply.model, reply.input_tokens, reply.output_tokens, self.prices or PriceTable(),
                                       ref="llm:cluster%d:attempt%d%s" % (c["id"], c["attempts"], ":repair" if pass_no else ""))
            meta = dict(model=reply.model, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens)
            try:
                ex = validate_extraction(reply.text, ev["title"], ev["body"])
                if pass_no:
                    self.store.audit(now, "extraction_repaired", None, cluster=c["id"])
                break
            except ValidationFailure as e:
                if pass_no:
                    return self._finish(c, ev, "rejected", "llm_invalid_output:%s" % e, **meta)
                self.store.audit(now, "extraction_repair_requested", None, cluster=c["id"], code=str(e)[:60])
                repair = repair_note(str(e))

        src = self.repo.get_source(ev["source_id"])
        facts = dict(event_type=ex.event_type, direction=ex.direction, claim=ex.claim,
                     evidence_excerpt=ex.evidence_excerpt, thesis=ex.thesis, counter_thesis=ex.counter_thesis,
                     horizon_days=ex.horizon_days, source_kind=src["kind"], **meta)
        if ex.direction == "negative":
            sid = self._finish(c, ev, "rejected", "negative_event", **facts)
            self._flag_open_trade(c["symbol"], sid)
            return sid
        if ex.direction == "neutral":
            return self._finish(c, ev, "rejected", "neutral_event", **facts)

        mkt = self.market(c["symbol"])
        if mkt is None:
            return self._retry_or_give_up(c, ev, "no_market_data")
        age = now - datetime.fromisoformat(ev["published_at"])
        res = score_signal(ex, src["kind"], c["n_independent"], mkt, age, self.cfg, self.reliability(ev["source_id"]))
        if res.reject_reason == "spread_too_wide":
            nxt = c["attempts"] + 1 if cal.is_market_open(now) else max(1, c["attempts"])
            if nxt < SPREAD_RETRIES:
                self.repo.update_cluster(c["id"], attempts=nxt)
                self.store.audit(now, "spread_deferred", None, cluster=c["id"], symbol=c["symbol"], attempt=nxt)
                return None  # stays unevaluated; the same checks run again on fresh data
        facts.update(components=json.dumps(res.components, sort_keys=True), score="%.4f" % res.score,
                     threshold="%.2f" % res.threshold, source_multiplier="%.2f" % res.multiplier,
                     expiry_at=now + timedelta(hours=ex.expiry_hours))
        return self._finish(c, ev, "candidate" if res.passed else "rejected", res.reject_reason, **facts)

    def _flag_open_trade(self, symbol: str, signal_id: int) -> None:
        for t in self.store.trades_in_states(("open",)):
            if t["symbol"] == symbol and NewsRepo(self.store).exit_request_add(
                    self.clock.now(), t["id"], "thesis_invalidated", signal_id):
                self.store.audit(self.clock.now(), "thesis_invalidation_flagged", t["id"], signal=signal_id)


def entries_window_open(now: datetime) -> Tuple[bool, str]:
    today = now.astimezone(cal.NY).date()
    if not (PILOT_START <= today <= PILOT_END) or not cal.is_session(today):
        return False, "outside_pilot_window"
    if today in MISSED_SESSIONS:
        return False, "missed_session"
    if not cal.is_market_open(now):
        return False, "market_closed"
    if now >= cal.liquidation_start(today):
        return False, "liquidation_window"  # never open a position we are about to force-sell
    return True, "ok"


class EntryEngine:
    def __init__(self, store: Store, clock: Clock, tm: TradeManager, risk: RiskEngine, quotes: QuoteFn,
                 fetcher: SafeFetcher, day_start_equity: Callable[[], Optional[Decimal]] = lambda: None) -> None:
        self.store, self.clock, self.tm, self.risk, self.quotes, self.fetcher = store, clock, tm, risk, quotes, fetcher
        self.repo, self.day_start_equity = NewsRepo(store), day_start_equity

    def enter_best(self) -> List[Tuple[int, str]]:
        now = self.clock.now()
        results: List[Tuple[int, str]] = []
        ok, why = entries_window_open(now)
        cands = sorted(self.repo.signals("candidate"), key=lambda s: -float(s["score"] or 0))
        for s in cands:
            if s["expiry_at"] and datetime.fromisoformat(s["expiry_at"]) <= now:
                self.repo.update_signal(s["id"], decision="expired")
                results.append((s["id"], "expired"))
                continue
            if not ok:
                self.repo.update_signal(s["id"], last_gate=why)
                results.append((s["id"], "waiting:" + why))
                continue
            results.append((s["id"], self._try(s, now)))
        return results

    def _try(self, s: dict, now: datetime) -> str:
        today = now.astimezone(cal.NY).date()
        if today == PILOT_END and (s["horizon_days"] or 3) > 1:
            self.repo.update_signal(s["id"], last_gate="no_time_for_multiday_thesis")
            return "waiting:no_time_for_multiday_thesis"
        probe = self.fetcher.probe(s["url"])
        self.repo.update_signal(s["id"], url_probe="%s@%s" % (probe.reason, now.isoformat()))
        if not probe.ok:
            self.repo.update_signal(s["id"], decision="skipped", last_gate="url_probe_failed:" + probe.reason)
            return "skipped:url_probe_failed"
        q = self.quotes(s["symbol"])
        if q is None:
            self.repo.update_signal(s["id"], last_gate="no_quote")
            return "waiting:no_quote"
        limit = q.ask.quantize(D("0.01"), rounding=ROUND_CEILING)
        broker = self.tm.broker
        cid = "ent-s%d" % s["id"]
        dec = self.risk.evaluate_buy(s["symbol"], limit, q, broker.get_account(), broker.get_positions(),
                                     broker.list_open_orders(), now, cid, market_open=True,
                                     day_start_equity=self.day_start_equity())
        if not dec.approved:
            self.repo.update_signal(s["id"], last_gate="risk:" + dec.reason)
            return "waiting:risk:" + dec.reason
        tid = self.tm.open_trade(dec, event_ref=s["url"])
        self.repo.update_signal(s["id"], decision="entered", trade_id=tid, last_gate="entered")
        return "entered"
