#!/usr/bin/env python3
"""Generate an engagement report from what the run measured.

    generate_engagement_report.py --run <run-uuid>            # render and print, store nothing
    generate_engagement_report.py --run <run-uuid> --apply    # store it (hashed)
    generate_engagement_report.py --latest --apply            # the most recent completed run
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "apps", "api"))

from sqlalchemy import text  # noqa: E402

from gds_api.db import async_session_factory  # noqa: E402
from gds_api.pentest import report as report_mod  # noqa: E402
from gds_api.tenant_binding import use_tenant  # noqa: E402


async def main() -> int:
    ap = argparse.ArgumentParser(description="Render an engagement report from measured rows.")
    ap.add_argument("--run", help="pentest_agent_runs id")
    ap.add_argument("--latest", action="store_true", help="use the most recent completed run")
    ap.add_argument("--apply", action="store_true", help="store the report")
    ap.add_argument("--json", action="store_true", help="print the structured report instead of the body")
    args = ap.parse_args()

    raw = os.environ.get("GDS_TENANT_ID") or ""
    if not raw:
        raise SystemExit("GDS_TENANT_ID is not set; refusing to guess which tenant to report for")
    tenant = uuid.UUID(raw)

    with use_tenant(str(tenant)):
        async with async_session_factory() as db:
            run_id = args.run
            if not run_id:
                if not args.latest:
                    raise SystemExit("give --run <uuid> or --latest")
                run_id = (await db.execute(text("""
                    SELECT id::text FROM pentest_agent_runs
                     WHERE tenant_id = :t AND status IN ('completed', 'stopped_budget')
                     ORDER BY started_at DESC LIMIT 1
                """), {"t": tenant})).scalar()
                if not run_id:
                    raise SystemExit("no completed run to report on")
            built = await report_mod.build(db, tenant_id=tenant, run_id=run_id)
            if args.apply:
                digest = await report_mod.store(db, tenant_id=tenant, report=built)

    if args.json:
        print(json.dumps({k: v for k, v in built.items() if k != "body"}, indent=2, default=str))
    else:
        print(built["body"])
    if args.apply:
        print(f"\n[stored] sha256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
