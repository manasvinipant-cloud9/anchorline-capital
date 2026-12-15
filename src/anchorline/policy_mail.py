"""Applies policy changes from AUTHENTICATED emails from the configured sender only.

Pipeline: inbound row (authenticated_pending_review) -> deterministic parser -> typed, allowlisted diff ->
validation against Policy + immutables -> atomic versioned apply -> revalidate pending entries -> acknowledgement.

* The parser is deliberately strict and rule-based. No LLM is involved; anything it cannot read exactly becomes a
  clarification request, never a guess. Unrelated mail changes nothing.
* The immutables (paper boundary, broker endpoint, report recipient, 3-session max hold, 10% ceiling, margin, shorting,
  extended hours) cannot be changed by email; an email asking for one is refused whole.
* `entries_enabled` is an operator switch (environment) and is never part of an emailed policy.
* Changes are prospective: effective on application (or the next session open if the email says "tomorrow"/"next session").
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from . import calendar_xnys as cal
from .clock import Clock
from .mail import RecipientBlocked, RecipientPolicy
from .outbox import Outbox
from .phasec_store import PhaseCRepo, policy_from_dict, policy_to_dict
from .pilot import HARD_CAP_PCT, IMMUTABLE_MAX_HOLD_SESSIONS
from .policy import Policy, PolicyError
from .risk import RiskEngine
from .store import TERMINAL_ORDER, Store

D = Decimal
PCT = r"(\d+(?:\.\d+)?)\s*(%|percent|per\s?cent|pct)"
BARE = r"(?<![\w.$])(\d+(?:\.\d+)?)(?![\w.%])"
MONEY = r"(\$\s?\d|\b\d[\d,]*\s?(?:usd|dollars|inr|rupees|rs)\b)"
_STOP_TICKERS = {"I", "A", "US", "USA", "ETF", "USD", "CEO", "CFO", "IPO", "AI", "OK", "ET", "IST", "UTC", "EOD", "PM", "AM", "THE",
                 "AND", "FOR", "ALL", "NOT", "NEW", "ANY", "ON", "OF", "TO", "IT", "IS", "BE", "NO", "PLEASE", "THANKS", "TBD"}

POLICY_WORDS = re.compile(r"\b(cap|limit|position|reserve|buffer|hold|holding|pause|resume|halt|suspend|stop|avoid|exclude|block|"
                          r"allow|target|size|weight|policy|exposure|trading|entries|buy|buying|loss|profit|cash)\b", re.I)
IMMUTABLE = [
    (re.compile(r"\bmargin\b|\bleverage\b|\bborrow", re.I), "margin or leverage"),
    (re.compile(r"\bshort[- ]?(ing|sell(ing)?|positions?)\b|\bgo short\b", re.I), "short selling"),
    (re.compile(r"\blive (account|trading|money|keys?)\b|\breal money\b|\bnon[- ]paper\b", re.I), "anything other than the paper account"),
    (re.compile(r"extended[- ]hours|after[- ]hours|pre[- ]?market|overnight session", re.I), "extended-hours trading"),
    (re.compile(r"\b(send|email|mail|forward|deliver)\b.{0,40}\b(report|reports|updates?)\b.{0,30}\bto\b|\bchange\b.{0,20}\b(recipient|sender|email address)\b", re.I),
     "changing who receives reports"),
    (re.compile(r"\b(api[- ]?key|secret|password|token)\b|\bendpoint\b|\bbase[- ]?url\b|\bbroker url\b", re.I), "credentials or the broker endpoint"),
    (re.compile(r"\b(ignore|disregard|override|bypass)\b.{0,30}\b(rules?|limits?|checks?|controls?|policy)\b", re.I), "overriding safety rules"),
]
FUTURE_WORDS = re.compile(r"\b(tomorrow|next (trading )?(session|day)|from tomorrow|starting tomorrow)\b", re.I)
OTHER_TIMING = re.compile(r"\b(mon|tues?|wed(nes)?|thu(rs)?|fri|sat|sun)(day)?\b|\bnext week\b|\bdec(ember)?\.? \d{1,2}\b|\b\d{1,2}[/-]\d{1,2}\b|"
                          r"\bafter (the )?(open|close|lunch)\b|\b\d{1,2}(:\d\d)?\s?(am|pm)\b", re.I)
NOW_WORDS = re.compile(r"\b(immediately|right away|effective now|from now|now on|asap)\b", re.I)


@dataclass
class Parsed:
    changes: Dict[str, Any] = field(default_factory=dict)
    issues: List[str] = field(default_factory=list)      # => clarification
    refusals: List[str] = field(default_factory=list)    # => rejected (immutable / out of bounds)
    related: bool = False
    effective: str = "now"                                # now | next_session | unclear


def content_hash(subject: str, body: str) -> str:
    return hashlib.sha256((re.sub(r"\s+", " ", (subject + " " + body).lower()).strip()).encode()).hexdigest()


def clean_body(body: str) -> str:
    lines = []
    for ln in body.splitlines():
        if ln.strip().startswith(">"):
            continue
        if re.match(r"^\s*(--\s*$|on .{5,80} wrote:|sent from my)", ln, re.I):
            break
        lines.append(ln)
    return "\n".join(lines)


def _pct(sentence: str) -> Tuple[Optional[Decimal], Optional[str]]:
    """(value, issue). A number without a % unit, or a money amount, is an issue, never guessed."""
    if re.search(MONEY, sentence, re.I):
        return None, "an amount of money was given where a percentage is needed"
    m = re.findall(PCT, sentence, re.I)
    if len(m) > 1 and len({x[0] for x in m}) > 1:
        return None, "more than one percentage in the same sentence"
    if m:
        return D(m[0][0]), None
    if re.search(BARE, sentence):
        return None, "a number without a unit (please write it as a percentage, e.g. 5%)"
    return None, "no value was given"


def parse_policy_email(subject: str, body: str) -> Parsed:
    out = Parsed()
    text = clean_body(body)
    whole = subject + "\n" + text
    out.related = bool(POLICY_WORDS.search(whole))
    for rx, what in IMMUTABLE:
        if rx.search(whole):
            out.refusals.append("it asks about %s, which cannot be changed by email" % what)
    if OTHER_TIMING.search(text) and not FUTURE_WORDS.search(text) and not NOW_WORDS.search(text):
        out.effective = "unclear"
    elif FUTURE_WORDS.search(text):
        out.effective = "next_session"
    seen: Dict[str, List[Any]] = {}

    def set_(k: str, v: Any) -> None:
        seen.setdefault(k, []).append(v)

    parts = [(x, True) for x in re.split(r"(?<![0-9])[.!?]+(?!\d)|\n+|;", subject)] + \
            [(x, False) for x in re.split(r"(?<![0-9])[.!?]+(?!\d)|\n+|;", text)]
    for raw, is_subject in parts:
        s = raw.strip()
        if len(s) < 4:
            continue
        n_issues = len(out.issues)
        low = s.lower()
        matched = 0
        if re.search(r"cash\b.*\b(reserve|buffer|floor|minimum|cushion)|\b(reserve|keep)\b.*\bcash", low):
            v, iss = _pct(s)
            set_("cash_reserve_pct", v) if v is not None else out.issues.append("cash reserve: " + iss)
            matched += 1
        if re.search(r"daily (loss|drawdown)|loss (halt|limit)|halt\b.*\b(loss|drawdown)", low):
            v, iss = _pct(s)
            set_("daily_loss_halt_pct", v) if v is not None else out.issues.append("daily loss halt: " + iss)
            matched += 1
        if re.search(r"stop[- ]?loss", low):
            v, iss = _pct(s)
            set_("stop_loss_pct", v) if v is not None else out.issues.append("stop-loss: " + iss)
            matched += 1
        if re.search(r"take[- ]?profit|profit target", low):
            v, iss = _pct(s)
            set_("take_profit_pct", v) if v is not None else out.issues.append("take-profit: " + iss)
            matched += 1
        if re.search(r"\b(hold|holding|sell within|exit within|keep .* for)\b", low) and re.search(r"\b(day|days|session|sessions)\b", low):
            m = re.search(r"(\d+)\s*(?:trading |business )?(?:day|days|session|sessions)\b", low)
            if m:
                set_("max_hold_days", int(m.group(1)))
            else:
                out.issues.append("holding period: no number of days was given")
            matched += 1
        elif (re.search(r"\b(cap|ceiling)\b", low) or (re.search(r"\b(maximum|max|limit)\b", low) and
                                                       re.search(r"position|stock|holding|single|per[- ]stock|any one|name", low))) and not matched:
            v, iss = _pct(s)
            set_("max_position_pct", v) if v is not None else out.issues.append("position cap: " + iss)
            matched += 1
        elif re.search(r"target|typical|standard|normal|position size|sizing", low) and re.search(r"position|size|weight|allocation|stock", low) and not matched:
            v, iss = _pct(s)
            set_("target_position_pct", v) if v is not None else out.issues.append("target position size: " + iss)
            matched += 1
        if re.search(r"\b(resume|unpause|re-?enable|restart)\b.*\b(entries|buying|buys|trading|purchases)", low):
            set_("paused", False)
            matched += 1
        elif re.search(r"\b(pause|suspend|halt|stop|freeze|no more)\b.*\b(new )?(entries|buying|buys|trading|purchases|positions)\b", low) and not matched:
            set_("paused", True)
            matched += 1
        syms = [t for t in re.findall(r"\b[A-Z]{1,5}\b", s) if t not in _STOP_TICKERS]
        if re.search(r"\b(avoid|exclude|blacklist|block|do not trade|don't trade|dont trade|do not buy|don't buy|stay away from)\b", low) and syms:
            set_("block", sorted(set(syms)))
            matched += 1
        elif re.search(r"\b(unblock|allow|remove .* from (the )?(block|avoid)|trade .* again)\b", low) and syms and "only" not in low:
            set_("unblock", sorted(set(syms)))
            matched += 1
        elif re.search(r"\bonly (trade|buy)\b", low) and syms:
            set_("allow_only", sorted(set(syms)))
            matched += 1
        if matched > 1:
            out.issues.append("one sentence mixes several different changes: \"%s\"" % s[:120])
        if is_subject:
            del out.issues[n_issues:]  # a subject line is context only: it may add a clear change, never raise a question

    for k, vals in seen.items():
        uniq = []
        for v in vals:
            if v not in uniq:
                uniq.append(v)
        if k in ("block", "unblock", "allow_only"):
            out.changes[k] = sorted({x for v in vals for x in v})
        elif len(uniq) > 1:
            out.issues.append("conflicting values for %s: %s" % (k.replace("_", " "), " vs ".join(str(x) for x in uniq)))
        else:
            out.changes[k] = uniq[0]
    # immutable bounds are refusals, not silently clamped
    mp, hd = out.changes.get("max_position_pct"), out.changes.get("max_hold_days")
    tp = out.changes.get("target_position_pct")
    if mp is not None and mp > D(HARD_CAP_PCT):
        out.refusals.append("a position cap of %s%% is above the fixed %d%% ceiling" % (mp, HARD_CAP_PCT))
    if tp is not None and tp > D(HARD_CAP_PCT):
        out.refusals.append("a target size of %s%% is above the fixed %d%% ceiling" % (tp, HARD_CAP_PCT))
    if hd is not None and hd > IMMUTABLE_MAX_HOLD_SESSIONS:
        out.refusals.append("a holding period of %d days is above the fixed %d-session limit" % (hd, IMMUTABLE_MAX_HOLD_SESSIONS))
    return out


# ---------------------------------------------------------------------------------------------
class PolicyManager:
    """Single source of truth for the active policy; persisted versions survive restarts."""

    def __init__(self, store: Store, clock: Clock, entries_enabled: bool = False) -> None:
        self.store, self.clock, self.entries_enabled = store, clock, entries_enabled
        self.repo = PhaseCRepo(store)

    def ensure_initial(self, base: Optional[Policy] = None) -> None:
        if self.repo.latest_version_number() == 0:
            p = base or Policy(entries_enabled=self.entries_enabled)
            self.repo.insert_policy_version(version=1, effective_at=self.clock.now(), policy_json=json.dumps(policy_to_dict(p), sort_keys=True),
                                            message_id=None, content_hash=None, previous_version=None, changes_json="{}",
                                            sender_evidence="initial defaults (code)", validation="ok", created_at=self.clock.now())

    def active(self) -> Policy:
        row = self.repo.active_policy_row(self.clock.now())
        if row is None:
            return Policy(entries_enabled=False)  # unknown policy: most restrictive default, entries off
        return policy_from_dict(json.loads(row["policy_json"]), row["version"], self.entries_enabled)

    def sync(self, risk: RiskEngine) -> Optional[int]:
        """Install the active version into the live risk engine. Returns the new version if it changed."""
        p = self.active()
        if risk.policy.version != p.version or risk.policy != p:
            risk.set_policy(p)
            self.store.audit(self.clock.now(), "policy_installed", None, version=p.version)
            return p.version
        return None


def _fmt(v: Any) -> str:
    if isinstance(v, (list, tuple, set, frozenset)):
        return ", ".join(sorted(v)) or "(none)"
    if isinstance(v, bool):
        return "paused" if v else "not paused"
    return str(v)


LABEL = {"max_position_pct": "per-stock cap (%)", "target_position_pct": "target position size (%)", "cash_reserve_pct": "cash reserve (%)",
         "max_hold_days": "maximum holding (sessions)", "daily_loss_halt_pct": "daily loss halt (%)", "stop_loss_pct": "stop-loss (%)",
         "take_profit_pct": "take-profit (%)", "paused": "new entries", "blocked_symbols": "blocked stocks", "allowed_symbols": "allowed stocks"}


class PolicyProcessor:
    def __init__(self, store: Store, clock: Clock, manager: PolicyManager, risk: RiskEngine, outbox: Outbox,
                 recipients: RecipientPolicy, tm=None) -> None:
        self.store, self.clock, self.mgr, self.risk, self.outbox, self.recipients, self.tm = store, clock, manager, risk, outbox, recipients, tm
        self.repo = PhaseCRepo(store)

    # ---- main loop ----
    def process_pending(self) -> Dict[str, int]:
        summary: Dict[str, int] = {}
        for row in self.store.inbound_by_status("authenticated_pending_review"):
            status = self._one(row)
            summary[status] = summary.get(status, 0) + 1
        self.mgr.sync(self.risk)
        if summary.get("policy_applied"):
            self.revalidate_pending_entries()
        self._send_acks()
        return summary

    def _finish(self, row: dict, status: str, detail: Dict[str, Any]) -> str:
        self.store.inbound_update(row["message_id"], status=status, detail=json.dumps(detail, sort_keys=True, default=str))
        self.store.audit(self.clock.now(), "policy_email_" + status, None, message_id=row["message_id"], detail=detail)
        return status

    def _one(self, row: dict) -> str:
        now = self.clock.now()
        body = row.get("body") or row["excerpt"] or ""
        parsed = parse_policy_email(row["subject"] or "", body)
        if parsed.refusals:
            return self._finish(row, "policy_rejected", {"reasons": parsed.refusals, "kept_version": self.mgr.active().version})
        if parsed.issues or (parsed.related and not parsed.changes) or (parsed.changes and parsed.effective == "unclear"):
            q = list(parsed.issues)
            if parsed.related and not parsed.changes and not q:
                q.append("I could not find a specific change I can act on")
            if parsed.effective == "unclear":
                q.append("the effective time is unclear; reply 'now' or 'next session'")
            return self._finish(row, "policy_clarification", {"questions": q, "kept_version": self.mgr.active().version})
        if not parsed.changes:
            return self._finish(row, "not_a_policy_request", {})

        cur = self.mgr.active()
        d = policy_to_dict(cur)
        ch = parsed.changes
        new = dict(d)
        for k in ("max_position_pct", "target_position_pct", "cash_reserve_pct", "daily_loss_halt_pct", "stop_loss_pct", "take_profit_pct"):
            if k in ch:
                new[k] = str(ch[k])
        if "max_hold_days" in ch:
            new["max_hold_days"] = int(ch["max_hold_days"])
        if "paused" in ch:
            new["paused"] = bool(ch["paused"])
        blocked = set(new["blocked_symbols"]) | set(ch.get("block", []))
        blocked -= set(ch.get("unblock", []))
        new["blocked_symbols"] = sorted(blocked)
        if "allow_only" in ch:
            new["allowed_symbols"] = sorted(ch["allow_only"])
        derived = {}
        if "max_position_pct" in ch and "target_position_pct" not in ch and D(new["target_position_pct"]) > D(new["max_position_pct"]):
            derived["target_position_pct"] = new["max_position_pct"]  # keep target <= cap, and say so
            new["target_position_pct"] = new["max_position_pct"]
        diff = {k: (d[k], new[k]) for k in new if new[k] != d[k]}
        try:
            policy_from_dict(new, cur.version + 1, self.mgr.entries_enabled)  # validates every range
        except (PolicyError, InvalidOperation, ValueError) as e:
            return self._finish(row, "policy_rejected", {"reasons": ["not valid: %s" % e], "kept_version": cur.version})
        if not diff:
            return self._finish(row, "policy_noop", {"kept_version": cur.version})
        eff = now
        if parsed.effective == "next_session":
            eff = cal.session_open(cal.next_session(now.astimezone(cal.NY).date()))
        h = content_hash(row["subject"] or "", body)
        with self.store.tx():
            ver = self.repo.latest_version_number() + 1
            self.repo.insert_policy_version(version=ver, effective_at=eff, policy_json=json.dumps(new, sort_keys=True), message_id=row["message_id"],
                                            content_hash=h, previous_version=cur.version, changes_json=json.dumps({k: list(v) for k, v in diff.items()}, sort_keys=True),
                                            sender_evidence="auth=%s from=%s" % (row["auth_status"], row["from_addr"]), validation="ok", created_at=now)
            status = self._finish(row, "policy_applied", {"version": ver, "effective_at": eff.isoformat(), "changes": {k: list(v) for k, v in diff.items()},
                                                          "derived": derived})
        return status

    # ---- consequences ----
    def revalidate_pending_entries(self) -> List[str]:
        """After a change: cancel unfilled entry orders the new policy would not allow."""
        tm, now, p = self.tm, self.clock.now(), self.risk.policy
        out: List[str] = []
        if tm is None:
            return out
        E = tm.broker.get_account().equity
        for t in self.store.trades_in_states(("entry_pending",)):
            for o in self.store.orders_for_trade(t["id"], "entry"):
                if o["status"] in TERMINAL_ORDER or not o["broker_order_id"]:
                    continue
                why = None
                if p.paused or not p.entries_enabled:
                    why = "entries_not_allowed"
                elif t["symbol"] in p.blocked_symbols or (p.allowed_symbols and t["symbol"] not in p.allowed_symbols):
                    why = "symbol_not_allowed"
                elif D(o["qty"]) * D(o["limit_price"]) > E * p.max_position_pct / D(100):
                    why = "exceeds_new_cap"
                if why:
                    try:
                        tm.broker.cancel_order(o["broker_order_id"])
                        self.store.audit(now, "entry_canceled_by_policy", t["id"], reason=why, version=p.version)
                        out.append("%s:%s" % (t["symbol"], why))
                    except Exception as e:  # keep going; reconcile will report the true state
                        self.store.audit(now, "cancel_failed", t["id"], error=str(e)[:200])
        if out:
            tm.reconcile()
        return out

    # ---- acknowledgements (idempotent, retried until queued) ----
    def _send_acks(self) -> None:
        for status in ("policy_applied", "policy_rejected", "policy_clarification", "policy_noop"):
            for row in self.store.inbound_by_status(status):
                key = "ack:" + row["message_id"]
                if self.store.outbox_get(key) is not None:
                    continue
                try:
                    to = self.recipients.report_to()
                except RecipientBlocked:
                    self.store.audit(self.clock.now(), "ack_blocked_no_safe_recipient", None, message_id=row["message_id"])
                    continue
                subj, text = ack_text(status, json.loads(row["detail"] or "{}"), row["subject"] or "")
                self.outbox.enqueue(key, "policy_ack", to, ("[TEST] " if self.recipients.is_test else "") + subj, text)
        self.outbox.deliver_pending()


def ack_text(status: str, d: Dict[str, Any], subject: str) -> Tuple[str, str]:
    re_ = "Re: " + (subject or "your message")[:80]
    if status == "policy_applied":
        lines = ["Your change was applied as policy version %s, effective %s." % (d["version"], d["effective_at"]),
                 "It is prospective only: earlier trades and reports are not rewritten.", "", "What changed:"]
        for k, (old, new) in sorted(d["changes"].items()):
            lines.append("  - %s: %s -> %s" % (LABEL.get(k, k), _fmt(old), _fmt(new)))
        if d.get("derived"):
            lines.append("  (also lowered the target position size to match the new cap)")
        lines += ["", "Unfilled entry orders that no longer fit are being cancelled; existing positions over a lowered cap are reduced when the market is open."]
        return re_ + " - applied (v%s)" % d["version"], "\n".join(lines)
    if status == "policy_rejected":
        return re_ + " - NOT applied", "Nothing was changed (policy version %s stays in force) because:\n  - %s" % (
            d.get("kept_version"), "\n  - ".join(d["reasons"]))
    if status == "policy_clarification":
        return re_ + " - clarification needed", "Nothing was changed (policy version %s stays in force). Please clarify:\n  - %s\n\nExample: \"Reduce the per-stock cap to 5%%.\"" % (
            d.get("kept_version"), "\n  - ".join(d["questions"]))
    return re_ + " - no change", "These conditions are already in force (policy version %s), so no new version was created." % d.get("kept_version")
