#!/usr/bin/env python3
"""The consumer for the manual agent work queue (m150).

An operator assigns a task in the UI, it lands in agent_tasks as 'pending', and this script is what makes
it happen. Without it the modal would write a row nothing ever read, which is the same dead control this
queue was built to remove - a task queue with no consumer is theatre.

    claim  ->  run  ->  record

CLAIM. One row, `FOR UPDATE SKIP LOCKED`, ordered by priority then age, so two workers running at the same
time take different tasks instead of both taking the first one. The claim and the status write happen in
one transaction: a crash between them would leave a row marked 'claimed' by a process that no longer
exists, and the next run would skip it forever. A claimed row that never finishes is corrected by
--reap-stale, which is the same lesson the pentest scheduler learned: filtering a stuck row out of the read
hides the lie rather than fixing it.

RUN. Through ReasoningBridge.execute_task, the same governed path every mission uses: it opens a real
mission row (capability_requests.mission_id is an FK), records the tool calls and closes the mission with
an outcome. The agent is offered no mutating tool at all unless the task row says allow_writes, and a task
typed into a modal defaults to false.

HONESTY. If OPENAI_API_KEY is absent the task is marked 'failed' with that reason, not 'completed'. A task
that never ran must never read as a task that found nothing.

Run from cron every 5 minutes:

    */5 * * * * flock -n /opt/gds-os/.agent_task.lock python /opt/gds-os/apps/api/run_agent_task.py

No randomness. No simulation.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from gds_api.db import async_session_factory  # noqa: E402
from gds_api.tenant_binding import bind_tenant  # noqa: E402

WORKER_ID = f"run_agent_task:{os.uname().nodename}:{os.getpid()}"
STALE_AFTER = timedelta(minutes=30)

# FOR UPDATE SKIP LOCKED is the whole point: two workers must not take the same task, and a worker must not
# block on a row another worker already holds.
_CLAIM_SQL = """
WITH next AS (
    SELECT id FROM agent_tasks
     WHERE tenant_id = :tenant AND status = 'pending'
       -- A task that asked for a person must wait for one. This predicate is why m156's requires_approval
       -- column exists: the flag was accepted by the trigger routes and read by nobody, so "requires
       -- approval" meant "runs in five minutes anyway". --approve sets approved_at.
       AND (requires_approval = false OR approved_at IS NOT NULL)
     ORDER BY priority DESC, created_at ASC
     FOR UPDATE SKIP LOCKED
     LIMIT 1
)
UPDATE agent_tasks t
   SET status = 'claimed', claimed_by = :worker, claimed_at = now(), updated_at = now()
  FROM next
 WHERE t.id = next.id
