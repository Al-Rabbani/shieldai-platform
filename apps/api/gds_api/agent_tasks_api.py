"""The manual agent work queue: assign a task to an agent, and see what happened to it.

components/settings/AgentTaskAssignModal.jsx wrote through entities.CopilotTask.create and three more
components read the same entity. CopilotTask had no table, so every assignment was discarded and every log
panel said "No tasks recorded for this agent yet" over an operator who had just assigned one.

PREFIX /agent-tasks, NOT /agents/tasks. agents_router owns GET /agents/{name}, and FastAPI matches in
registration order, so a task id or the word "tasks" would be captured by that route and answered as an
agent lookup. A separate prefix cannot be broken by reordering the router list.

WHAT THE CLIENT MAY AND MAY NOT SET. A caller chooses the agent, the task and whether the task may write.
A caller may NOT choose the status: a create always lands as 'pending', so a client cannot post a task
already marked 'completed' and have the fleet report work that never ran. The same reasoning applies to
claimed_by, started_at, completed_at and the outcome fields - they are the worker's to write.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi import status as http_status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.reasoning.prompts import AGENT_REGISTRY
from gds_api.security import CurrentUser, require_permission

router = APIRouter(prefix="/agent-tasks", tags=["agent-tasks"])

TASK_STATUSES = ("pending", "claimed", "running", "completed", "failed", "cancelled")
MAX_LIMIT = 200

# Only these columns travel back to a page. The list is explicit so a column added later is a decision, not
# a leak into every response.
COLUMNS = (
    "id", "agent_id", "task_name", "detail", "explainability", "created_by", "execution_id", "step_number",
    "priority",
    "status", "allow_writes", "claimed_by", "claimed_at", "started_at", "completed_at", "outcome_summary",
    "error", "duration_ms", "created_at", "updated_at",
)

_SELECT = ", ".join(COLUMNS)


def _row(row) -> dict:
    out = {}
    for key, value in row.items():
        if isinstance(value, uuid.UUID):
            out[key] = str(value)
        elif hasattr(value, "isoformat"):
            out[key] = value.isoformat()
        else:
            out[key] = value
    return out


@router.post("", status_code=http_status.HTTP_201_CREATED)
async def assign_task(
    body: dict,
    current_user: CurrentUser = Depends(require_permission("missions:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Assign a task to an agent. Always lands as 'pending'."""
    agent_id = str(body.get("agent_id") or "").strip()
    task_name = str(body.get("task_name") or "").strip()
    if not task_name:
        raise HTTPException(
            http_status.HTTP_400_BAD_REQUEST,
            detail={"reason": "task_name_required", "basis": "A task with no name cannot be reported on."},
        )
    if not agent_id:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": "agent_id_required"})
    if agent_id not in AGENT_REGISTRY:
        raise HTTPException(
            http_status.HTTP_400_BAD_REQUEST,
            detail={
                "reason": "unknown_agent",
                "agent_id": agent_id,
                "basis": "agent_id must be a key in the agent registry, or the task can never be claimed "
                         "by a real agent.",
            },
        )

    try:
        step_number = int(body.get("step_number") or 1)
    except (TypeError, ValueError):
        step_number = 1

    inserted = (
        await db.execute(
            text(
                f"""
                INSERT INTO agent_tasks
                    (tenant_id, agent_id, task_name, detail, explainability, created_by, execution_id,
                     step_number, priority, status, allow_writes)
                VALUES
                    (:tenant_id, :agent_id, :task_name, :detail, :explainability, :created_by,
                     :execution_id, :step_number, :priority, 'pending', :allow_writes)
                RETURNING {_SELECT}
                """
            ),
            {
                "tenant_id": current_user.tenant_id,
                "agent_id": agent_id,
                "task_name": task_name,
                "detail": body.get("detail"),
                "explainability": body.get("explainability"),
                # The creator is the caller, never the body: the run opens a mission attributable to this
                # user, and a caller must not be able to attribute work to someone else.
                "created_by": str(getattr(current_user, "user_id", "") or "") or None,
                "execution_id": body.get("execution_id"),
                "step_number": step_number,
                "priority": int(body.get("priority") or 0),
                # Anything but an explicit true is false. A truthy string from a form post is not consent
                # for an agent to change the estate.
                "allow_writes": body.get("allow_writes") is True,
            },
        )
    ).mappings().one()
    await db.commit()
    return _row(inserted)


@router.get("")
async def list_tasks(
    agent_id: str | None = None,
    status: str | None = None,
    limit: int = 40,
    current_user: CurrentUser = Depends(require_permission("missions:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Newest first, optionally narrowed to one agent and/or one status."""
    clauses = ["tenant_id = :tenant_id"]
    params: dict = {"tenant_id": current_user.tenant_id, "limit": max(1, min(limit, MAX_LIMIT))}
    if agent_id:
        clauses.append("agent_id = :agent_id")
        params["agent_id"] = agent_id
    # Named `status` because that is the column and the name every page sends. FastAPI's status module is
    # imported as http_status in this module so the two do not collide.
    if status:
        if status not in TASK_STATUSES:
            raise HTTPException(
                http_status.HTTP_400_BAD_REQUEST,
                detail={"reason": "unknown_status", "status": status, "allowed": list(TASK_STATUSES)},
            )
        clauses.append("status = :status")
        params["status"] = status

    rows = (
        await db.execute(
            text(
                f"SELECT {_SELECT} FROM agent_tasks WHERE {' AND '.join(clauses)} "
                "ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            params,
        )
    ).mappings().all()
    items = [_row(row) for row in rows]
    return {
        "count": len(items),
        "limit": params["limit"],
        "items": items,
        "basis": "The manual agent work queue, newest first.",
    }


@router.get("/{task_id}")
async def get_task(
    task_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_permission("missions:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    row = (
        await db.execute(
            text(f"SELECT {_SELECT} FROM agent_tasks WHERE id = :id AND tenant_id = :tenant_id"),
            {"id": task_id, "tenant_id": current_user.tenant_id},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, detail={"reason": "task_not_found"})
    return _row(row)
