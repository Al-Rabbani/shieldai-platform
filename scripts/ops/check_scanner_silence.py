#!/usr/bin/env python3
"""Raise an alert when a scanner stops running, and clear it when it comes back.

WHY: scan_schedules already carries next_run_at, and NOTHING compared it to the clock. A scanner that
stopped - or a whole fleet that was wiped by a rebuild, which is exactly what happened on 28 Nov when
every binary in /opt/tools/bin disappeared - produced no alert at all. The register simply stopped
gaining rows, and silence in a scanner is indistinguishable from a clean estate. That is the same
failure class as the missing aws_iam handler: the platform reported health it had not measured.

Reads as postgres because scan_schedules and notifications are FORCE RLS, and an unbound read would
report "no schedules" for schedules that exist - turning a detector into a liar.

Resolution matters as much as detection: an alert that never clears trains the reader to ignore it, so
when a scanner runs again its open alert is acknowledged automatically with a recorded reason.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone

import psycopg2

ENV_FILE = "/opt/.env"
OWNER_EMAIL = os.environ.get("GDS_OWNER_EMAIL", "president@globaldigitalstreams.com")
ALERT_TYPE = "scanner_silent"
# A scanner is only "silent" once it is a whole interval late, not the moment next_run_at passes:
# a long sweep can legitimately overrun its own schedule and must not page.
MIN_GRACE_MINUTES = 30


def load_env() -> None:
    try:
        with open(ENV_FILE, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except OSError:
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description="alert on silent scanners")
    ap.add_argument("--apply", action="store_true", help="write alerts; without this it only reports")
    ap.add_argument("--grace-minutes", type=int, default=None,
                    help="override the grace period instead of using each row's own interval")
    args = ap.parse_args()

    load_env()
    conn = psycopg2.connect("dbname=gds_os")
    conn.autocommit = False
    silent = recovered = 0
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE lower(email) = lower(%s) AND is_active LIMIT 1",
                        (OWNER_EMAIL,))
            row = cur.fetchone()
            if not row:
                print(f"FATAL: no active user {OWNER_EMAIL} to receive the alert", file=sys.stderr)
                return 2
            user_id = row[0]

            # Overdue = a whole own-interval late (floored at MIN_GRACE_MINUTES), so an overrunning
            # sweep does not page while a genuinely stopped scanner does.
            cur.execute(
                """
                SELECT name, interval_minutes, last_run_at, next_run_at,
                       now() - next_run_at AS overdue_by
                  FROM scan_schedules
                 WHERE next_run_at IS NOT NULL
                   AND next_run_at < now() - (GREATEST(COALESCE(interval_minutes, 60),
                                                       %s) || ' minutes')::interval
                 ORDER BY next_run_at
                """,
                (MIN_GRACE_MINUTES,),
            )
            overdue = cur.fetchall()
            overdue_names = {r[0] for r in overdue}

            for name, interval, last_run, next_run, late in overdue:
                silent += 1
                msg = (f"Scanner silent: {name}. Last run {last_run or 'never'}, "
                       f"due {next_run}, now {late} overdue.")
                if not args.apply:
                    print(f"WOULD ALERT: {msg}")
                    continue
                cur.execute(
                    "SELECT id FROM notifications WHERE type = %s AND message LIKE %s "
                    "AND acknowledged_at IS NULL LIMIT 1",
                    (ALERT_TYPE, f"Scanner silent: {name}.%"),
                )
                if cur.fetchone():
                    print(f"already open: {name}")
                    continue
                cur.execute(
                    "INSERT INTO notifications (id, tenant_id, user_id, type, message, severity, "
                    "requires_ack, escalation_level, created_at) "
                    "SELECT gen_random_uuid(), tenant_id, %s, %s, %s, 'high', TRUE, 0, now() "
                    "FROM scan_schedules WHERE name = %s LIMIT 1",
                    (user_id, ALERT_TYPE, msg, name),
                )
                print(f"RAISED: {msg}")

            # Clear alerts for scanners that are current again. Without this the pager keeps escalating
            # a condition that no longer exists, and readers learn to ignore it.
            cur.execute(
                "SELECT id, message FROM notifications WHERE type = %s AND acknowledged_at IS NULL",
                (ALERT_TYPE,),
            )
            for nid, msg in cur.fetchall():
                name = msg.split("Scanner silent: ", 1)[-1].split(".", 1)[0]
                if name in overdue_names:
                    continue
                recovered += 1
                if not args.apply:
                    print(f"WOULD CLEAR: {name}")
                    continue
                cur.execute(
                    "UPDATE notifications SET acknowledged_at = now(), acknowledged_by = %s, "
                    "read_at = coalesce(read_at, now()), "
                    "last_delivery = 'auto_resolved: scanner is current again' WHERE id = %s",
                    (user_id, nid),
                )
                print(f"CLEARED: {name}")
        if args.apply:
            conn.commit()
        else:
            conn.rollback()
            print("dry run - pass --apply to write")
        print(f"silent={silent} recovered={recovered}")
        return 0
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print(f"FATAL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
