"""Transparent, deterministic scoring. Weights are hypotheses, not calibrated probabilities.

score = (0.25 evidence + 0.25 materiality + 0.20 surprise + 0.15 price/volume confirmation + 0.15 liquidity)
        x source reliability (0.7-1.2) x freshness.  Default threshold 0.70. Never lowered to reach a trade count.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Dict, Optional

from .extract import Extraction

D = Decimal
SCORING_VERSION = "score-v1"
SOURCE_QUALITY = {"sec_filing": 1.0, "issuer_ir": 0.9, "official_macro": 0.9, "licensed_news": 0.7, "other": 0.5}


@dataclass(frozen=True)
class ScoringConfig:
    version: str = SCORING_VERSION
    threshold: float = 0.70
    w_evidence: float = 0.25
    w_materiality: float = 0.25
    w_surprise: float = 0.20
    w_confirmation: float = 0.15
    w_liquidity: float = 0.15
    max_age_hours: float = 24.0
    max_move_pct: float = 6.0  # beyond this the move is treated as already priced in / gap-chasing
    min_dollar_volume: float = 20_000_000.0
    max_spread_pct: float = 0.5
    missing_surprise_default: float = 0.3


@dataclass(frozen=True)
class MarketContext:
    price: float
    prev_close: float
    volume_ratio: Optional[float] = None  # today's volume vs normal for this time
    dollar_volume: float = 0.0  # average daily dollar volume
    spread_pct: float = 0.0
    sector_move_pct: Optional[float] = None
    market_move_pct: Optional[float] = None


@dataclass(frozen=True)
class ScoreResult:
    components: Dict[str, float]
    weighted: float
    multiplier: float
    freshness: float
    score: float
    threshold: float
    passed: bool
    reject_reason: Optional[str] = None


def _clip(x: float) -> float:
    return max(0.0, min(1.0, x))


def freshness(age: timedelta, cfg: ScoringConfig) -> float:
    h = max(0.0, age.total_seconds() / 3600)
    if h <= 1:
        return 1.0
    return max(0.6, 1.0 - 0.4 * (h - 1) / max(1.0, cfg.max_age_hours - 1))


def score_signal(ex: Extraction, source_kind: str, n_independent: int, mkt: Optional[MarketContext], age: timedelta,
                 cfg: ScoringConfig, reliability: float = 1.0) -> ScoreResult:
    zero = {"evidence": 0.0, "materiality": 0.0, "surprise": 0.0, "confirmation": 0.0, "liquidity": 0.0}
    mult = max(0.7, min(1.2, reliability))
    fresh = freshness(age, cfg)

    def rej(reason: str, comps: Optional[Dict[str, float]] = None) -> ScoreResult:
        return ScoreResult(comps or zero, 0.0, mult, fresh, 0.0, cfg.threshold, False, reason)

    if age > timedelta(hours=cfg.max_age_hours):
        return rej("stale")
    if mkt is None or mkt.prev_close <= 0 or mkt.price <= 0:
        return rej("no_market_data")  # critical input missing
    if mkt.spread_pct > cfg.max_spread_pct:
        return rej("spread_too_wide")
    if mkt.dollar_volume < cfg.min_dollar_volume:
        return rej("illiquid")
    move = (mkt.price / mkt.prev_close - 1) * 100
    if abs(move) > cfg.max_move_pct:
        return rej("priced_in_move")  # do not chase gaps
    bench = mkt.sector_move_pct if mkt.sector_move_pct is not None else (mkt.market_move_pct or 0.0)
    rel = move - bench  # company-specific part of the move

    evidence = SOURCE_QUALITY.get(source_kind, 0.5) * (1 - 0.3 * ex.uncertainty)
    if n_independent >= 2:
        evidence += 0.1
    surprise = ex.surprise if ex.surprise is not None else cfg.missing_surprise_default
    surprise *= (1 - 0.5 * ex.priced_in_risk)
    conf = _clip(rel / 3.0) if rel > 0 else 0.0
    if mkt.volume_ratio is not None and mkt.volume_ratio >= 1.5:
        conf = _clip(conf + 0.2)
    liquidity = 0.5 * _clip(mkt.dollar_volume / 50_000_000) + 0.5 * _clip(1 - mkt.spread_pct / cfg.max_spread_pct)
    comps = {"evidence": _clip(evidence), "materiality": _clip(ex.materiality), "surprise": _clip(surprise),
             "confirmation": conf, "liquidity": liquidity}
    weighted = (cfg.w_evidence * comps["evidence"] + cfg.w_materiality * comps["materiality"] +
                cfg.w_surprise * comps["surprise"] + cfg.w_confirmation * comps["confirmation"] +
                cfg.w_liquidity * comps["liquidity"])
    score = weighted * mult * fresh
    passed = score >= cfg.threshold
    return ScoreResult(comps, weighted, mult, fresh, score, cfg.threshold, passed, None if passed else "below_threshold")
