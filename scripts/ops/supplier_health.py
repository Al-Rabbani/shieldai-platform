#!/usr/bin/env python3
"""Probe every supplier the platform depends on, and record what happened.

"Monitored" is not a column someone fills in. A supplier that has been unreachable for a week and one serving traffic
look the same in a register nobody measures, so this calls each provider's own endpoint and writes a row: status,
latency, reachability, error. History is kept.

A 401, 403 or 404 is a HEALTHY answer: it proves the service answered. Only no response at all, or a 5xx, counts as
down. Stated limitation: this measures reachability of one endpoint, not the provider's full service health, and a
status page can be green while a specific API is degraded.

  python3 supplier_health.py
"""
from __future__ import annotations

import asyncio
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

import asyncpg

TIMEOUT = 12
UA = "gds-os-supplier-health/1.0"


def probe(url: str) -> tuple[int | None, int, bool, str | None]:
    """Any HTTP response means reachable. No response, or a 5xx, means down."""
    started = time.monotonic()
    request = urllib.request.Request(url, headers={"User-Agent": UA}, method="GET")
    context = ssl.create_default_context()
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT, context=context) as response:
            latency = int((time.monotonic() - started) * 1000)
            status = response.status
            return status, latency, status < 500, None
    except urllib.error.HTTPError as exc:
        latency = int((time.monotonic() - started) * 1000)
        # 401/403/404/405 are answers: the provider is there.
        return exc.code, latency, exc.code < 500, None if exc.code < 500 else f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, ssl.SSLError, OSError) as exc:
        latency = int((time.monotonic() - started) * 1000)
        return None, latency, False, f"{type(exc).__name__}: {getattr(exc, 'reason', exc)}"


async def main_async() -> int:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    tenant = os.environ.get("GDS_TENANT_ID", "2ec10dd0-e48e-4043-8c88-5998ba5e23b0")
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT set_config('gds.tenant_id', $1::text, false)", tenant)
        suppliers = await conn.fetch(
            """SELECT id, name, criticality, health_check_url FROM suppliers
                WHERE health_check_url IS NOT NULL AND btrim(health_check_url) <> ''
                ORDER BY name"""
        )
        if not suppliers:
            print("no supplier carries a health-check endpoint, so nothing was probed")
            return 1
        down = 0
        for row in suppliers:
            status, latency, reachable, error = await asyncio.to_thread(probe, row["health_check_url"])
            if not reachable:
                down += 1
            await conn.execute(
                """INSERT INTO supplier_health_probes
                       (tenant_id, supplier_id, supplier_name, url, http_status, latency_ms, reachable, error)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
                tenant, row["id"], row["name"], row["health_check_url"], status, latency, reachable, error,
            )
            state = "ok  " if reachable else "DOWN"
            print(f"  {state} {row['name']:<22} {status if status is not None else '-':>4} {latency:>5}ms "
                  f"{row['criticality']:<9} {error or ''}")
        print(f"probed {len(suppliers)} supplier(s), {down} down")
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async()))
