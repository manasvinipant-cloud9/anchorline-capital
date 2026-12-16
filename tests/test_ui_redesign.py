"""Tests for the redesigned six-section dashboard (new routes, role isolation, honest states, view-model maths).

These are additive: tests/test_dashboard.py is unchanged and still covers the three role homes.
"""
from decimal import Decimal as D

import pytest

from anchorline import dashboard, ui_data
from helpers import Rig, et
from test_dashboard import TA, TF1, TK, build, hdr

SHARED = ["/portfolio", "/risk", "/system"]                                   # Karthik + Anand
KARTHIK_ONLY = ["/market", "/decisions", "/portfolio/position/1", "/market/news/1", "/decisions/1"]
HOMES = ["/karthik", "/anand", "/family/f01"]


def traded():
    r, c = build()
    r.enter("AAPL", "e1", "100")
    r.broker.set_price("AAPL", "110")
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), r.broker.get_positions())
    return r, c


def test_karthik_can_open_every_page_and_none_has_a_script_tag():
    r, c = traded()
    for path in HOMES + SHARED + ["/market", "/decisions"]:
        res = c.get(path, headers=hdr(TK))
        assert res.status_code == 200, path
        assert "<script" not in res.text.lower(), path
        assert "default-src 'none'" in res.headers["content-security-policy"]


def test_anand_gets_summary_pages_but_not_audit_pages():
    r, c = traded()
    for path in SHARED + ["/anand"]:
        assert c.get(path, headers=hdr(TA)).status_code == 200, path
    for path in KARTHIK_ONLY + ["/karthik", "/family/f01"]:
        assert c.get(path, headers=hdr(TA)).status_code == 403, path


def test_family_is_confined_to_its_own_view():
    r, c = traded()
    for path in SHARED + KARTHIK_ONLY + ["/karthik", "/anand", "/family/f02"]:
        assert c.get(path, headers=hdr(TF1)).status_code == 403, path
    assert c.get("/family/f01", headers=hdr(TF1)).status_code == 200


def test_family_page_has_no_navigation_into_other_roles_pages():
    r, c = traded()
    html = c.get("/family/f01", headers=hdr(TF1)).text
    for href in ("/portfolio", "/market", "/decisions", "/risk", "/system", "/karthik", "/anand"):
        assert 'href="%s' % href not in html, href


def test_anand_navigation_hides_audit_sections():
    r, c = traded()
    html = c.get("/anand", headers=hdr(TA)).text
    assert 'href="/market' not in html and 'href="/decisions' not in html and 'href="/karthik' not in html


def test_new_pages_redirect_to_login_when_unauthenticated():
    r, c = build()
    for path in SHARED + KARTHIK_ONLY:
        res = c.get(path)
        assert res.status_code == 303 and res.headers["location"] == "/login", path
        assert "100,000" not in res.text


def test_bad_ids_are_404_not_500():
    r, c = build()
    for path in ("/portfolio/position/abc", "/portfolio/position/99999", "/market/news/abc", "/market/news/99999",
                 "/decisions/abc", "/decisions/99999", "/portfolio/position/-1"):
        assert c.get(path, headers=hdr(TK)).status_code == 404, path


def test_sort_and_filter_parameters_are_whitelisted_and_escaped():
    r, c = traded()
    for url in ("/portfolio?sort=__import__&desc=1", "/portfolio?sort=symbol&desc=1", "/portfolio?status=bogus&pnl=nope",
                "/decisions?sort=;drop&status=bogus", "/market?source=%00&from=not-a-date&to=9999-99-99"):
        assert c.get(url, headers=hdr(TK)).status_code == 200, url
    res = c.get("/portfolio?ticker=%3Cscript%3Ealert(1)%3C/script%3E", headers=hdr(TK))
    assert res.status_code == 200 and "<script" not in res.text.lower()
    many = "&".join("k%d=v" % i for i in range(60))
    assert c.get("/portfolio?" + many, headers=hdr(TK)).status_code == 200
    assert c.get("/portfolio?ticker=" + "A" * 5000, headers=hdr(TK)).status_code == 200


def test_pages_are_read_only_no_post_forms_other_than_login_and_logout():
    r, c = traded()
    for path in HOMES + SHARED + ["/market", "/decisions"]:
        html = c.get(path, headers=hdr(TK)).text.lower()
        assert html.count('method="post"') == html.count('method="post" action="/logout"'), path   # sign-out is the only POST
        for word in ("place order", "buy now", "sell now", "enable entries", "disable entries"):
            assert word not in html, (path, word)


def test_empty_database_renders_every_page_honestly():
    r, c = build(snap=False, hb=False)
    for path in HOMES + SHARED + ["/market", "/decisions"]:
        res = c.get(path, headers=hdr(TK))
        assert res.status_code == 200, path
        assert "Traceback" not in res.text
    html = c.get("/karthik", headers=hdr(TK)).text
    assert "$100,000.00" not in html or "no snapshot" in html.lower() or "not yet" in html.lower()


