#!/usr/bin/env python3
"""Compose the pentest findings into exposure paths.

    correlate_attack_paths.py              # read and compose, write nothing
    correlate_attack_paths.py --apply      # record the paths

A path is a chain of real findings on one host, in the order an attacker meets them. It is not a claim that
the chain was exploited.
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
from gds_api.pentest.attack_paths import correlate  # noqa: E402
from gds_api.tenant_binding import use_tenant  # noqa: E402


async def main() -> int:
    ap = argparse.ArgumentParser(description="Compose pentest findings into exposure paths.")
    ap.add_argument("--apply", action="store_true", help="record the paths")
    ap.add_argument("--host", help="restrict to one host")
    args = ap.parse_args()

    raw = os.environ.get("GDS_TENANT_ID") or ""
    if not raw:
        raise SystemExit("GDS_TENANT_ID is not set; refusing to guess which tenant to correlate for")
    tenant = uuid.UUID(raw)

    with use_tenant(str(tenant)):
        async with async_session_factory() as db:
            out = await correlate(db, tenant_id=tenant, host=args.host, apply=args.apply)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
