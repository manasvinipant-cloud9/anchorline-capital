import importlib.util
import pathlib

from fastapi.testclient import TestClient

from anchorline.dashboard import AuthConfig
from anchorline.web import create_app
from helpers import Rig

spec = importlib.util.spec_from_file_location("secret_scan", pathlib.Path(__file__).parent.parent / "scripts" / "secret_scan.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)


def rules(text):
    return {f[2] for f in ss.scan_text("x", text)}


def test_scanner_finds_realistic_secrets_and_masks_values():
    fake_key = "PK" + "ABCDEFGHIJKLMNOPQRST"
    assert "alpaca_key_id" in rules("key = " + fake_key)
    assert "api_secret_assignment" in rules('ALPACA_SECRET_KEY = "' + "a1B2c3D4" * 5 + '"')
    assert "db_url_with_password" in rules("postgresql://user:hunter2@host/db")  # scan:allow (fake)
    assert "private_key_block" in rules("-----BEGIN RSA PRIVATE KEY-----")  # scan:allow (fake)
    assert "sk_token" in rules("sk-" + "x" * 30)
    out = ss.scan_text("x", "key = " + fake_key)[0]
    assert fake_key not in " ".join(map(str, out))


def test_scanner_ignores_names_only_and_allowed_lines():
    assert rules("ALPACA_KEY_ID=\nALPACA_SECRET_KEY=\nDATABASE_URL=sqlite:///./local.db") == set()
    assert rules("token = 'a1B2c3D4a1B2c3D4a1B2c3D4'  # scan:allow") == set()


def test_dashboard_never_echoes_tokens_or_session_secret_in_any_page():
    toks = {"DASH_TOKEN_KARTHIK": "karthik-token-" + "k" * 20, "DASH_TOKEN_ANAND": "anand-token-" + "a" * 20,
            "DASH_TOKEN_FAMILY_F01": "family-token-" + "f" * 20, "DASH_SESSION_SECRET": "session-secret-" + "s" * 25}
    r = Rig()
    r.store.insert_snapshot(r.clock.now(), r.broker.get_account(), [])
    c = TestClient(create_app(r.store, r.clock, auth=AuthConfig.from_env(toks)), follow_redirects=False)
    bodies = []
    for tok, paths in ((toks["DASH_TOKEN_KARTHIK"], ["/karthik", "/anand", "/family/f01", "/api/status", "/healthz"]),
                       (toks["DASH_TOKEN_ANAND"], ["/anand", "/karthik"]), (toks["DASH_TOKEN_FAMILY_F01"], ["/family/f01", "/family/f02"])):
        for p in paths:
            res = c.get(p, headers={"Authorization": "Bearer " + tok})
            bodies.append(res.text + str(dict(res.headers)))
    for v in toks.values():
        assert not any(v in b for b in bodies), v[:8]


def test_repository_is_clean_right_now():
    import subprocess, sys
    res = subprocess.run([sys.executable, str(pathlib.Path(ss.__file__)), ], capture_output=True, text=True, cwd=pathlib.Path(ss.__file__).parent.parent)
    assert res.returncode == 0, res.stdout[-1500:]
