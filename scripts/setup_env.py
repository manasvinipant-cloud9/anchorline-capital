#!/usr/bin/env python3
"""Create a local .env (git-ignored, mode 600) by prompting with hidden input. Nothing is echoed or printed.
Existing values are kept unless you type a new one. Run:  .venv/bin/python scripts/setup_env.py"""
import getpass
import os
import pathlib

PATH = pathlib.Path(__file__).parent.parent / ".env"
FIELDS = [  # (name, secret?, default)
    ("ALPACA_KEY_ID", True, ""), ("ALPACA_SECRET_KEY", True, ""),
    ("ALPACA_BASE_URL", False, "https://paper-api.alpaca.markets"), ("ALPACA_PAPER", False, "true"),
    ("DATABASE_URL", False, "sqlite:///./local.db"), ("ENTRIES_ENABLED", False, "false"),
    ("LLM_PROVIDER", False, "gemini"), ("GEMINI_API_KEY", True, ""), ("SEC_USER_AGENT", False, ""),
    ("MAIL_MODE", False, "imap_smtp"), ("MAIL_SMTP_HOST", False, "smtp.gmail.com"), ("MAIL_SMTP_PORT", False, "465"),
    ("MAIL_IMAP_HOST", False, "imap.gmail.com"), ("MAIL_IMAP_PORT", False, "993"),
    ("MAIL_USER", False, ""), ("MAIL_PASSWORD", True, ""), ("MAIL_FROM", False, ""),
    ("MAIL_TEST_RECIPIENT", False, ""), ("MAIL_ALLOW_FACULTY", False, "false"),
]
cur = {}
if PATH.exists():
    for line in PATH.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            cur[k] = v
import re
CHECK = {"ALPACA_KEY_ID": (re.compile(r"^PK[A-Z0-9]{8,}$"), "an Alpaca PAPER key id starts with PK (not AK, not AQ...)"),
         "ALPACA_SECRET_KEY": (re.compile(r"^[A-Za-z0-9]{30,}$"), "that does not look like an Alpaca secret (about 40 letters/digits)"),
         "MAIL_PASSWORD": (re.compile(r"^[A-Za-z0-9]{16}$"), "a Gmail app password is 16 letters (spaces are removed for you); your normal password is NOT accepted"),
         "GEMINI_API_KEY": (re.compile(r"^(AIza|AQ\.)[A-Za-z0-9_\-.]{20,}$"), "a Gemini key starts with AIza or AQ.")}
for name, secret, default in FIELDS:
    have = cur.get(name) or default
    prompt = "%s %s: " % (name, "(hidden; Enter keeps existing)" if secret and cur.get(name) else "(hidden)" if secret else "[%s]" % have)
    while True:
        val = (getpass.getpass(prompt) if secret else input(prompt)).strip()
        if name == "MAIL_PASSWORD":
            val = val.replace(" ", "")
        chk = CHECK.get(name)
        if val and chk and not chk[0].match(val):
            print("  Not accepted: %s. Nothing was stored. Try again (Enter keeps the existing value)." % chk[1])
            continue
        if not val and chk and have and not chk[0].match(have):
            print("  The existing value is not valid for this field. Paste the right one.")
            continue
        break
    cur[name] = val or have
fd = os.open(str(PATH), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    f.write("# Local only. Git-ignored. Never share.\n" + "".join(("%s=%s\n" if " " not in v else '%s="%s"\n') % (k, v.strip('"')) for k, v in cur.items()))
os.chmod(str(PATH), 0o600)
print("Saved %s (mode 600). Stored: %s" % (PATH.name, ", ".join(k + (" (set)" if cur[k] else " (EMPTY)") for k in cur)))