def test_internal_failure_becomes_calm_503_without_leaking_internals(monkeypatch):
    r, c = build()
    monkeypatch.setattr(dashboard, "collect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("SECRET-DB-PATH /var/db")))
    for path in HOMES + SHARED + ["/market", "/decisions"]:
        res = c.get(path, headers=hdr(TK))
        assert res.status_code == 503, path
        assert "SECRET-DB-PATH" not in res.text and "RuntimeError" not in res.text
        assert "could not be built" in res.text


def test_portfolio_maths_cash_plus_invested_equals_equity_and_unrealised_is_exact():
    r, c = traded()
    now = r.clock.now()
    col = dashboard.collect(r.store, now)
    p = ui_data.portfolio(r.store, col, now)
    assert p["equity"] == col["equity"]
    assert p["cash"] + p["invested"] == p["equity"]
    row = p["positions"][0]
    assert row["symbol"] == "AAPL"
    assert row["price"] == D("110")
    assert row["upnl"] == (row["price"] - row["avg"]) * row["held"]
    assert row["mv"] == row["price"] * row["held"]
    assert p["unrealised"] == row["upnl"]


def test_unknown_cost_stays_unknown_not_zero():
    r, c = traded()
    res = c.get("/karthik", headers=hdr(TK))
    assert "UNKNOWN (no cost events recorded" in res.text


def test_four_health_notions_are_separate_on_the_system_page():
    r, c = build()
    html = c.get("/system", headers=hdr(TK)).text
    for label in ("Dashboard availability", "Snapshot freshness", "Worker health", "Broker connectivity"):
        assert label.lower() in html.lower(), label


def test_stale_snapshot_is_flagged_on_every_new_page():
    r, c = build()
    r.at(et(12, 15, 10, 0).replace(hour=15))   # five hours later, no new snapshot or heartbeat
    for path in SHARED + ["/market", "/decisions"]:
        html = c.get(path, headers=hdr(TK)).text
        assert "stale" in html.lower() or "no recent" in html.lower() or "hours ago" in html.lower(), path


def test_market_page_does_not_invent_index_or_sector_data():
    r, c = traded()
    html = c.get("/market", headers=hdr(TK)).text
    assert "Index data is unavailable" in html
    for fake in ("S&amp;P 500", "Nasdaq", "Dow Jones", "Sector"):
        assert fake not in html, fake


def test_charts_are_accessible_with_table_fallbacks():
    r, c = traded()
    html = c.get("/karthik", headers=hdr(TK)).text
    assert html.count('role="img"') >= 3 and html.count("<desc") >= 3
    assert "Show the chart as a table" in html and "<caption" in html


def test_skip_link_main_landmark_and_lang_present():
    r, c = traded()
    html = c.get("/portfolio", headers=hdr(TK)).text
    assert '<html lang="en"' in html and 'href="#main"' in html and 'id="main"' in html



def history_rig():
    """A rig with a held position and several snapshots at different prices, so history charts have real points."""
    from datetime import timedelta
    r, c = build()
    r.enter("AAPL", "e1", "100")
    for px in ("101", "103", "102", "105", "104"):
        r.clock.advance(timedelta(minutes=1)) if hasattr(r.clock, "advance") else None
        r.broker.set_price("AAPL", px)
        r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), r.broker.get_positions())
    return r, c


def test_risk_page_with_history_and_gauges_renders():
    """Regression: the risk page once failed with a format-string error only when snapshot history existed."""
    r, c = history_rig()
    res = c.get("/risk", headers=hdr(TK))
    assert res.status_code == 200
    assert 'role="meter"' in res.text and "Minimum cash reserve" in res.text and "Maximum single stock" in res.text
    assert "Risk history" in res.text


def test_gauge_directions_are_correct():
    from anchorline.ui_kit import gauge
    low_cash = gauge("Minimum cash reserve", D("3"), D("5"), "min")
    assert "Breached" in low_cash and "Short of the minimum" in low_cash          # insufficient reserve never looks healthy
    ok_cash = gauge("Minimum cash reserve", D("40"), D("5"), "min")
    assert "Within limit" in ok_cash and "Buffer above minimum" in ok_cash
    over = gauge("Maximum single stock", D("12"), D("10"), "max")
    assert "Breached" in over and "Over the limit" in over
    assert "Unknown" in gauge("x", None, D("10"), "max")                           # unknown is never drawn as zero


def test_equity_chart_has_axes_tooltips_and_a_table_alternative():
    r, c = history_rig()
    html = c.get("/karthik", headers=hdr(TK)).text
    assert 'class="pt"' in html and 'class="tip"' in html and "Show the chart as a table" in html
    assert "start $100,000.00" in html


def test_position_page_draws_price_history_with_entry_reference():
    r, c = history_rig()
    html = c.get("/portfolio/position/1", headers=hdr(TK)).text
    assert "Price since entry" in html and "entry price" in html


def test_status_strip_shows_entries_state_and_pipeline_uses_required_stage_names():
    r, c = build()
    html = c.get("/decisions", headers=hdr(TK)).text
    assert "Entries enabled" in html
    for name in ("News ingested", "Accepted", "Extracted", "Evidence verified", "Scored", "Threshold passed", "Risk approved", "Order intent", "Submitted", "Filled / rejected"):
        assert name in html, name


def test_email_addresses_are_never_rendered_on_any_page():
    from anchorline.ui_kit import esc
    assert "@" not in esc("report:2026-12-15:someone@example.org:accepted")
    assert "[email hidden]" in esc("a.b+c@sub.example.co")
    r, c = build()
    r.store.put_job_state("outbox", "report:2026-12-15:someone@example.org", "ok", 1, None, "report:2026-12-15:someone@example.org:accepted", r.clock.now())
    for path in HOMES + SHARED + ["/market", "/decisions"]:
        assert "someone@example.org" not in c.get(path, headers=hdr(TK)).text, path
