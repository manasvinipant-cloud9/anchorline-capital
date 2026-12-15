import pytest

from anchorline.mail import RecipientBlocked, RecipientPolicy, TrustConfig, evaluate_auth, html_to_text, parse_raw_email
from mailhelpers import AUTH_DKIM_FAIL, AUTH_GOOD, KARTHIK, mkmail

TRUST = TrustConfig(trusted_authserv_id="mx.google.com")


def auth(raw, trust=TRUST):
    return evaluate_auth(parse_raw_email(raw), trust)


def test_genuine_message_verifies():
    r = auth(mkmail())
    assert r.verified and r.reasons == []


def test_sender_case_insensitive():
    assert auth(mkmail(frm="SQUAD_1@PG27.MESASCHOOL.CO")).verified


def test_forged_display_name_other_address_fails():
    r = auth(mkmail(frm="attacker@evil.com", display="Karthik <squad_1@pg27.mesaschool.co>"))
    assert r.status == "failed" and "from_address_not_authorised_sender" in r.reasons


def test_lookalike_domain_fails():
    assert auth(mkmail(frm="squad_1@pg27.mesaschool.co.evil.com")).status == "failed"


def test_right_address_but_dkim_dmarc_fail():
    r = auth(mkmail(ar=(AUTH_DKIM_FAIL,)))
    assert r.status == "failed" and "dkim_not_pass_and_aligned" in r.reasons


def test_dkim_pass_for_unrelated_domain_is_not_aligned():
    bad = AUTH_GOOD.replace("header.i=@pg27.mesaschool.co", "header.i=@evil.com")
    assert auth(mkmail(ar=(bad,))).status == "failed"


def test_parent_domain_signature_is_relaxed_aligned():
    ok = AUTH_GOOD.replace("header.i=@pg27.mesaschool.co", "header.d=mesaschool.co")
    assert auth(mkmail(ar=(ok,))).verified


def test_no_authentication_results_is_unavailable_not_verified():
    r = auth(mkmail(ar=()))
    assert r.status == "unavailable" and not r.verified


def test_no_trusted_provider_configured_fails_closed():
    assert auth(mkmail(), TrustConfig()).status == "unavailable"


def test_attacker_supplied_header_from_other_authserv_is_ignored():
    forged = "evil.example.net; dkim=pass header.d=pg27.mesaschool.co; dmarc=pass header.from=pg27.mesaschool.co"
    assert auth(mkmail(ar=(forged,))).status == "unavailable"


def test_attacker_header_claiming_trusted_id_loses_to_providers_topmost_header():
    # provider prepends its own (fail) above the sender-injected "pass" copy
    r = auth(mkmail(ar=(AUTH_DKIM_FAIL, AUTH_GOOD)))
    assert r.status == "failed"


def test_two_from_headers_fail():
    raw = mkmail().replace(b"From: " + KARTHIK.encode(), b"From: " + KARTHIK.encode() + b"\r\nFrom: other@x.com", 1)
    assert auth(raw).status == "failed"


def test_two_addresses_in_one_from_fail():
    raw = mkmail(frm="a@x.com, " + KARTHIK)
    assert auth(raw).status == "failed"


def test_parse_multipart_extracts_plain_and_counts_attachments():
    m = parse_raw_email(mkmail(html="<p>hi</p>", attach=True))
    assert m.text.strip().startswith("Please reduce") and m.has_html and m.attachments == 1


def test_html_only_text_strips_scripts():
    assert html_to_text("<p>Hello</p><script>evil()</script><style>x{}</style> there") == "Hello there"


def test_recipient_policy_fails_closed_and_blocks_faculty_by_default():
    with pytest.raises(RecipientBlocked):
        RecipientPolicy().report_to()
    with pytest.raises(RecipientBlocked):
        RecipientPolicy(test_recipient=KARTHIK).report_to()  # test address cannot be the faculty address
    assert RecipientPolicy(test_recipient="me@example.com").report_to() == "me@example.com"
    assert RecipientPolicy(allow_faculty=True).report_to() == KARTHIK
