#!/usr/bin/env python3
"""Alert when a service level objective is breached, so the number is not just a page nobody opens.

MEASURED BEFORE THIS (25 Nov 2026): GET /slo reported five objectives with two breached, and nothing in the platform
read it. A status page that only speaks when asked is a status page that speaks after the incident review. The
delivery ladder already existed (gds-raise-alert.py inserts an acknowledgeable notification with a 30 minute dedupe,
gds-page.py delivers and escalates it on a 5/15/60 minute ladder), so this script only decides WHAT to say and hands
it to that one path. It computes nothing itself: it calls slo_api.build_report, the same function the route serves, so
the alert and the page can never disagree.

Deliberately silent about `at_risk` and `unmeasured`. An alert that fires on a number still inside its target trains
people to ignore the channel, and an objective the platform could not measure already says so on the page; turning
"Prometheus was unreachable" into a page would mean a monitoring outage wakes somebody up as if a promise had been
broken.

Runs from cron as root and invokes the raiser as postgres, because notifications is a FORCE RLS table and the raiser
connects over peer auth as the database owner.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys

sys.path.insert(0, os.environ.get("GDS_API_PATH", "/opt/gds-os/apps/api"))

RAISER = "/usr/local/bin/gds-raise-alert.py"
DEDUPE_MINUTES = "120"


def _load_env() -> None:
    for path in ("/opt/.env", "/opt/gds-pager.env"):
        try:
            with open(path, encoding="utf-8") as handle:
                lines = handle.readlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


async def measure(tenant_id: str) -> dict:
    from gds_api.db import async_session_factory
    from gds_api.slo_api import build_report

    async with async_session_factory() as db:
        return await build_report(db, tenant_id)



def close_recovered(tenant_id: str, report: dict) -> list[str]:
    """Acknowledge any open SLO alert whose objective is no longer breached, naming the measurement.

    Runs as postgres for the same reason the raiser does: it must see every tenant's notifications and the table is
    FORCE-RLS. Acknowledging stops the delivery ladder; it does not delete the row.
    """
    from gds_api.slo_recovery import recovered_alert_types, recovery_note

    query = (
        "SELECT DISTINCT type FROM notifications "
        "WHERE type LIKE 'slo_breach:%' AND acknowledged_at IS NULL"
    )
    read = subprocess.run(
        ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-Atc", query],
        capture_output=True, text=True,
    )
    if read.returncode != 0:
        print(f"slo_check: could not read open alerts: {(read.stderr or '').strip()[:200]}", file=sys.stderr)
        return []
    open_types = [line.strip() for line in (read.stdout or "").splitlines() if line.strip()]

    notes: list[str] = []
    for alert_type in recovered_alert_types(report, open_types):
        note = recovery_note(alert_type, report)
        written = subprocess.run(
            ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-v", "ON_ERROR_STOP=1",
             "-c", f"UPDATE notifications SET acknowledged_at = now(), last_delivery = '{note}' "
                   f"WHERE type = '{alert_type}' AND acknowledged_at IS NULL"],
            capture_output=True, text=True,
        )
        if written.returncode == 0:
            # A closure is a governance act even when no human performed it, so it is recorded with user_id left
            # NULL rather than attributed to an operator who did not decide anything.
            subprocess.run(
                ["sudo", "-u", "postgres", "psql", "-d", "gds_os", "-v", "ON_ERROR_STOP=1", "-c",
                 "INSERT INTO audit_events (id, tenant_id, user_id, action, detail, created_at) VALUES "
                 f"(gen_random_uuid(), '{tenant_id}', NULL, 'slo.recovered', "
                 f"jsonb_build_object('alert_type', '{alert_type}', 'note', '{note}'), now())"],
                capture_output=True, text=True,
            )
            notes.append(f"{alert_type} ({note})")
        else:
            print(f"slo_check: could not close {alert_type}: {(written.stderr or '').strip()[:200]}",
                  file=sys.stderr)
    return notes

TEXTFILE = "/var/lib/node_exporter/textfile/gds_slo.prom"


def write_metrics(objectives: list[dict]) -> str:
    """Write the objectives to the node_exporter textfile collector, atomically.

    Atomic because node_exporter reads this file on every scrape: a half-written file would export a truncated series
    set, which reads as "objectives disappeared" rather than as a write error.
    """
    import os as _os
    import time as _time

    lines = [
        "# HELP gds_slo_actual Measured value of a service objective.",
        "# TYPE gds_slo_actual gauge",
        "# HELP gds_slo_target Target a service objective is measured against.",
        "# TYPE gds_slo_target gauge",
        "# HELP gds_slo_state One-hot state of a service objective (met, at_risk, breached).",
        "# TYPE gds_slo_state gauge",
        "# HELP gds_slo_measured_timestamp_seconds When the objectives were last measured.",
        "# TYPE gds_slo_measured_timestamp_seconds gauge",
    ]
    counts = {"met": 0, "at_risk": 0, "breached": 0}
    for o in objectives:
        oid = str(o.get("id") or "unknown").replace('"', "")
        status = str(o.get("status") or "unknown").replace('"', "")
        counts[status] = counts.get(status, 0) + 1
        for name, key in (("gds_slo_actual", "actual"), ("gds_slo_target", "target")):
            value = o.get(key)
            # An objective with no measurement must not export a 0, which would read as "measured and failing".
            if value is not None:
                lines.append(f'{name}{{objective="{oid}"}} {float(value)}')
        for state in ("met", "at_risk", "breached"):
            lines.append(f'gds_slo_state{{objective="{oid}",state="{state}"}} {1 if status == state else 0}')
    for state, count in counts.items():
        lines.append(f'gds_slo_state{{objective="__all__",state="{state}"}} {count}')
    lines.append(f"gds_slo_measured_timestamp_seconds {_time.time():.0f}")

    try:
        _os.makedirs(_os.path.dirname(TEXTFILE), exist_ok=True)
        tmp = f"{TEXTFILE}.tmp.{_os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        _os.replace(tmp, TEXTFILE)
        return f"wrote {len(objectives)} objectives to {TEXTFILE}"
    except Exception as exc:  # noqa: BLE001 - a metrics write must never fail the check itself
        return f"could not write metrics: {type(exc).__name__}: {exc}"


def main() -> int:
    _load_env()
    tenant_id = os.environ.get("GDS_TENANT_ID")
    if not tenant_id:
        print("slo_check: GDS_TENANT_ID is not set, so no tenant's objectives can be measured", file=sys.stderr)
        return 2

    from gds_api.slo_api import breach_alerts

    try:
        report = asyncio.run(measure(tenant_id))
    except Exception as exc:  # noqa: BLE001 - the cron log is the only observer
        print(f"slo_check: could not measure the objectives: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    objectives = report.get("objectives") or []
    summary = ", ".join(f"{o.get('id')}={o.get('status')}" for o in objectives)
    print(f"slo_check: {len(objectives)} objectives: {summary}")
    print(f"slo_check: {write_metrics(objectives)}")

    closed = close_recovered(tenant_id, report)
    for note in closed:
        print(f"slo_check: closed {note}")

    alerts = breach_alerts(report)
    if not alerts:
        print("slo_check: no objective is breached, so nothing was raised")
        return 0

    failures = 0
    for alert in alerts:
        result = subprocess.run(
            ["sudo", "-u", "postgres", "/opt/gds-os/apps/api/venv/bin/python", RAISER,
             "--type", alert["type"], "--severity", alert["severity"],
             "--message", alert["message"], "--dedupe-minutes", DEDUPE_MINUTES,
             # The page that shows the measurement, so the alert is one click from the evidence. There is no
             # --dedupe-by-type: the raiser already dedupes by type inside the window.
             "--action-url", "/operations/slo"],
            capture_output=True, text=True,
        )
        output = (result.stdout or "").strip()
        # A refresh is not a raise: the raiser updates the one open alert instead of adding another, and calling that
        # "raised" would report a page that did not happen (the same mislabel as a suppression reported as a raise).
        if result.returncode == 0 and ("suppressed duplicate" in output or "refreshed notification" in output):
            # The raiser returns 0 for a suppression, so reporting "raised" here would claim a page that did not
            # happen - measured 25 Nov 2026, two consecutive runs both printed "raised" while the second was deduped.
            print(f"slo_check: {alert['type']} already open, {output}")
        elif result.returncode == 0:
            print(f"slo_check: raised {alert['type']}: {alert['message']}")
        else:
            failures += 1
            print(f"slo_check: could not raise {alert['type']}: {(result.stderr or result.stdout).strip()[:300]}",
                  file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
