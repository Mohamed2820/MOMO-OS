#!/usr/bin/env python3
# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Fail when a tracked file looks like it contains a credential.

Repository-owned and dependency-free so the check needs no third-party action
and no extra secret. Run locally with ``python3 tools/scan_secrets.py``; CI runs
it on every push and pull request.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google-api-key", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("github-token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("github-pat-fine-grained", re.compile(r"github_pat_[A-Za-z0-9_]{22,}")),
    ("openai-style-key", re.compile(r"sk-[A-Za-z0-9]{32,}")),
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("slack-token", re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("telegram-bot-token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_\-]{35}\b")),
)

ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|password|passwd|private[_-]?key)\b\s*[:=]\s*[\"']([^\"']{20,})[\"']"
)
PLACEHOLDERS = ("example", "placeholder", "dummy", "made-up", "your-", "xxx", "<", "${")
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".zip", ".gz", ".pdf", ".ico", ".woff", ".woff2"}


def tracked_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        raise SystemExit("scan_secrets: git ls-files failed")
    return [ROOT / name for name in result.stdout.split("\x00") if name]


def scan(path: Path) -> list[str]:
    if path.suffix.lower() in SKIP_SUFFIXES:
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []
    findings: list[str] = []
    for label, pattern in PATTERNS:
        for match in pattern.finditer(text):
            findings.append(f"{path.relative_to(ROOT)}: {label} at offset {match.start()}")
    for match in ASSIGNMENT.finditer(text):
        value = match.group(2).lower()
        if any(marker in value for marker in PLACEHOLDERS):
            continue
        findings.append(f"{path.relative_to(ROOT)}: long literal assigned to '{match.group(1)}'")
    return findings


def main() -> int:
    findings: list[str] = []
    for path in tracked_files():
        findings.extend(scan(path))
    if findings:
        print("Potential credentials found:", file=sys.stderr)
        for item in findings:
            print("  " + item, file=sys.stderr)
        return 1
    print("No credential patterns found in tracked files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
