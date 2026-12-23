"""The action-trigger queue, backed by the table that has a consumer.

agentic/action_triggers.py was written against `AgentTaskQueue`, a Redis queue whose only reader is
`AgentExecutionLoop.start()`. Nothing calls that: not the API lifespan, not a cron entry, not a supervisor or
systemd unit in this repository. So every trigger endpoint answered `{"status": "queued"}` and put the task
somewhere nothing would ever look. m150's own header calls that "theatre"; this module is the same queue the
platform actually drains, in apps/api/run_agent_task.py, on cron every 5 minutes.

Same interface as the Redis queue it replaces, so the ~50 routes that call `enqueue(...)` did not change.
What differs is the answer: `pending` here means a worker will claim it, not that a value was written.

TWO THINGS THIS DELIBERATELY DOES NOT DO:

1. It does not set `allow_writes`. The column defaults false and the worker offers the agent no mutating tool
   while it is false, so a remediation request from a button plans and reports; it does not change the estate
   because someone clicked. Granting write is a second, deliberate act on the row.
2. It does not approve its own approval. A caller that asks for `requires_approval` gets a row the worker will
   skip until `approved_at` is set, which is what asking for approval has to mean if the flag is to mean
   anything.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text

from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant


class PostgresTaskQueue:
    """Writes trigger tasks into agent_tasks (m150 + m156), the queue run_agent_task.py claims from."""

    #: Kept for interface parity with the Redis queue; this queue has no Redis key prefix.
    TASK_PREFIX = "agent_task"

    async def enqueue(
        self,
        task_name: str,
        task_type: str,
        payload: dict[str, Any],
        agent_id: str | None = None,
        priority: Any = 0,
        correlation_id: str | None = None,
        tenant_id: str | None = None,
        requires_approval: bool = False,
    ) -> dict[str, Any]:
        """Enqueue one task. Returns the row's id and its real status, which is `pending`."""
        if not tenant_id:
            # A task with no tenant cannot be claimed by the worker (every read is tenant-predicated under
            # FORCE RLS), so writing one would be the theatre this module exists to end.
            raise ValueError("enqueue requires a tenant_id; a tenantless task can never be claimed")

        task_id = uuid.uuid4()
        detail = payload.get("detail") if isinstance(payload, dict) else None
        if detail is None and isinstance(payload, dict) and payload:
            # The worker builds the goal from task_name + detail. A payload the route already assembled is
            # what it should see, so it becomes the detail rather than being dropped.
            detail = json.dumps(payload, sort_keys=True, default=str)
        try:
            priority_value = int(getattr(priority, "value", priority) or 0)
        except (TypeError, ValueError):
            priority_value = 0

        async with async_session_factory() as db:
            await bind_tenant(db, tenant_id)
            await db.execute(
                text(
                    "INSERT INTO agent_tasks "
                    "(id, tenant_id, agent_id, task_name, detail, created_by, priority, status, "
                    " task_type, correlation_id, payload, requires_approval) "
                    "VALUES (:id, :tenant, :agent, :name, :detail, :created_by, :priority, 'pending', "
                    "        :task_type, :correlation, CAST(:payload AS jsonb), :requires_approval)"
                ),
                {
                    "id": str(task_id),
                    "tenant": tenant_id,
                    "agent": agent_id or "unassigned",
                    "name": task_name,
                    "detail": detail,
                    "created_by": (payload or {}).get("triggered_by") if isinstance(payload, dict) else None,
                    "priority": priority_value,
                    "task_type": task_type,
                    "correlation": correlation_id,
                    "payload": json.dumps(payload or {}, sort_keys=True, default=str),
                    "requires_approval": bool(requires_approval),
                },
            )
            await db.commit()

        return {"task_id": str(task_id), "status": "pending", "task_name": task_name}
