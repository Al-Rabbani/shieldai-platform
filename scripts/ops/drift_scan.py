#!/usr/bin/env python3
"""Measure this host's real security configuration and record drift from an approved baseline.

Before this script, nothing on the platform had ever measured a configuration baseline: config_baselines and
configuration_drift did not exist, and the drift page called four entity names that resolved to nothing. Every setting
below is read from the host or from this platform, so a drift row always carries a real expected value and a real
actual value.

Deliberately not baselined yet, and named here rather than silently omitted: TLS certificate expiry (needs the live
certificate path, not guessed), kernel sysctl values, and package versions (already covered by the CVE scanner).

Usage:
    python3 drift_scan.py              # measure, compare with the approved baseline, write drift
    python3 drift_scan.py --approve    # capture the current state and approve it as the reference
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import hashlib
import json
from pathlib import Path
import os
import subprocess
import sys
import urllib.request

sys.path.insert(0, "/opt/gds-os/apps/api")

from sqlalchemy import text  # noqa: E402

from gds_api.db import async_session_factory  # noqa: E402
from gds_api.tenant_binding import bind_tenant  # noqa: E402

TENANT = os.environ.get("GDS_TENANT_ID", "2ec10dd0-e48e-4043-8c88-5998ba5e23b0")
TARGET = "api-host"
BASELINE_NAME = "api-host security configuration"

# Stated policy: what a change to this setting means. Severity is a judgement written down, not a computed score.
SEVERITY = {
    "ssh.permit_root_login": "high",
    "ssh.password_authentication": "high",
    "firewall.default_incoming": "high",
    "api.header.csp": "medium",
    "api.header.hsts": "medium",
    "api.header.x_frame_options": "low",
    "api.header.x_content_type_options": "low",
    "api.header.referrer_policy": "low",
    "edge.header.csp": "medium",
    "edge.header.hsts": "medium",
    "edge.header.x_frame_options": "low",
    "edge.header.x_content_type_options": "low",
    "edge.header.referrer_policy": "low",
    "listen.ports": "medium",
    "postgres.rls_forced_tables": "high",
}


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _sshd_value(name: str) -> str:
    """First match wins, reading sshd_config and its drop-ins, as sshd itself does."""
    paths = ["/etc/ssh/sshd_config"] + sorted(glob.glob("/etc/ssh/sshd_config.d/*.conf"))
    for path in paths:
        for line in _read(path).splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            if parts and parts[0].lower() == name.lower():
                return parts[1].strip() if len(parts) > 1 else "yes"
    return "unset (sshd default: yes)"


def _run(argv: list[str]) -> str:
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=20)
        return (out.stdout or "") + (out.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""


def _firewall_default() -> str:
    out = _run(["ufw", "status", "verbose"])
    if "Status: active" not in out:
        return "ufw inactive"
    for line in out.splitlines():
        if line.lower().startswith("default:"):
            return line.split(":", 1)[1].strip()
    return "ufw active, default not reported"


# The same five headers, measured twice: what this API sends itself, and what the edge adds in front of it.
SECURITY_HEADERS = {
    "Strict-Transport-Security": "hsts",
    "Content-Security-Policy": "csp",
    "X-Frame-Options": "x_frame_options",
    "X-Content-Type-Options": "x_content_type_options",
    "Referrer-Policy": "referrer_policy",
}
ENDPOINTS = {
    "api": "http://127.0.0.1:8000/health",
    "edge": "https://app.globaldigitalsecurity.io/health",
}


def _headers_from(url: str) -> dict[str, str] | str:
    try:
        with urllib.request.urlopen(url, timeout=15) as resp:
            return {k.lower(): v for k, v in resp.headers.items()}
    except Exception as exc:  # noqa: BLE001 - an unreachable endpoint is itself a measurement
        return f"unmeasured: {type(exc).__name__}"


def _header_settings() -> dict[str, str]:
    settings: dict[str, str] = {}
    for prefix, url in ENDPOINTS.items():
        headers = _headers_from(url)
        for name, key in SECURITY_HEADERS.items():
            settings[f"{prefix}.header.{key}"] = (
                headers if isinstance(headers, str) else ("present" if name.lower() in headers else "absent")
            )
    return settings


def _listening_ports() -> str:
    ports = set()
    for line in _run(["ss", "-ltnH"]).splitlines():
        parts = line.split()
        if len(parts) >= 4:
            ports.add(parts[3].rsplit(":", 1)[-1])
    return ",".join(sorted(ports, key=lambda p: int(p) if p.isdigit() else 0)) or "unmeasured"


async def _rls_forced(db) -> str:
    try:
        row = (await db.execute(text(
            "SELECT count(*) FROM pg_class WHERE relrowsecurity AND relforcerowsecurity AND relkind = 'r'"
        ))).scalar()
        return str(row)
    except Exception as exc:  # noqa: BLE001
        return f"unmeasured: {type(exc).__name__}"


async def collect(db) -> dict[str, str]:
    settings = {
        "ssh.permit_root_login": _sshd_value("PermitRootLogin"),
        "ssh.password_authentication": _sshd_value("PasswordAuthentication"),
        "firewall.default_incoming": _firewall_default(),
        "listen.ports": _listening_ports(),
        "postgres.rls_forced_tables": await _rls_forced(db),
    }
    settings.update(_header_settings())
    return settings


def checksum(settings: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


# Settings where a HIGHER measured value is better. An improvement is recorded as drift_type "improved"
# with severity info, kept out of open drift and closing any earlier row on that setting.
HIGHER_IS_BETTER = {"postgres.rls_forced_tables"}


def diff(baseline: dict[str, str], current: dict[str, str]) -> list[dict[str, str]]:
    """Every key in the baseline that no longer matches. A key that vanished is a missing control, not a blank."""
    rows = []
    for key, expected in sorted(baseline.items()):
        actual = current.get(key)
        if actual is None:
            rows.append({"setting_key": key, "drift_type": "control_missing", "expected": expected,
                         "actual": "not measurable now", "severity": SEVERITY.get(key, "medium")})
        elif str(actual) != str(expected):
            # Direction matters. Four MORE tables under FORCE RLS is a hardening, not a regression, and reporting it
            # as high drift trains the reader to ignore the alert. A setting with no declared direction keeps exact
            # equality, because guessing a direction is how a real regression gets waved through.
            if key in HIGHER_IS_BETTER:
                try:
                    if float(str(actual)) > float(str(expected)):
                        rows.append({"setting_key": key, "drift_type": "improved", "expected": expected,
                                     "actual": str(actual), "severity": "info"})
                        continue
                except ValueError:
                    pass
            rows.append({"setting_key": key, "drift_type": "changed", "expected": expected,
                         "actual": str(actual), "severity": SEVERITY.get(key, "low")})
    return rows


async def main() -> int:
    approve = "--approve" in sys.argv
    tenant = __import__("uuid").UUID(TENANT)
    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        current = await collect(db)

        row = (await db.execute(text(
            "SELECT id, settings FROM config_baselines "
            "WHERE tenant_id = :t AND target = :target AND is_approved LIMIT 1"
        ), {"t": tenant, "target": TARGET})).mappings().first()

        if row is None or approve:
            payload = json.dumps(current, sort_keys=True)
            await db.execute(text(
                "INSERT INTO config_baselines (tenant_id, name, target, settings, settings_checksum, is_approved, approved_by, approved_at) "
                "VALUES (:t, :name, :target, CAST(:settings AS jsonb), :sum, :approved, :by, CASE WHEN :approved THEN now() END)"
            ), {"t": tenant, "name": BASELINE_NAME, "target": TARGET, "settings": payload,
                "sum": checksum(current), "approved": approve,
                "by": "ops-console@globaldigitalsecurity.io" if approve else None})
            await db.commit()
            state = "captured and approved as the reference" if approve else "captured, awaiting approval"
            print(f"baseline {state}: {len(current)} settings from this host")
            if not approve:
                print("no approved baseline existed, so no drift is claimed; re-run with --approve to set the reference")
            return 0

        baseline_id = row["id"]
        baseline = row["settings"] if isinstance(row["settings"], dict) else json.loads(row["settings"])
        drifts = diff(baseline, current)

        for d in drifts:
            await db.execute(text(
                "INSERT INTO configuration_drift (tenant_id, baseline_id, asset, setting_key, drift_type, severity, "
                "expected_value, actual_value, status, auto_correctable, risk_score, dedup_key) "
                "VALUES (:t, :b, :asset, :key, :dtype, :sev, :expected, :actual, 'detected', false, "
                "CASE :sev WHEN 'critical' THEN 90 WHEN 'high' THEN 70 WHEN 'medium' THEN 40 ELSE 15 END, :dedup) "
                "ON CONFLICT (tenant_id, dedup_key) WHERE status = 'detected' DO UPDATE SET "
                "actual_value = EXCLUDED.actual_value, expected_value = EXCLUDED.expected_value, "
                "severity = EXCLUDED.severity, drift_type = EXCLUDED.drift_type, detected_at = now()"
            ), {"t": tenant, "b": baseline_id, "asset": TARGET, "key": d["setting_key"], "dtype": d["drift_type"],
                "sev": d["severity"], "expected": d["expected"], "actual": d["actual"],
                "dedup": f"{TARGET}:{d['setting_key']}"})

        # A setting that matches the baseline again is corrected, and the row says so rather than disappearing.
        improved = [d for d in drifts if d["drift_type"] == "improved"]
        drifts = [d for d in drifts if d["drift_type"] != "improved"]
        for d in improved:
            print(f"  [improved] {d['setting_key']}: {d['expected']!r} -> {d['actual']!r} (better, not drift)")

        # An improved setting is not an open drift, so it counts as matching and its earlier row is closed.
        matched = [k for k in baseline if k not in {d["setting_key"] for d in drifts}]
        if matched:
            await db.execute(text(
                "UPDATE configuration_drift SET status = 'corrected', corrected_at = now() "
                "WHERE tenant_id = :t AND status = 'detected' AND setting_key = ANY(:keys)"
            ), {"t": tenant, "keys": matched})
        await db.commit()

        # Written AFTER the commit: a heartbeat that survives a rollback would claim a comparison that never landed.
        # The collector treats a missing or stale heartbeat as unmeasured, never as "no drift".
        try:
            import datetime as _dt
            heartbeat = {
                "measured_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "baseline_id": str(baseline_id),
                "settings_measured": len(current),
                "settings_in_baseline": len(baseline),
                "drift": len(drifts),
                "matching": len(matched),
                "drift_settings": [d["setting_key"] for d in drifts],
            }
            _path = Path("/var/lib/gds-drift-last.json")
            _path.write_text(json.dumps(heartbeat, indent=2) + "\n")
            _path.chmod(0o644)
        except Exception as exc:                                  # a heartbeat failure must not lose the comparison
            print(f"warning: heartbeat not written: {type(exc).__name__}: {exc}")

        print(f"measured {len(current)} settings against baseline {baseline_id}: {len(drifts)} drift, "
              f"{len(matched)} matching")
        for d in drifts:
            print(f"  [{d['severity']}] {d['setting_key']}: expected {d['expected']!r}, actual {d['actual']!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
