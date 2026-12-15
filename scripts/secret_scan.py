#!/usr/bin/env python3
"""Scan the working tree AND every commit in git history for secrets. Never prints a secret value (masked preview only).
Exit 0 = clean, 1 = findings. Mark a deliberate false positive with `# scan:allow` on that line."""
from __future__ import annotations

import re
import subprocess
import sys
from typing import List, Tuple

RULES = [
    ("alpaca_key_id", re.compile(r"\b(PK|AK)[A-Z0-9]{16,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("api_secret_assignment", re.compile(r"(?i)(secret|apca[-_]api[-_]secret[-_]key|api[-_]?key|token|passw(or)?d)\w*[\"']?\s*[:=]\s*[\"'][A-Za-z0-9/+_\-]{20,}[\"']")),
    ("sk_token", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("db_url_with_password", re.compile(r"postgres(?:ql)?://[^:\s/@]+:[^@\s]+@")),
    ("bearer_literal", re.compile(r"(?i)authorization[\"']?\s*[:=]\s*[\"']bearer\s+[A-Za-z0-9._\-]{20,}")),
]
BAD_FILES = re.compile(r"(^|/)(\.env(\.[^e].*)?|.*\.pem|.*\.key|.*\.db|.*\.sqlite3?)$")
SKIP_SUFFIX = (".png", ".jpg", ".ico", ".pdf", ".gz", ".zip")


def mask(s: str) -> str:
    return s[:3] + "***(%d chars)" % len(s)


def scan_text(label: str, text: str) -> List[Tuple[str, int, str, str]]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if "scan:allow" in line:
            continue
        for rule, rx in RULES:
            m = rx.search(line)
            if m:
                out.append((label, n, rule, mask(m.group(0))))
    return out


def git(*a: str) -> str:
    return subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout


def main() -> int:
    findings: List[Tuple[str, int, str, str]] = []
    files = [f for f in git("ls-files", "-co", "--exclude-standard").split("\n") if f]
    for f in files:
        if BAD_FILES.search(f) and f != ".env.example":
            findings.append((f, 0, "forbidden_file_in_tree", "-"))
        if f.endswith(SKIP_SUFFIX):
            continue
        try:
            findings += scan_text(f, open(f, encoding="utf-8", errors="ignore").read())
        except OSError:
            pass
    hist_files = set(git("log", "--all", "--name-only", "--pretty=format:").split("\n"))
    for f in sorted(x for x in hist_files if x and BAD_FILES.search(x) and x != ".env.example"):
        findings.append((f, 0, "forbidden_file_ever_committed", "-"))
    patch = git("log", "--all", "-p", "--no-color", "--pretty=format:commit %h")
    commit = "?"
    added: List[str] = []
    for line in patch.split("\n"):
        if line.startswith("commit "):
            commit = line[7:]
        elif line.startswith("+") and not line.startswith("+++"):
            added.append((commit, line[1:]))
    for commit, line in added:
        for f in scan_text("history@" + commit, line):
            findings.append(f)
    seen = set()
    for f in findings:
        if f in seen:
            continue
        seen.add(f)
        print("%s:%s  %s  %s" % f)
    print("files scanned: %d; commits scanned: %d; findings: %d" % (len(files), len(git("rev-list", "--all").split()), len(seen)))
    return 1 if seen else 0


if __name__ == "__main__":
    sys.exit(main())
