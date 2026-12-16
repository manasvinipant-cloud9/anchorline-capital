"""Deterministic event classification for news items. No model, no network: the same text always gives the same label, and
every label records the phrases that triggered it. A category is a description of what the text says happened, NOT a
prediction. A positive-sounding category never means the stock will rise.

Importance is about how much the event type usually matters to a company's value, from the wording only (high / medium / low).
Whether an event is confirmed is judged from the source kind: primary filings and issuer releases are 'confirmed' as
statements by the issuer; aggregator items and anything with hedging words are 'unverified'.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple

CLASS_VERSION = "classify-v1"

CATEGORIES: Dict[str, str] = {
    "earnings": "Earnings results",
    "guidance": "Revenue and profit guidance",
    "analyst": "Analyst upgrades and downgrades",
    "m_and_a": "Mergers and acquisitions",
    "fda": "FDA approvals and rejections",
    "regulatory": "Regulatory investigations",
    "sec_filing": "SEC filings and material disclosures",
    "management": "Executive appointments and departures",
    "product": "Product launches",
    "legal": "Litigation and legal developments",
    "capital_return": "Buybacks and dividends",
    "financing": "Debt and financing events",
    "macro": "Macroeconomic events",
    "geopolitical": "Geopolitical events",
    "industry": "Major industry developments",
    "other": "Other / unclassified",
}

# (category, importance, patterns). First match in this order wins; each pattern is matched case-insensitively on word boundaries.
RULES: Sequence[Tuple[str, str, Sequence[str]]] = (
    ("fda", "high", (r"\bfda\b", r"food and drug administration", r"\bcomplete response letter\b", r"\bpdufa\b", r"\bphase [123i]+\b.*\b(results|trial|data)\b", r"\bclinical hold\b")),
    ("m_and_a", "high", (r"\bmerger\b", r"\bacquir(e|es|ed|ing|ition)\b", r"\btakeover\b", r"\btender offer\b", r"\bto be acquired\b", r"\bdefinitive agreement\b", r"\bbuyout\b", r"\bdivestiture\b", r"\bspin[- ]?off\b")),
    ("regulatory", "high", (r"\binvestigation\b", r"\bsubpoena\b", r"\bantitrust\b", r"\bsettlement with the (sec|doj|ftc)\b", r"\bdepartment of justice\b", r"\bfine[sd]?\b.*\bregulator", r"\bconsent order\b", r"\bwells notice\b")),
    ("legal", "medium", (r"\blawsuit\b", r"\bclass action\b", r"\bsued\b", r"\bpatent (infringement|ruling)\b", r"\bcourt (rules|ruled|ruling)\b", r"\blitigation\b", r"\bverdict\b")),
    ("guidance", "high", (r"\bguidance\b", r"\boutlook\b", r"\braises? (its )?(full[- ]year|fiscal|annual|forecast)\b", r"\blowers? (its )?(full[- ]year|fiscal|annual|forecast)\b", r"\bforecast\b", r"\bexpects? (revenue|earnings|eps)\b")),
    ("earnings", "high", (r"\bearnings\b", r"\bquarterly results\b", r"\b(first|second|third|fourth)[- ]quarter\b", r"\bq[1-4]\b.*\b(results|revenue|eps)\b", r"\bbeats? (estimates|expectations)\b", r"\bmisses? (estimates|expectations)\b", r"\bitem 2\.02\b", r"\bresults of operations\b", r"\beps\b")),
    ("analyst", "medium", (r"\bupgrade[sd]?\b", r"\bdowngrade[sd]?\b", r"\bprice target\b", r"\binitiates? coverage\b", r"\breiterates? (buy|sell|hold|outperform|overweight)\b", r"\bouperform\b", r"\boverweight\b", r"\bunderweight\b")),
    ("capital_return", "medium", (r"\bbuyback\b", r"\brepurchase (program|plan|authorization)\b", r"\bshare repurchase\b", r"\bdividend\b", r"\bspecial distribution\b")),
    ("financing", "medium", (r"\bnotes offering\b", r"\bsenior notes\b", r"\bconvertible\b", r"\bcredit facility\b", r"\bpublic offering\b", r"\bprivate placement\b", r"\bdebt (offering|financing)\b", r"\brefinanc", r"\bitem 2\.03\b", r"\bitem 3\.02\b", r"\bbankruptcy\b", r"\bchapter 11\b")),
    ("management", "medium", (r"\bappoints?\b", r"\bnames? (a )?(new )?(ceo|cfo|president|chair)\b", r"\bresigns?\b", r"\bsteps? down\b", r"\bretire[sd]?\b", r"\bchief (executive|financial|operating) officer\b.*\b(appoint|depart|resign|named)\b", r"\bitem 5\.02\b")),
    ("product", "low", (r"\blaunch(es|ed)?\b", r"\bunveils?\b", r"\bintroduces?\b", r"\bannounces? (a )?new (product|service|platform)\b", r"\brollout\b", r"\bnow available\b")),
    ("sec_filing", "medium", (r"\bform 8-k\b", r"\bform 10-[kq]\b", r"\bform (s-1|s-3|424b)\b", r"\bsc 13[dg]\b", r"\bform 4\b", r"\bitem [1-9]\.[0-9]{2}\b")),
    ("geopolitical", "medium", (r"\bsanctions?\b", r"\btariffs?\b", r"\btrade war\b", r"\bwar\b", r"\bmilitary\b", r"\bgeopolitic", r"\bembargo\b", r"\bexport controls?\b")),
    ("macro", "medium", (r"\bfederal reserve\b", r"\bthe fed\b", r"\binterest rates?\b", r"\binflation\b", r"\bcpi\b", r"\bjobs report\b", r"\bunemployment\b", r"\bgdp\b", r"\brecession\b", r"\btreasury yields?\b", r"\bfomc\b")),
    ("industry", "low", (r"\bindustry\b", r"\bsector\b", r"\bsupply chain\b", r"\bdemand for\b", r"\bmarket share\b", r"\bregulation of\b")),
)
_COMPILED = [(cat, imp, [re.compile(p, re.I) for p in pats]) for cat, imp, pats in RULES]
_MARKET_WIDE = {"macro", "geopolitical"}
_HEDGE = re.compile(r"\b(reportedly|rumou?r(s|ed)?|according to (people|sources)|sources say|may be considering|is said to|unconfirmed|speculat)\b", re.I)
_PRIMARY_KINDS = {"sec_filing", "issuer_ir"}


def classify(title: str, text: str = "", source_kind: str = "other", has_symbol: bool = True) -> Dict[str, object]:
    """Returns category, importance, scope, matched phrases and a confirmed/unverified status. Title matches are preferred."""
    t, body = title or "", (text or "")[:800]
    best: Optional[Tuple[str, str, List[str], int]] = None
    for cat, imp, pats in _COMPILED:
        in_title = [m.group(0) for p in pats for m in [p.search(t)] if m]
        in_body = [m.group(0) for p in pats for m in [p.search(body)] if m and not p.search(t)]
        if in_title or in_body:
            rank = 2 if in_title else 1
            if best is None or rank > best[3]:
                best = (cat, imp, (in_title + in_body)[:4], rank)
            if rank == 2:
                break
    cat, imp, matched = (best[0], best[1], best[2]) if best else ("other", "low", [])
    scope = "market_wide" if cat in _MARKET_WIDE or not has_symbol else "company_specific"
    hedged = bool(_HEDGE.search(t + " " + body))
    status = "unverified" if hedged or source_kind not in _PRIMARY_KINDS else "confirmed_by_issuer"
    return {"category": cat, "label": CATEGORIES[cat], "importance": imp, "scope": scope, "matched": matched,
            "status": status, "hedged": hedged}
