#!/opt/gds-os/apps/api/venv/bin/python
"""Prove the concurrency ceiling holds when callers arrive TOGETHER.

The ceiling is the one limit that can only fail under concurrency, so a single sequential run proves
nothing: it never puts two claims in flight at once. This drives N callers at the same authorisation
simultaneously, twice - once through the naive count-then-insert that the executor used to do, and
once through the atomic claim it does now - and reports how many slots each let through against a
limit of 1.

The naive path is expected to EXCEED the limit. That is the point of running it: if it also held at
1, the lock would be unnecessary and this script would be telling me the wrong story.

Usage:
    GDS_TENANT_ID=<uuid> prove_scan_concurrency.py [--callers 4]
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid

sys.path.insert(0, "/opt/gds-os/apps/api")

from sqlalchemy import text

from gds_api.db import async_session_factory
from gds_api.pentest import tool_executor as te
from gds_api.tenant_binding import bind_tenant, use_tenant

LIMIT = 1


async def _auth_id(tenant: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    # pentest_authorizations is FORCE RLS: without the tenant bound this returns NOTHING and reads
    # as "no authorisation exists", which is the trap that has cost this build a cycle before.
    async with async_session_factory() as db:
        row = (
            await db.execute(
                text(
                    "SELECT id, tenant_id FROM pentest_authorizations "
                    "WHERE status = 'active' ORDER BY authorized_until DESC LIMIT 1"
                )
            )
        ).first()
    if row is None:
        raise SystemExit("no active pentest_authorizations row to test against")
    return row[0], row[1]


async def _cleanup(tenant_id: uuid.UUID, auth_id: uuid.UUID) -> None:
    async with async_session_factory() as db:
        # WITHOUT THIS THE DELETE MATCHES NOTHING AND STILL COMMITS. pentest_task_reservations is
        # FORCE ROW LEVEL SECURITY, so an unbound session sees no rows to remove; the proof's planted
        # prove:// reservations would survive every run and keep counting as in-flight against
        # GDS_MAX_CONCURRENT, eating real engagement slots. Found by reading the file, not by a test.
        await bind_tenant(db, tenant_id)
        await db.execute(
            text(
                "DELETE FROM pentest_task_reservations "
                "WHERE tenant_id = :t AND authorization_id = :a AND target LIKE 'prove://%'"
            ),
            {"t": tenant_id, "a": auth_id},
        )
        await db.commit()


async def _atomic_claim(tenant_id: uuid.UUID, auth_id: uuid.UUID, tag: str) -> bool:
    async with async_session_factory() as db:
        got = await te.reserve_slot(
            db, tenant_id=tenant_id, authorization_id=auth_id, target=f"prove://{tag}",
            technique="port_scan", tool="nmap", hold_seconds=30, limit=LIMIT)
        return got is not None


async def _naive_claim(tenant_id: uuid.UUID, auth_id: uuid.UUID, tag: str) -> bool:
    """What the executor did before: count, decide, then insert, with nothing between them."""
    async with async_session_factory() as db:
        in_flight = await te.active_reservations(db, tenant_id=tenant_id, authorization_id=auth_id)
        if in_flight >= LIMIT:
            return False
        await te.reserve_slot(
            db, tenant_id=tenant_id, authorization_id=auth_id, target=f"prove://{tag}",
            technique="port_scan", tool="nmap", hold_seconds=30, limit=None)
        return True


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--callers", type=int, default=4)
    args = parser.parse_args()

    tenant_env = uuid.UUID(os.environ["GDS_TENANT_ID"])
    with use_tenant(tenant_env):
        auth_id, tenant_id = await _auth_id(tenant_env)
    assert tenant_id == tenant_env, f"authorisation belongs to {tenant_id}, not {tenant_env}"
    print(f"authorisation {auth_id} (tenant {tenant_id}), limit {LIMIT}, "
          f"{args.callers} callers arriving together")

    with use_tenant(tenant_id):
        await _cleanup(tenant_id, auth_id)
        naive = await asyncio.gather(*[
            _naive_claim(tenant_id, auth_id, f"naive{i}") for i in range(args.callers)])
        await _cleanup(tenant_id, auth_id)
        atomic = await asyncio.gather(*[
            _atomic_claim(tenant_id, auth_id, f"atomic{i}") for i in range(args.callers)])
        await _cleanup(tenant_id, auth_id)

    naive_granted = sum(1 for ok in naive if ok)
    atomic_granted = sum(1 for ok in atomic if ok)
    print(f"  naive count-then-insert : {naive_granted} of {args.callers} granted "
          f"({'EXCEEDED the limit' if naive_granted > LIMIT else 'held'})")
    print(f"  atomic claim            : {atomic_granted} of {args.callers} granted "
          f"({'held' if atomic_granted == LIMIT else 'FAILED to hold'})")
    ok = atomic_granted == LIMIT
    print(f"VERDICT: {'the ceiling holds under concurrency' if ok else 'THE CEILING DOES NOT HOLD'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
