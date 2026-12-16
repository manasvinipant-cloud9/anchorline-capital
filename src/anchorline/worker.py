"""Always-on worker: lease-elected leader, persisted job schedule, restart recovery.

Only the lease holder runs jobs or submits orders. A new leader (or a leader returning after its
lease expired) reconciles with the broker BEFORE running anything else.
Run locally:  BROKER_MODE=fake .venv/bin/python -m anchorline.worker
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from . import calendar_xnys as cal
from .clock import Clock, SystemClock
from .lifecycle import NotLeaderError, TradeManager
from .pilot import MISSED_SESSIONS, PILOT_END, PILOT_START
from .store import Store

MAX_ATTEMPTS = 6
LATE_AFTER = timedelta(minutes=5)


@dataclass
class IntervalJob:
    name: str
    seconds: int
    handler: Callable[[], Any]


@dataclass
class TimedJob:
    """Runs once per due time (e.g. each pre-open report). Late runs after a restart still happen."""
    name: str
    due_times: Sequence[datetime]
    handler: Callable[[datetime], Any]


Job = Union[IntervalJob, TimedJob]


def report_due_times() -> List[datetime]:
    """09:00 ET (19:30 IST) on every pilot session, plus the sessions after for the final report."""
    return [cal.report_time(d) for d in cal.sessions_between(PILOT_START, PILOT_END) if d not in MISSED_SESSIONS]


class Worker:
    def __init__(self, store: Store, clock: Clock, jobs: Sequence[Job], holder: str,
                 tm: Optional[TradeManager] = None, lease_name: str = "trader", lease_ttl: int = 30,
                 backoff_base: int = 60, backoff_cap: int = 900) -> None:
        self.store, self.clock, self.jobs, self.holder, self.tm = store, clock, list(jobs), holder, tm
        self.lease_name, self.ttl = lease_name, lease_ttl
        self.backoff_base, self.backoff_cap = backoff_base, backoff_cap
        self._epoch: Optional[int] = None
        if tm is not None:
            tm.guard = self.is_leader

    def is_leader(self) -> bool:
        return self._epoch is not None and self.store.lease_held(self.lease_name, self.holder, self._epoch,
                                                                 self.clock.now())

    # ---- one scheduling pass ----------------------------------------------------
    def tick(self) -> Dict[str, Any]:
        now = self.clock.now()
        epoch = self.store.acquire_lease(self.lease_name, self.holder, now, self.ttl)
        if epoch is None:
            self._epoch = None
            return {"leader": False, "ran": []}
        if epoch != self._epoch:
            self._epoch = epoch
            self.store.audit(now, "leader_elected", None, holder=self.holder, epoch=epoch)
            self._recover(now)
        ran: List[Any] = []
        for job in self.jobs:
            try:
                ran.extend(self._run_interval(job, now) if isinstance(job, IntervalJob) else self._run_timed(job, now))
            except NotLeaderError:
                self._epoch = None
                self.store.audit(self.clock.now(), "leadership_lost_mid_tick", None, holder=self.holder)
                return {"leader": False, "ran": ran}
        return {"leader": True, "epoch": epoch, "ran": ran}

    def _recover(self, now: datetime) -> None:
        """Broker first: reconcile before any job runs after (re)election."""
        if self.tm is None:
            return
        try:
            self.tm.reconcile()
            self.store.audit(now, "recovery_reconciled", None, holder=self.holder)
        except Exception as e:  # recovery failure must be visible, and entries stay blocked by the breaker
            self.store.audit(now, "recovery_failed", None, error=str(e))
            self.tm.risk.breaker.trip("recovery_failed")

    def _run_interval(self, job: IntervalJob, now: datetime) -> list:
        st = self.store.get_job_state(job.name, "interval")
        if st and st["next_attempt_at"] and datetime.fromisoformat(st["next_attempt_at"]) > now:
            return []
        nxt = now + timedelta(seconds=job.seconds)
        try:
            res = job.handler()
        except NotLeaderError:
            raise
        except Exception as e:
            self.store.put_job_state(job.name, "interval", "error", (st["attempts"] + 1) if st else 1, nxt, repr(e)[:300], now)
            self.store.audit(now, "job_failed", None, job=job.name, error=repr(e)[:300])
            return [(job.name, "error")]
        self.store.put_job_state(job.name, "interval", "ok", 0, nxt, str(res)[:300], now)
        return [(job.name, "ok")]

    def _run_timed(self, job: TimedJob, now: datetime) -> list:
        out = []
        for due in sorted(job.due_times):
            if due > now:
                break
            key = due.isoformat()
            st = self.store.get_job_state(job.name, key)
            if st and st["status"] in ("done", "failed"):
                continue
            if st and st["next_attempt_at"] and datetime.fromisoformat(st["next_attempt_at"]) > now:
                continue
            attempts = (st["attempts"] if st else 0) + 1
            late = now - due > LATE_AFTER
            try:
                res = job.handler(due)
            except NotLeaderError:
                raise
            except Exception as e:
                if attempts >= MAX_ATTEMPTS:
                    self.store.put_job_state(job.name, key, "failed", attempts, None, repr(e)[:300], now)
                    self.store.incident_add(now, "job_failed:%s:%s" % (job.name, key), "job_failed", None, error=repr(e)[:300])
                    out.append((job.name, "failed", late))
                else:
                    delay = min(self.backoff_base * 2 ** (attempts - 1), self.backoff_cap)
                    self.store.put_job_state(job.name, key, "retry", attempts, now + timedelta(seconds=delay),
                                             repr(e)[:300], now)
                    out.append((job.name, "retry", late))
                self.store.audit(now, "job_failed", None, job=job.name, due=key, attempts=attempts, error=repr(e)[:300])
                continue
            self.store.put_job_state(job.name, key, "done", attempts, None, str(res)[:300], now)
            out.append((job.name, "done", late))
        return out

    # ---- loop ----------------------------------------------------------------------
    def run_forever(self, stop: threading.Event, period: float = 5.0) -> None:
        try:
            while not stop.is_set():
                try:
                    self.tick()
                except Exception as e:  # never let the loop die silently
                    self.store.audit(self.clock.now(), "tick_crashed", None, error=repr(e)[:300])
                stop.wait(period)
        finally:
            self.store.release_lease(self.lease_name, self.holder, self.clock.now())


def make_cycle_handler(tm: TradeManager, exits, quotes, store: Store, clock: Clock) -> Callable[[], str]:
    """Reconcile, run exits, snapshot the account. Failures feed the circuit breaker (entries only)."""
    def handler() -> str:
        try:
            results = exits.run(quotes)
            acct, positions = tm.broker.get_account(), tm.broker.get_positions()
            store.insert_snapshot(clock.now(), acct, positions)
            tm.risk.breaker.record_success()
            return "exits=%d equity=%s" % (len(results), acct.equity)
        except NotLeaderError:
            raise
        except Exception:
            tm.risk.breaker.record_error()
            raise
    return handler


def main() -> None:  # pragma: no cover - local entrypoint
    from .config import load_settings
    from .exits import ExitManager
    from .policy import Policy
    from .risk import RiskEngine

    settings = load_settings()
    mode = os.environ.get("BROKER_MODE", "fake")
    clock = SystemClock()
    if mode == "alpaca":
        from .alpaca_paper import AlpacaPaper
        from .alpaca_data import AlpacaMarketData
        broker = AlpacaPaper(load_settings(require_keys=True), read_only=False)
        md = AlpacaMarketData(load_settings(require_keys=True))
        quotes = md.quote  # IEX-feed quotes; None => exits fall back to last price, entries wait
    else:
        from .fake_broker import FakeBroker
        broker = FakeBroker(clock=clock)
        md = None
        quotes = lambda sym: None  # noqa: E731
        print("*** BROKER_MODE=fake: in-memory pretend broker. NOT connected to Alpaca. ***")
    path = settings.database_url.replace("sqlite:///", "")
    store = Store(path)
    risk = RiskEngine(Policy(entries_enabled=settings.entries_enabled))
    tm = TradeManager(broker, store, risk, clock)
    holder = "%s-%d" % (os.uname().nodename, os.getpid())
    jobs: List[Job] = [IntervalJob("cycle", 60, make_cycle_handler(tm, ExitManager(tm), quotes, store, clock))]

    from .inbound import InboundPoller
    from .mail import FakeMailbox, ImapSmtpMailbox, RecipientPolicy, TrustConfig
    from .outbox import Outbox
    from .report_job import make_report_handler
    env = os.environ
    if env.get("MAIL_MODE", "fake") == "imap_smtp":
        mailbox = ImapSmtpMailbox(env["MAIL_SMTP_HOST"], int(env.get("MAIL_SMTP_PORT", "465")), env["MAIL_IMAP_HOST"],
                                  int(env.get("MAIL_IMAP_PORT", "993")), env["MAIL_USER"], env["MAIL_PASSWORD"],
                                  env["MAIL_FROM"])
    else:
        mailbox = FakeMailbox()
        print("*** MAIL_MODE=fake: nothing is actually sent or received. ***")
    recipients = RecipientPolicy(test_recipient=env.get("MAIL_TEST_RECIPIENT") or None,
                                 allow_faculty=env.get("MAIL_ALLOW_FACULTY", "false").lower() == "true")
    trust = TrustConfig(trusted_authserv_id=env.get("MAIL_TRUSTED_AUTHSERV_ID") or None)
    outbox = Outbox(store, clock, mailbox)
    from .learning import LearningUpdater
    from .policy_mail import PolicyManager, PolicyProcessor
    mgr = PolicyManager(store, clock, settings.entries_enabled)
    mgr.ensure_initial()
    mgr.sync(risk)  # restart: reinstall the last persisted valid policy before anything runs
    processor = PolicyProcessor(store, clock, mgr, risk, outbox, recipients, tm)
    jobs.append(IntervalJob("policy", 30, processor.process_pending))
    jobs.append(IntervalJob("learning", 120, LearningUpdater(store, clock).update_closed))
    jobs.append(IntervalJob("email_poll", 60, lambda: InboundPoller(store, clock, mailbox, trust).poll()))
    jobs.append(IntervalJob("outbox", 60, outbox.deliver_pending))
    jobs.append(TimedJob("daily_report", report_due_times(), make_report_handler(
        store, clock, outbox, recipients,
        lambda: {"entries_enabled": risk.policy.entries_enabled, "paused": risk.policy.paused,
                 "version": risk.policy.version})))
    from .finalize import final_due_time, make_final_handler
    jobs.append(TimedJob("final_report", [final_due_time()], make_final_handler(
        tm, store, clock, outbox, recipients,
        lambda: {"entries_enabled": risk.policy.entries_enabled, "paused": risk.policy.paused, "version": risk.policy.version})))
    if env.get("NEWS_ENABLED", "false").lower() == "true":
        from .costs import CostLedger, PriceTable
        from .edgar import DEFAULT_WATCHLIST, EdgarSource, load_watchlist
        from .extract import ExtractorError
        from .llm_extractor import AnthropicExtractor
        from .gemini_extractor import GeminiExtractor
        from .news_jobs import make_news_poll, make_signal_job
        from .pipeline import SignalEngine
        from .ssrf import SafeFetcher, make_urllib_transport
        ua = env.get("SEC_USER_AGENT", "")
        if "@" not in ua:
            raise SystemExit("NEWS_ENABLED needs SEC_USER_AGENT = 'Name contact@email' (SEC fair-access rule). Not started.")
        provider = env.get("LLM_PROVIDER", "gemini").lower()
        if provider not in ("gemini", "anthropic"):
            raise SystemExit("LLM_PROVIDER must be gemini or anthropic. Not started.")
        if not env.get("GEMINI_API_KEY" if provider == "gemini" else "ANTHROPIC_API_KEY"):
            raise SystemExit("NEWS_ENABLED with LLM_PROVIDER=%s needs its API key in the host environment. Not started." % provider)
        fetcher = SafeFetcher(make_urllib_transport(ua), allowed_domains=("sec.gov",))
        watch = load_watchlist(fetcher, (env.get("EDGAR_WATCHLIST") or ",".join(DEFAULT_WATCHLIST)).split(","))
        if md is not None:  # only tradable, active US equities stay on the watchlist
            watch = {k: v for k, v in watch.items() if md.asset_tradable(k)}
        source = EdgarSource(fetcher, clock, watch)
        news_sources = [source]
        if env.get("RSS_ENABLED", "true").lower() == "true" and md is not None:
            from .alpaca_data import tradable_universe
            from .rss_source import RssSource
            universe = tradable_universe(md)
            rss_fetcher = SafeFetcher(make_urllib_transport(env.get("RSS_USER_AGENT", "Mozilla/5.0 (compatible; AnchorlinePilot research)")),
                                      allowed_domains=("prnewswire.com",), max_bytes=3_000_000)
            news_sources.append(RssSource(rss_fetcher, clock, universe))
            print("RSS: PR Newswire issuer releases ON; universe=%d tradable NASDAQ/NYSE names" % len(universe))
        from .news_providers import build_providers
        provs = build_providers(env, clock, sorted(watch))  # all OFF unless NEWS_<PROVIDER>_ENABLED=true AND the key is in the host environment
        news_sources.extend(provs)
        print("news providers: " + ", ".join("%s=%s" % (p.source_id, p.state()) for p in provs))
        engine = SignalEngine(store, clock, (GeminiExtractor() if provider == "gemini" else AnthropicExtractor()), md.context if md else (lambda sym: None),
                              ledger=CostLedger(store, clock), prices=PriceTable.from_env(dict(env)))
        if md is not None:
            from .alpaca_data import day_start_equity
            from .pipeline import EntryEngine
            entry = EntryEngine(store, clock, tm, risk, quotes, fetcher, day_start_equity(store, clock))
            jobs.append(IntervalJob("entries", 60, lambda: "entries=%d" % len(entry.enter_best())))
        jobs.append(IntervalJob("news_poll", 300, make_news_poll(store, clock, news_sources)))
        if md is not None and env.get("NEWS_REACTIONS_ENABLED", "true").lower() == "true":
            from .price_reaction import AlpacaBars, make_reaction_job
            jobs.append(IntervalJob("news_reaction", 300, make_reaction_job(store, clock, AlpacaBars(settings))))
        jobs.append(IntervalJob("signals", 120, make_signal_job(engine)))
        print("news path ON: EDGAR 8-K for %s; entries job %s (and only if entries_enabled=true)" % (",".join(sorted(watch)), "ON" if md else "OFF (fake broker)"))
    stop = threading.Event()
    print("worker %s started; db=%s entries_enabled=%s" % (holder, path, settings.entries_enabled))
    try:
        Worker(store, clock, jobs, holder, tm).run_forever(stop)
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":  # pragma: no cover
    main()
