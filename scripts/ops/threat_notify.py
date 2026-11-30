#!/usr/bin/env python3
"""Inform affected users of significant threats, and record that it happened (NIS2 Art.23.4).

A significant threat is an open critical or high incident. This lists every one that has no recorded decision, and with
--send it tells the platform's active users about all of them in one message, storing the provider's message id against
each incident. With --not-notify it records a decision NOT to inform, which requires a reason: "we chose not to say
anything" is a decision, and it must be able to be read back and defended.

The platform does not decide this on the owner's behalf silently: every row names who decided and why, so a wrong call
is visible rather than buried.

  python3 threat_notify.py                                  # report what needs a decision
  python3 threat_notify.py --send                           # notify active users about every undecided incident
  python3 threat_notify.py --not-notify <incident-id> --reason "internal tabletop exercise, no real impact"
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

import asyncpg
import httpx

DECIDED_BY = "GDS OS platform, on the owner's standing instruction to build and close what can be measured"
TIMEOUT = 15


async def send_email(recipients: list[str], subject: str, body: str) -> dict:
    key = (os.environ.get("RESEND_API_KEY") or "").strip()
    sender = (os.environ.get("ALERT_EMAIL_FROM") or "").strip()
    if not key or not recipients:
        return {"success": False, "message_id": None, "error": "RESEND_API_KEY or recipients missing"}
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            response = client.post(
                "https://api.resend.com/emails",
                json={"from": sender, "to": recipients, "subject": subject,
                      "html": f"<div style='font-family:sans-serif'>{body}</div>"},
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
        message_id = None
        if response.is_success:
            try:
                message_id = response.json().get("id")
            except ValueError:
                pass
        return {"success": response.is_success, "message_id": message_id,
                "error": None if response.is_success else f"HTTP {response.status_code}: {response.text[:300]}"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "message_id": None, "error": str(exc)}


async def main_async(send: bool, not_notify: list[str], reason: str | None) -> int:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    tenant = os.environ.get("GDS_TENANT_ID", "2ec10dd0-e48e-4043-8c88-5998ba5e23b0")
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT set_config('gds.tenant_id', $1::text, false)", tenant)

        if not_notify:
            if not reason:
                print("--not-notify requires --reason: a decision not to inform must say why")
                return 2
            for ref in not_notify:
                row = await conn.fetchrow(
                    "SELECT id, title, severity FROM incidents WHERE id::text = $1", ref)
                if row is None:
                    print(f"  no incident {ref}")
                    continue
                await conn.execute(
                    """INSERT INTO threat_notifications
                           (tenant_id, threat_ref, threat_title, severity, affected_recipients, decision,
                            decision_reason, decided_by, decided_at)
                       VALUES ($1,$2,$3,$4,'[]'::jsonb,'not_notify',$5,$6, now())
                       ON CONFLICT (tenant_id, threat_ref) DO NOTHING""",
                    tenant, ref, row["title"], row["severity"], reason, DECIDED_BY)
                print(f"  not notified: {row['title'][:60]} ({reason[:60]})")

        open_rows = await conn.fetch(
            """SELECT i.id::text AS ref, i.title, i.severity, i.created_at
                 FROM incidents i
                WHERE i.resolved_at IS NULL AND i.severity IN ('critical', 'high')
                  AND NOT EXISTS (SELECT 1 FROM threat_notifications n WHERE n.threat_ref = i.id::text)
                ORDER BY i.created_at""")
        if not open_rows:
            print("no open critical or high incident is waiting for a notification decision")
            return 0
        print(f"{len(open_rows)} incident(s) waiting for a decision:")
        for row in open_rows:
            print(f"  [{row['severity']}] {row['title'][:70]}")
        if not send:
            print("re-run with --send to inform the active users about these")
            return 0

        users = await conn.fetch("SELECT email FROM users WHERE is_active ORDER BY email")
        recipients = [u["email"] for u in users]
        if not recipients:
            print("no active user exists, so nobody can be informed")
            return 1
        lines = "".join(
            f"<li><b>[{row['severity'].upper()}]</b> {row['title']}</li>" for row in open_rows)
        body = (
            "<p>This is a security notification about the GDS OS platform you use.</p>"
            f"<p>The following significant threats are open against the service:</p><ul>{lines}</ul>"
            "<p>Remediation is tracked in the platform's register. No action is required from you; "
            "this message exists so you are not learning about it later.</p>"
        )
        result = await send_email(recipients, f"[GDS OS] Security notification: {len(open_rows)} open significant threat(s)", body)
        print(f"  email to {', '.join(recipients)}: {'sent' if result['success'] else 'FAILED'} "
              f"id={result['message_id']} {result['error'] or ''}")
        if not result["success"]:
            return 1
        for row in open_rows:
            await conn.execute(
                """INSERT INTO threat_notifications
                       (tenant_id, threat_ref, threat_title, severity, affected_recipients, decision,
                        decision_reason, decided_by, decided_at, channel, provider_message_id,
                        delivery_success, delivered_at)
                   VALUES ($1,$2,$3,$4,$5::jsonb,'notify',$6,$7, now(),'email',$8,true, now())
                   ON CONFLICT (tenant_id, threat_ref) DO NOTHING""",
                tenant, row["ref"], row["title"], row["severity"], json.dumps(recipients),
                "open significant threat; affected users are informed rather than left to discover it", DECIDED_BY,
                result["message_id"])
        print(f"recorded {len(open_rows)} notification decision(s) with delivery proof")
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--not-notify", action="append", default=[], metavar="INCIDENT_ID")
    ap.add_argument("--reason")
    args = ap.parse_args()
    sys.exit(asyncio.run(main_async(args.send, args.not_notify, args.reason)))
