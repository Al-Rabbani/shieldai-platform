#!/usr/bin/env python3
"""Audit what information the test suite actually uses (ISO 27001 8.33).

Test information is only protected if testing never needs production data. This checks the test tree for the three ways
that breaks: a test writing to a production state path, a real secret value appearing in test code, or a test pointing at
the production database.

  python3 test_isolation.py
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

RECORD = Path("/var/lib/gds-test-isolation.json")
TESTS = Path(__file__).resolve().parents[2] / "tests"
ENV = Path("/opt/.env")

WRITE_CALL = re.compile(r"(write_text|write_bytes|open\s*\([^)]*['\"]w|shutil\.(copy|move)|os\.(remove|unlink|rename))")
PROD_STATE = re.compile(r"/var/lib/gds-|/var/backups/|/opt/\.env|/etc/(nginx|supervisor|postgresql)")
PROD_DSN = re.compile(r"postgresql(\+\w+)?://[^\s'\"]*(?:@(?:127\.0\.0\.1|localhost))?/(gds_os|postgres)")
SECRET_KEYS = ("RESEND_API_KEY", "JWT_SECRET_KEY", "CI_GATE_API_KEY", "GITHUB_TOKEN")


def env_secrets() -> dict[str, str]:
    """Read the real secret values so the audit can prove they are absent from the test tree.

    Values are compared, never printed or stored: only the KEY NAME of a match is recorded.
    """
    values: dict[str, str] = {}
    if not ENV.exists():
        return values
    try:
        for line in ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" not in line or line.lstrip().startswith("#"):
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key in SECRET_KEYS and len(value) >= 12:
                values[key] = value
    except OSError:
        pass
    return values


def main() -> int:
    files = sorted(TESTS.glob("*.py"))
    secrets = env_secrets()
    prod_writes, secret_hits, dsn_hits, prod_refs = [], [], [], []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for number, line in enumerate(text.splitlines(), 1):
            if WRITE_CALL.search(line) and PROD_STATE.search(line):
                prod_writes.append({"file": path.name, "line": number, "text": line.strip()[:120]})
            if PROD_DSN.search(line):
                dsn_hits.append({"file": path.name, "line": number, "text": line.strip()[:120]})
            if PROD_STATE.search(line) or "globaldigitalsecurity.io" in line:
                prod_refs.append(path.name)
        for key, value in secrets.items():
            if value in text:
                secret_hits.append({"file": path.name, "secret": key})
    record = {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "test_files": len(files),
        "secrets_compared": sorted(secrets),
        "production_state_writes": prod_writes,
        "secret_values_in_tests": secret_hits,
        "production_dsn_references": dsn_hits,
        "files_referencing_production_paths_or_hosts": sorted(set(prod_refs)),
    }
    RECORD.write_text(json.dumps(record, indent=2) + "\n")
    print(f"test files scanned: {len(files)}")
    print(f"production state writes: {len(prod_writes)}")
    for hit in prod_writes:
        print(f"  ! {hit['file']}:{hit['line']} {hit['text']}")
    print(f"secret values found in test code: {len(secret_hits)} (compared {len(secrets)} of {len(SECRET_KEYS)})")
    for hit in secret_hits:
        print(f"  ! {hit['file']} contains the value of {hit['secret']}")
    print(f"production DSN references: {len(dsn_hits)}")
    for hit in dsn_hits:
        print(f"  ! {hit['file']}:{hit['line']} {hit['text']}")
    print(f"files referencing production paths or hosts (assertions about config are expected): "
          f"{len(set(prod_refs))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
