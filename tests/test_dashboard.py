import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from anchorline.dashboard import AuthConfig, Principal
from anchorline.news_store import NewsRepo
from anchorline.web import create_app
from anchorline.worker import IntervalJob, Worker
from helpers import Rig, et

TK, TA, TF1, TF2 = ("k" * 30, "a" * 30, "f1" * 15, "f2" * 15)
SECRET = "s" * 40


def auth():
    return AuthConfig({TK: Principal("karthik"), TA: Principal("anand"), TF1: Principal("family", "f01"),
                       TF2: Principal("family", "f02")}, SECRET)


def build(rig=None, entries=True, snap=True, hb=True):
    r = rig or Rig()
    if hb:
        Worker(r.store, r.clock, [IntervalJob("cycle", 60, lambda: "ok")], "A", r.tm).tick()
    if snap:
        r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), r.broker.get_positions())
    return r, TestClient(create_app(r.store, r.clock, entries_enabled=entries, auth=auth()), follow_redirects=False)


def login(c, token):
    res = c.post("/login", content="token=" + token, headers={"content-type": "application/x-www-form-urlencoded"})
    return res


def hdr(t):
    return {"Authorization": "Bearer " + t}


def test_nothing_is_served_without_credentials_and_pages_redirect_to_login():
    r, c = build()
    for path in ("/karthik", "/anand", "/family/f01"):
        res = c.get(path)
        assert res.status_code == 303 and res.headers["location"] == "/login"
    assert "100,000" not in c.get("/").text and "Access code" in c.get("/").text


def test_with_no_tokens_configured_every_dashboard_is_closed():
    r = Rig()
    c = TestClient(create_app(r.store, r.clock), follow_redirects=False)
    assert c.get("/karthik", headers=hdr("x" * 40)).status_code == 303
    assert login(c, "anything-at-all-anything-at-all").status_code == 401


def test_short_tokens_are_ignored_fail_closed():
    a = AuthConfig({"short": Principal("karthik")})
    assert a.match("short") is None


def test_role_matrix_enforced_server_side():
    r, c = build()
    ok, no = 200, 403
    cases = [(TK, "/karthik", ok), (TK, "/anand", ok), (TK, "/family/f01", ok), (TK, "/family/f02", ok),
             (TA, "/anand", ok), (TA, "/karthik", no), (TA, "/family/f01", no),
             (TF1, "/family/f01", ok), (TF1, "/family/f02", no), (TF1, "/karthik", no), (TF1, "/anand", no),
             (TF2, "/family/f01", no)]
    for tok, path, want in cases:
        assert c.get(path, headers=hdr(tok)).status_code == want, (tok[:2], path)


def test_family_a_cannot_learn_whether_family_b_or_a_bogus_family_exists():
    r, c = build()
    a, b = c.get("/family/f02", headers=hdr(TF1)), c.get("/family/f99", headers=hdr(TF1))
    assert a.status_code == b.status_code == 403 and a.text == b.text
    assert c.get("/family/f99", headers=hdr(TK)).status_code == 404
    assert c.get("/family/..%2Fkarthik", headers=hdr(TF1)).status_code in (403, 404)


def test_forbidden_page_leaks_no_other_role_data():
    r, c = build()
    t = c.get("/karthik", headers=hdr(TA)).text
    assert "Portfolio value" not in t and "$100,000" not in t


def test_cookie_login_flow_logout_and_wrong_token():
    r, c = build()
    bad = login(c, "wrong" * 8)
    assert bad.status_code == 401 and COOKIE_NAME not in bad.headers.get("set-cookie", "")
    good = login(c, TA)
    assert good.status_code == 303 and good.headers["location"] == "/anand"
    sc = good.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc
    assert c.get("/anand").status_code == 200
    assert c.get("/karthik").status_code == 403
    c.post("/logout")
    assert c.get("/anand").status_code == 303


COOKIE_NAME = "anchorline_session"


def test_forged_tampered_expired_and_revoked_cookies_rejected():
    r, c = build()
    a = auth()
    now = r.clock.now().timestamp()
    good = a.sign(Principal("karthik"), now)
    assert a.verify(good, now) is not None
    assert a.verify(good[:-1] + ("0" if good[-1] != "0" else "1"), now) is None        # tampered signature
    forged = AuthConfig({TK: Principal("karthik")}, "other-secret-other-secret-other-1").sign(Principal("karthik"), now)
    assert a.verify(forged, now) is None                                              # wrong secret
    assert a.verify(good, now + 9 * 3600) is None                                     # expired
    removed = AuthConfig({TA: Principal("anand")}, SECRET)
    assert removed.verify(good, now) is None                                          # token revoked => session dead
    c.cookies.set(COOKIE_NAME, forged)
    assert c.get("/karthik").status_code == 303


def test_login_is_rate_limited():
    r, c = build()
    codes = [login(c, "nope" * 8).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]
    assert login(c, TK).status_code == 429  # even the right code waits out the window
    r.clock.advance(timedelta(minutes=6))
    assert login(c, TK).status_code == 303


