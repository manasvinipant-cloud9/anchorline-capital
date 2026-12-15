from datetime import datetime, timedelta
from decimal import Decimal as D

from anchorline.calendar_xnys import NY
from anchorline.clock import FixedClock
from anchorline.exits import ExitManager
from anchorline.fake_broker import FakeBroker
from anchorline.lifecycle import TradeManager
from anchorline.policy import Policy
from anchorline.risk import Quote, RiskEngine
from anchorline.store import Store


def et(m, d, h, mi=0, s=0):
    return datetime(2026, m, d, h, mi, s, tzinfo=NY)


class Rig:
    def __init__(self, when=None, policy=None, store=None, cash="100000"):
        self.clock = FixedClock(when or et(12, 15, 10, 0))
        self.broker = FakeBroker(cash=D(cash), clock=self.clock)
        for s in ("AAPL", "MSFT", "NVDA"):
            self.broker.set_price(s, "100")
        self.store = store or Store()
        self.policy = policy or Policy(entries_enabled=True)
        self.risk = RiskEngine(self.policy)
        self.tm = TradeManager(self.broker, self.store, self.risk, self.clock)
        self.exits = ExitManager(self.tm)

    def quote(self, px="100"):
        px = D(px)
        return Quote(px - D("0.05"), px + D("0.05"), self.clock.now())

    def decide(self, sym="AAPL", cid="e1", px="100"):
        return self.risk.evaluate_buy(sym, D(px), self.quote(px), self.broker.get_account(),
                                      self.broker.get_positions(), self.broker.list_open_orders(),
                                      self.clock.now(), cid)

    def enter(self, sym="AAPL", cid="e1", px="100", fill=True):
        d = self.decide(sym, cid, px)
        assert d.approved, d.reason
        tid = self.tm.open_trade(d, event_ref="https://example.com/news/" + cid)
        if fill:
            self.broker.fill_order(cid)
            self.tm.reconcile()
        return tid

    def quotes(self, px="100"):
        return lambda sym: self.quote(px)

    def at(self, when):
        self.clock.set(when)
