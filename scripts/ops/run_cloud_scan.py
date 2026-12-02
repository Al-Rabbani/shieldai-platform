#!/opt/gds-os/apps/api/venv/bin/python
"""Refresh cloud truth: discover the estate, then evaluate posture against it.

WHY THIS EXISTS: cloud discovery and posture evaluation were reachable only when something asked for
them, and nothing scheduled them. The AWS estate was last discovered 25 Nov and posture last evaluated
19 Nov, so every cloud number on the platform was a snapshot that quietly aged. Worse, the three real
misconfigurations that evaluation found (CloudTrail logging, the Config recorder and GuardDuty all
absent) sit in the legacy findings table with status 'observed', which nothing counts as open, so the
cloud domain read clean while holding three genuine findings.

Order matters: posture reads the inventory, so evaluating against a stale estate measures the past.
Discovery is synchronous here (it returns a completed job), so the sequence is honest rather than
hopeful.

TRAP: bind_tenant sets gds.tenant_id transaction-locally, so every commit drops the binding and the
next read returns zero rows under FORCE RLS. Re-bind after each commit instead of trusting the bind.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid

from sqlalchemy import text

sys.path.insert(0, "/opt/gds-os/apps/api")

from gds_api.cloud.discovery import start_discovery
from gds_api.cloud.posture.evaluation_runner import evaluate_cloud_posture
from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

PROVIDER = (os.environ.get("GDS_CLOUD_PROVIDER") or "aws").strip().lower()


async def main() -> int:
    tenant = uuid.UUID(os.environ["GDS_TENANT_ID"])
    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        env = (await db.execute(text(
            "SELECT id FROM cloud_environments WHERE provider = :p LIMIT 1"), {"p": PROVIDER})).scalar()
        if env is None:
            print(f"NO_ENVIRONMENT: no {PROVIDER} environment is registered, so there is nothing to scan")
            return 2
        user = (await db.execute(text(
            "SELECT id FROM users WHERE lower(email) = lower(:e) LIMIT 1"),
            {"e": os.environ.get("GDS_OWNER_EMAIL", "president@globaldigitalstreams.com")})).scalar()

        job = await start_discovery(db, tenant_id=tenant, user_id=user, environment_id=env)
        job_id = job.id
        await db.commit()

        # the bind died with that commit
        await bind_tenant(db, tenant)
        row = (await db.execute(text(
            "SELECT status, assets_discovered, assets_updated, assets_marked_absent "
            "FROM cloud_discovery_jobs WHERE id = :i"), {"i": job_id})).mappings().first()
        print("discovery: status=%s assets=%s updated=%s absent=%s" % (
            row["status"], row["assets_discovered"], row["assets_updated"], row["assets_marked_absent"]))
        if row["status"] != "completed":
            print("DISCOVERY_NOT_COMPLETE: posture will not be evaluated against an unfinished estate")
            return 3

    # An evaluation with no attributable initiator is refused (UNKNOWN_INITIATOR), which is correct:
    # posture runs are governance records. The scheduled run is attributed to the owner.
    result = await evaluate_cloud_posture({
        "tenant_id": str(tenant), "provider": PROVIDER,
        "initiated_by_user_id": str(user) if user else None})
    print("posture:", {k: result.get(k) for k in
                       ("success", "assets_considered", "failed", "findings_created",
                        "findings_updated", "findings_resolved", "code", "detail")
                       if k in result})

    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        open_cloud = (await db.execute(text(
            "SELECT count(*) FROM findings WHERE source = 'cspm' AND status = 'observed'"))).scalar()
        by_sev = (await db.execute(text(
            "SELECT COALESCE(severity,'-') || '=' || count(*) FROM findings "
            "WHERE source = 'cspm' AND status = 'observed' GROUP BY severity ORDER BY 1"))).scalars().all()
    print("cloud findings held (source=cspm, status=observed):", open_cloud, " ".join(by_sev))

    # Record that this ran. The evaluation above is the work; without this line the schedule it belongs to stays
    # frozen and the freshness objective reports a silent scanner over a scan that completed.
    try:
        from gds_api.scan_schedules import stamp_schedule

        async with async_session_factory() as db:
            await bind_tenant(db, tenant)
            row = (await db.execute(text(
                "SELECT name, interval_minutes FROM scan_schedules"
                " WHERE monitor_type = 'cloud_posture' ORDER BY created_at LIMIT 1"))).first()
            if row is None:
                print("WARN no cloud_posture schedule row to stamp")
            else:
                await stamp_schedule(
                    db, str(tenant), row.name, "cloud_posture", row.interval_minutes,
                    findings=result.get("findings_created") or 0,
                    error=None if result.get("success") else "posture evaluation reported failure",
                )
                await db.commit()
                print("schedule: stamped", row.name)
    except Exception as exc:  # noqa: BLE001 - the scan result matters more than the bookkeeping
        print("WARN could not record schedule: %s" % exc)

    return 0 if result.get("success") else 4


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