def test_security_headers_and_no_scripts():
    r, c = build()
    res = c.get("/anand", headers=hdr(TA))
    assert res.headers["cache-control"] == "no-store" and "default-src 'none'" in res.headers["content-security-policy"]
    assert res.headers["x-frame-options"] == "DENY" and "<script" not in res.text.lower()


def test_anand_summary_shows_headline_numbers_and_missed_session():
    r, c = build()
    t = c.get("/anand", headers=hdr(TA)).text
    assert "$100,000.00" in t and "Completed trades (target 20)" in t and "missed session" not in t
    assert "system not yet deployed" in t and "Paper-trading pilot" in t


def test_karthik_sees_every_trade_with_reason_link_and_unknown_cost():
    r = Rig()
    r.enter()
    NewsRepo(r.store)._ins("signal", cluster_id=1, event_id=1, symbol="AAPL", claim="Apple approved a buyback", evidence_excerpt="board approved a buyback",
                           url="https://example.com/news/e1", thesis="supports price", counter_thesis="priced in", score="0.8100",
                           threshold="0.70", decision="entered", trade_id=1, created_at=r.clock.now())
    r, c = build(r)
    t = c.get("/karthik", headers=hdr(TK)).text
    assert "AAPL" in t and "Apple approved a buyback" in t and "priced in" in t
    assert 'href="https://example.com/news/e1"' in t and "UNKNOWN (no cost events recorded" in t and "never shown as zero" in t
    assert "Sell by close of 2026-12-17" in t


def test_stale_data_and_dead_worker_are_warned_on_every_view():
    r, c = build()
    r.clock.advance(timedelta(minutes=40))
    for path, tok in (("/karthik", TK), ("/anand", TA), ("/family/f01", TF1)):
        t = c.get(path, headers=hdr(tok)).text
        assert "Portfolio data is stale" in t and "no recent heartbeat" in t and 'role="alert"' in t


def test_no_snapshot_yet_is_honest_not_zero():
    r, c = build(snap=False)
    t = c.get("/anand", headers=hdr(TA)).text
    assert "No portfolio snapshot has been recorded yet" in t and "n/a" in t


def test_entries_off_banner():
    r, c = build(entries=False)
    assert "New entries are switched off" not in c.get("/anand", headers=hdr(TA)).text and "Entries off" in c.get("/anand", headers=hdr(TA)).text


def test_family_view_is_labelled_illustrative_and_is_one_fourteenth():
    r = Rig(cash="140000")
    r, c = build(r)
    t = c.get("/family/f01", headers=hdr(TF1)).text
    assert "Illustrative split" in t and "not</em> this family" in t.replace("&#x27;", "'")
    assert "$10,000.00" in t  # 140,000 / 14
    assert "Reason" not in t and "News link" not in t  # internal reasoning is Karthik-only


def test_chart_is_accessible_and_has_table_fallback():
    r = Rig()
    r, c = build(r)
    for i in range(3):
        r.clock.advance(timedelta(minutes=5))
        r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), [])
    t = c.get("/anand", headers=hdr(TA)).text
    assert 'role="img"' in t and "<desc" in t and "Show the chart as a table" in t and "<caption" in t
    assert 'name="viewport"' in t and 'lang="en"' in t


def test_all_untrusted_text_is_escaped():
    r = Rig()
    r.enter()
    NewsRepo(r.store)._ins("signal", cluster_id=1, event_id=1, symbol="AAPL", claim="<img src=x onerror=alert(1)>", evidence_excerpt="<b>x</b>",
                           url="https://example.com/a", thesis="<script>alert(1)</script>", counter_thesis="c", score="0.8", threshold="0.70",
                           decision="entered", trade_id=1, created_at=r.clock.now())
    r.store._x("UPDATE trade SET event_ref=? WHERE id=1", ('javascript:alert(1)"><script>',))
    r, c = build(r)
    t = c.get("/karthik", headers=hdr(TK)).text
    assert "<script>alert" not in t and "<img src=x" not in t and "<b>x</b>" not in t
    assert 'href="javascript' not in t and "not a verified https link" in t


def test_state_survives_web_process_restart():
    r, c = build()
    c2 = TestClient(create_app(r.store, r.clock, auth=auth()), follow_redirects=False)  # brand-new process, same DB
    assert "$100,000.00" in c2.get("/anand", headers=hdr(TA)).text
    ck = c.post("/login", content="token=" + TA, headers={"content-type": "application/x-www-form-urlencoded"}).cookies.get(COOKIE_NAME)
    c2.cookies.set(COOKIE_NAME, ck)
    assert c2.get("/anand").status_code == 200  # signed cookie is valid across restarts when the secret is configured


def test_unknown_methods_and_paths():
    r, c = build()
    assert c.post("/karthik", headers=hdr(TK)).status_code == 405
    assert c.get("/nope").status_code == 404


def test_labels_are_not_double_escaped():
    r, c = build()
    t = c.get("/karthik", headers=hdr(TK)).text
    assert "&amp;amp;" not in t and "Realized P&amp;L" in t
