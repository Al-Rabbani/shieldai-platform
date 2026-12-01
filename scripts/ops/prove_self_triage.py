#!/opt/gds-os/apps/api/venv/bin/python
"""Prove the engagement triages its own findings, without running any triage command.

Runs ONE step of a real engagement (nmap against the authorised host) through the same
run_engagement the routes use, then reports what the run result says about triage and what the
database says about the findings it attributed to itself.

If the findings move to 'triaged' here, the LOOP did it: this script never calls triage itself.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid

sys.path.insert(0, "/opt/gds-os/apps/api")

from sqlalchemy import text

from gds_api.db import async_session_factory
from gds_api.pentest import pentest_agent
from gds_api.tenant_binding import use_tenant


async def main() -> int:
    tenant = uuid.UUID(os.environ["GDS_TENANT_ID"])
    target = os.environ.get("GDS_TARGET", "app.globaldigitalsecurity.io")
    with use_tenant(tenant):
        async with async_session_factory() as db:
            before = (await db.execute(text(
                "SELECT count(*) FROM findings WHERE tenant_id = :t "
                " AND source LIKE '%pentest%' AND status = 'observed'"), {"t": tenant})).scalar()
            result = await pentest_agent.run_engagement(
                db, tenant_id=tenant, target=target, max_steps=1)
            after = (await db.execute(text(
                "SELECT count(*) FROM findings WHERE tenant_id = :t "
                " AND source LIKE '%pentest%' AND status = 'observed'"), {"t": tenant})).scalar()

    print(json.dumps({
        "run_id": result.get("run_id"),
        "stop_reason": result.get("stop_reason"),
        "findings_created": result.get("findings_created"),
        "triage": result.get("triage"),
        "observed_pentest_before": int(before or 0),
        "observed_pentest_after": int(after or 0),
    }, indent=2, default=str)[:1600])
    moved = int(before or 0) - int(after or 0)
    print(f"VERDICT: the loop moved {moved} finding(s) out of observed with no triage command")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
