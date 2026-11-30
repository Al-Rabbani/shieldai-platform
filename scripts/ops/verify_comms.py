#!/usr/bin/env python3
"""Measure the channels this platform actually communicates over (NIS2 j.3, j.4).

A policy saying "we use TLS" is not evidence; a handshake is. This opens a real TLS connection to every configured
channel, records the protocol version and the certificate's remaining life, and refuses anything configured as plain
http. With --emergency-test it sends a REAL message through the emergency path and stores the provider's own message id,
because an untested emergency channel is a hope, not a control.

What it does NOT claim: voice and video are not operated by this platform, so they are recorded as out of scope rather
than counted as secured. It also cannot prove a human read anything, only that the message left the platform.

  python3 verify_comms.py                 # verify TLS on every configured channel
  python3 verify_comms.py --emergency-test # also send one real test through the emergency path
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import ssl
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import asyncpg
import httpx

RECORD = Path("/var/lib/gds-comms.json")
TIMEOUT = 10


def configured_channels() -> list[dict]:
    """Every channel the platform itself uses to send. Nothing is invented here: if it is not configured, it is absent."""
    channels = [
        {"type": "email", "name": "Resend transactional email", "url": "https://api.resend.com/emails"},
    ]
    slack = (os.environ.get("SLACK_WEBHOOK_URL") or "").strip()
    if slack:
        channels.append({"type": "chat", "name": "Slack webhook", "url": slack})
    return channels


def inspect_tls(url: str) -> dict:
    """Open a real TLS connection and report what it negotiated. No response body is needed or requested."""
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or 443
    result = {"endpoint_host": host, "scheme": parsed.scheme, "tls_version": None,
              "cert_days_remaining": None, "cert_issuer": None, "ok": False, "error": None}
    if parsed.scheme != "https":
        result["error"] = f"configured as {parsed.scheme}://, so traffic to this channel is NOT encrypted"
        return result
    context = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                result["tls_version"] = tls.version()
                cert = tls.getpeercert()
                not_after = cert.get("notAfter") if cert else None
                if not_after:
                    expires = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                    result["cert_days_remaining"] = int((expires - datetime.now(timezone.utc)).total_seconds() // 86400)
                issuer = dict(x[0] for x in (cert or {}).get("issuer", ()) if x)
                result["cert_issuer"] = issuer.get("organizationName") or issuer.get("commonName")
                result["ok"] = result["tls_version"] in ("TLSv1.2", "TLSv1.3")
                if not result["ok"]:
                    result["error"] = f"negotiated {result['tls_version']}, below TLSv1.2"
    except (ssl.SSLError, socket.error, OSError, ValueError) as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def send_emergency_email(subject: str, body: str) -> dict:
    """Send through the same Resend path the platform alerts use, and return the provider's message id."""
    key = (os.environ.get("RESEND_API_KEY") or "").strip()
    to = (os.environ.get("ALERT_EMAIL_TO") or "").strip()
    sender = (os.environ.get("ALERT_EMAIL_FROM") or "").strip()
    started = time.monotonic()
    if not key or not to:
        return {"channel_type": "email", "recipient": to or "(none configured)", "provider": "resend",
                "success": False, "latency_ms": 0, "provider_message_id": None,
                "error": "RESEND_API_KEY or ALERT_EMAIL_TO is not configured, so no emergency message can be sent"}
    # httpx, not urllib: api.resend.com sits behind Cloudflare, which answers urllib's default user agent with
    # "error code: 1010" and no explanation. That refusal is about the TEST HARNESS, not the channel, so using urllib
    # here would report a false negative - and gds_api.alerts.dispatch sends with httpx, so this now exercises the same
    # client path the platform actually uses.
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            response = client.post(
                "https://api.resend.com/emails",
                json={"from": sender, "to": [to], "subject": subject,
                      "html": f"<div style='font-family:sans-serif'>{body}</div>"},
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
        message_id = None
        if response.is_success:
            try:
                message_id = response.json().get("id")
            except ValueError:
                pass
        return {"channel_type": "email", "recipient": to, "provider": "resend", "success": response.is_success,
                "latency_ms": int((time.monotonic() - started) * 1000), "provider_message_id": message_id,
                "error": None if response.is_success else f"HTTP {response.status_code}: {response.text[:300]}"}
    except Exception as exc:  # noqa: BLE001 - the provider's refusal is the evidence
        return {"channel_type": "email", "recipient": to, "provider": "resend", "success": False,
                "latency_ms": int((time.monotonic() - started) * 1000), "provider_message_id": None,
                "error": str(exc)}


def send_emergency_slack(text: str) -> dict:
    url = (os.environ.get("SLACK_WEBHOOK_URL") or "").strip()
    if not url:
        return {"channel_type": "chat", "recipient": "(not configured)", "provider": "slack", "success": False,
                "latency_ms": 0, "provider_message_id": None, "error": "SLACK_WEBHOOK_URL is not configured"}
    started = time.monotonic()
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            response = client.post(url, json={"text": text}, headers={"Content-Type": "application/json"})
        return {"channel_type": "chat", "recipient": url.split("/services/")[-1][:12] + "...", "provider": "slack",
                "success": response.status_code == 200,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "provider_message_id": response.text.strip()[:40] or "ok",
                "error": None if response.status_code == 200 else f"HTTP {response.status_code}"}
    except Exception as exc:  # noqa: BLE001
        return {"channel_type": "chat", "recipient": "slack", "provider": "slack", "success": False,
                "latency_ms": int((time.monotonic() - started) * 1000), "provider_message_id": None,
                "error": str(exc)}


async def main_async(emergency_test: bool) -> int:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    tenant = os.environ.get("GDS_TENANT_ID", "2ec10dd0-e48e-4043-8c88-5998ba5e23b0")
    channels = configured_channels()
    checks = []
    for channel in channels:
        result = await asyncio.to_thread(inspect_tls, channel["url"])
        checks.append({**channel, **result})
        state = "ok  " if result["ok"] else "FAIL"
        print(f"  {state} {channel['name']:<26} {result['scheme']} {result['tls_version'] or '-':<8} "
              f"{result['cert_days_remaining'] if result['cert_days_remaining'] is not None else '-':>4}d  "
              f"{result['error'] or ''}")

    tests = []
    if emergency_test:
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        subject = f"[GDS OS] Emergency channel test {stamp}"
        body = ("This is a scheduled end-to-end test of the GDS OS emergency notification channel. "
                "If you received this, the emergency path works. No action is required.")
        email = await asyncio.to_thread(send_emergency_email, subject, body)
        tests.append(email)
        print(f"  emergency email -> {email['recipient']}: {'sent' if email['success'] else 'FAILED'} "
              f"id={email['provider_message_id']} {email['error'] or ''}")
        slack = await asyncio.to_thread(send_emergency_slack, f"GDS OS emergency channel test {stamp}")
        tests.append(slack)
        print(f"  emergency slack -> {'sent' if slack['success'] else 'FAILED'} {slack['error'] or ''}")

    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT set_config('gds.tenant_id', $1::text, false)", tenant)
        for check in checks:
            await conn.execute(
                """INSERT INTO comms_channel_checks
                       (tenant_id, channel_type, channel_name, endpoint_host, scheme, tls_version,
                        cert_days_remaining, cert_issuer, ok, error)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",
                tenant, check["type"], check["name"], check["endpoint_host"], check["scheme"],
                check["tls_version"], check["cert_days_remaining"], check["cert_issuer"], check["ok"], check["error"],
            )
        for test in tests:
            await conn.execute(
                """INSERT INTO emergency_channel_tests
                       (tenant_id, channel_type, recipient, provider, provider_message_id, success, latency_ms, error)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
                tenant, test["channel_type"], test["recipient"], test["provider"], test["provider_message_id"],
                test["success"], test["latency_ms"], test["error"],
            )
    finally:
        await conn.close()

    RECORD.write_text(json.dumps({
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "channels": checks,
        "emergency_tests": tests,
        "voice_video": "not operated by this platform; the owner's own conferencing is outside its control",
    }, indent=2) + "\n")
    bad = [c["name"] for c in checks if not c["ok"]]
    print(f"channels {len(checks)}, failing {len(bad)}{': ' + ', '.join(bad) if bad else ''}")
    if tests:
        print(f"emergency tests {len(tests)}, successful {sum(1 for t in tests if t['success'])}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--emergency-test", action="store_true", help="send one real message through the emergency path")
    args = ap.parse_args()
    sys.exit(asyncio.run(main_async(args.emergency_test)))