RETURNING t.id, t.agent_id, t.task_name, t.detail, t.allow_writes, t.created_by, t.task_type
"""


async def claim_one(db, tenant: str) -> dict | None:
    row = (await db.execute(text(_CLAIM_SQL), {"tenant": tenant, "worker": WORKER_ID})).mappings().first()
    if row is None:
        await db.commit()
        return None
    # The claim is committed BEFORE the run, deliberately: the row is the proof a worker took it, and a run
    # that takes minutes must not hold a row lock for its whole duration.
    await db.commit()
    return dict(row)


async def mark_running(db, tenant: str, task_id) -> None:
    # Bound here as well as by the caller: a helper that writes must not depend on someone else having bound
    # the session, because under FORCE RLS an unbound UPDATE matches zero rows and commits anyway.
    await bind_tenant(db, tenant)
    await db.execute(
        text(
            "UPDATE agent_tasks SET status = 'running', started_at = now(), updated_at = now() "
            "WHERE id = :id AND tenant_id = :tenant"
        ),
        {"id": task_id, "tenant": tenant},
    )
    await db.commit()


async def finish(db, tenant: str, task_id, *, status: str, summary: str | None, error: str | None,
                 duration_ms: int | None) -> None:
    """Write the outcome. RETURNING is read back so a write that matched no row is an error, not a silent
    success: an update on an unbound or wrong-tenant session affects zero rows and would otherwise be
    reported as done."""
    await bind_tenant(db, tenant)
    result = await db.execute(
        text(
            "UPDATE agent_tasks SET status = :status, outcome_summary = :summary, error = :error, "
            "duration_ms = :duration_ms, completed_at = now(), updated_at = now() "
            "WHERE id = :id AND tenant_id = :tenant RETURNING id"
        ),
        {"id": task_id, "tenant": tenant, "status": status, "summary": summary, "error": error,
         "duration_ms": duration_ms},
    )
    if result.first() is None:
        raise RuntimeError(f"task {task_id} did not update; the session was not bound to the tenant")
    await db.commit()


async def run_one(tenant: uuid.UUID, *, execute: bool) -> int:
    """Claim and run at most one task. Returns 0 when there was nothing to do."""
    tenant_str = str(tenant)
    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        task = await claim_one(db, tenant_str)
        if task is None:
            print("NOTHING_PENDING: no task in the queue for this tenant")
            return 0
        print(f"CLAIMED {task['id']} agent={task['agent_id']} task={task['task_name']!r}")

        if not execute:
            # A dry run must not leave a row claimed by a worker that will never finish it.
            await db.execute(
                text(
                    "UPDATE agent_tasks SET status = 'pending', claimed_by = NULL, claimed_at = NULL, "
                    "updated_at = now() WHERE id = :id AND tenant_id = :tenant"
                ),
                {"id": task["id"], "tenant": tenant_str},
            )
            await db.commit()
            print("DRY_RUN: row returned to pending; nothing was executed")
            return 0

        await mark_running(db, tenant_str, task["id"])

    started = time.monotonic()
    if not os.environ.get("OPENAI_API_KEY"):
        # The loop cannot reason without a model. Recording 'completed' here would be a lie about work
        # nobody did.
        async with async_session_factory() as db:
            await bind_tenant(db, tenant)
            await finish(db, tenant_str, task["id"], status="failed", summary=None,
                         error="llm_key_missing: OPENAI_API_KEY is not set, so the agent never ran",
                         duration_ms=int((time.monotonic() - started) * 1000))
        print("FAILED: OPENAI_API_KEY is not set; the task is marked failed, not completed")
        return 1

    from gds_api.reasoning.bridge import ReasoningBridge

    goal = task["task_name"] if not task.get("detail") else f"{task['task_name']}\n\n{task['detail']}"
    error = None
    summary = None
    success = False
    try:
        bridge = ReasoningBridge()
        result = await bridge.execute_task(
            agent_id=task["agent_id"],
            goal=goal,
            context={"source": "manual_assignment", "task_id": str(task["id"])},
            tenant_id=tenant_str,
            user_id=task.get("created_by") or None,
            allow_writes=bool(task.get("allow_writes")),
        )
        success = bool(result.success)
        summary = result.summary
        if not success:
            error = result.error or "the agent reported the task as unsuccessful"
    except Exception as exc:  # noqa: BLE001 - the outcome must be recorded whatever went wrong
        error = f"{type(exc).__name__}: {exc}"

    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        await finish(db, tenant_str, task["id"], status="completed" if success else "failed",
                     summary=summary, error=error, duration_ms=int((time.monotonic() - started) * 1000))
    print(f"{'COMPLETED' if success else 'FAILED'} {task['id']}")
    return 0 if success else 1


async def approve(tenant: uuid.UUID, task_id: str, *, approved_by: str) -> int:
    """Release a task that asked to wait for a person.

    A held task with no way to release it is not a control, it is a stuck row. This is the release: an
    explicit act by a named operator, recorded on the row it releases.
    """
    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        result = await db.execute(
            text(
                "UPDATE agent_tasks SET approved_at = now(), approved_by = :by, updated_at = now() "
                " WHERE id = :id AND tenant_id = :tenant AND status = 'pending' AND requires_approval "
                "   AND approved_at IS NULL "
                "RETURNING id"
            ),
            {"id": task_id, "tenant": str(tenant), "by": approved_by},
        )
        released = result.mappings().first()
        await db.commit()
    if released is None:
        print(f"NOTHING RELEASED {task_id}: not a pending task of this tenant that is waiting for approval")
        return 1
    print(f"APPROVED {task_id} by {approved_by}")
    return 0


async def reap_stale(tenant: uuid.UUID, *, apply: bool) -> int:
    """A row claimed by a worker that died stays 'claimed' forever and is never picked up again.

    Correcting it is the difference between a queue that recovers and one that quietly loses work. Runs only
    with --apply: a dry run must not write.
    """
    cutoff = datetime.now(timezone.utc) - STALE_AFTER
    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        rows = (
            await db.execute(
                text(
                    "SELECT id, claimed_by, claimed_at FROM agent_tasks "
                    "WHERE tenant_id = :tenant AND status IN ('claimed', 'running') AND claimed_at < :cutoff"
                ),
                {"tenant": str(tenant), "cutoff": cutoff},
            )
        ).mappings().all()
        if not rows:
            print("NO_STALE: nothing claimed and abandoned")
            return 0
        for row in rows:
            print(f"STALE {row['id']} claimed_by={row['claimed_by']} at={row['claimed_at']}")
        if not apply:
            print(f"DRY_RUN: {len(rows)} stale row(s) would be marked failed")
            return 0
        await db.execute(
            text(
                "UPDATE agent_tasks SET status = 'failed', "
                "error = 'abandoned: claimed by a worker that never finished', completed_at = now(), "
                "updated_at = now() "
                "WHERE tenant_id = :tenant AND status IN ('claimed', 'running') AND claimed_at < :cutoff"
            ),
            {"tenant": str(tenant), "cutoff": cutoff},
        )
        await db.commit()
    print(f"REAPED {len(rows)} stale row(s)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true",
                        help="execute the claimed task (default is a dry run that only claims)")
    parser.add_argument("--reap-stale", action="store_true",
                        help="mark tasks abandoned by a dead worker as failed")
    parser.add_argument("--approve", metavar="TASK_ID",
                        help="release a task that asked to wait for a person (sets approved_at)")
    parser.add_argument("--approved-by", default=os.environ.get("GDS_APPROVER", "operator"),
                        help="who released it; recorded on the row")
    parser.add_argument("--tenant", default=os.environ.get("GDS_TENANT_ID"))
    args = parser.parse_args()

    if not args.tenant:
        print("NO_TENANT: GDS_TENANT_ID is not set, so FORCE RLS would hide every row")
        return 2
    tenant = uuid.UUID(args.tenant)

    if args.approve:
        return asyncio.run(approve(tenant, args.approve, approved_by=args.approved_by))
    if args.reap_stale:
        return asyncio.run(reap_stale(tenant, apply=args.apply))
    return asyncio.run(run_one(tenant, execute=args.apply))


if __name__ == "__main__":
    sys.exit(main())
