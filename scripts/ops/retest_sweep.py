#!/usr/bin/env python3
"""Run the retests that are waiting, for one tenant.

    retest_sweep.py --dry-run          what is waiting, spends nothing
    retest_sweep.py --apply --limit 3  run up to three retests

The tenant must be bound for the whole run: retest_finding commits (it records the scan before the
output is parsed), and bind_tenant is transaction-local, so a single bind is gone by the second
transaction and every FORCE-RLS read after it returns nothing. That is the trap that has now cost this
build three separate debugging cycles.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "apps", "api"))

from gds_api.db import async_session_factory  # noqa: E402
from gds_api.pentest.retest_sweeper import sweep_awaiting_retest  # noqa: E402


def _tenant() -> uuid.UUID:
    raw = os.environ.get("GDS_TENANT_ID") or ""
    if not raw:
        raise SystemExit("GDS_TENANT_ID is not set; refusing to guess which tenant to scan for")
    return uuid.UUID(raw)


async def main() -> int:
    ap = argparse.ArgumentParser(description="Retest findings that are waiting to be shown fixed.")
    ap.add_argument("--apply", action="store_true", help="actually run the retests")
    ap.add_argument("--dry-run", action="store_true", help="list the queue only (default)")
    ap.add_argument("--limit", type=int, default=5, help="maximum findings to retest in one sweep")
    args = ap.parse_args()

    tenant = _tenant()
    async with async_session_factory() as db:
        out = await sweep_awaiting_retest(
            db, tenant_id=tenant, limit=args.limit, dry_run=not args.apply)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
