"""What the Co-Pilot has actually done, and the answers an operator kept.

MEASURED 22 Dec 2026. Two surfaces asked for stores that did not exist:

  components/copilot/SessionHistorySidebar.jsx lists CopilotSession and rendered "No sessions yet." for
  every tenant. The sessions are not missing - every Co-Pilot mission, including every chat turn, is a row
  in `missions` (models.Mission: objective, status, report, conversation_thread_id, created_at). The
  sidebar was reading a second, imaginary register of the same events.

  components/shared/AIResponseModal.jsx saves an answer as CopilotReport and sets the button to "Saved"
  after swallowing the rejection. m155 gives that a table, so the confirmation is now earned.

WHAT IS NOT INVENTED. `channel` is not recorded anywhere, so it is returned as null and the sidebar no
longer draws a channel icon. `total_commands` is a COUNT of the mission's own mission_tasks, which is what
a mission actually did, not a stored counter that can drift from it.
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, get_current_user, require_permission

router = APIRouter(prefix="/copilot", tags=["copilot"])

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
MAX_TITLE = 200
MAX_BODY = 20000


def _tenant(user: CurrentUser) -> str:
    tid = getattr(user, "tenant_id", None)
    if not tid:
        raise HTTPException(403, "Token carries no tenant identity")
    return str(tid)


def _uid(user: CurrentUser) -> str | None:
    uid = getattr(user, "id", None) or getattr(user, "user_id", None)
    return str(uid) if uid else None


def session_row(mission: Any) -> dict[str, Any]:
    """One sidebar entry from one mission row.

    session_id is the mission's conversation thread when the mission came from a chat turn and the mission
    id otherwise, because that is the identifier a person recognises across turns. Both are real values;
    nothing is derived from a timestamp.
    """
    thread = mission.get("conversation_thread_id")
    mission_id = mission.get("id")
    return {
        "id": str(mission_id),
        "session_id": str(thread or mission_id),
        "objective": mission.get("objective"),
        "status": mission.get("status"),
        # Not recorded by the platform. Reported as absent rather than defaulted to "web_ui", which would
        # claim a channel no code writes.
        "channel": None,
        "total_commands": int(mission.get("task_count") or 0),
        "created_date": mission.get("created_at").isoformat() if mission.get("created_at") else None,
        "completed_date": mission.get("completed_at").isoformat() if mission.get("completed_at") else None,
        "mission_type": mission.get("mission_type"),
        "has_report": bool(mission.get("report")),
    }


@router.get("/sessions")
async def list_sessions(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """The tenant's missions, newest first, with the task count each one really ran.

    The LEFT JOIN keeps a mission with no tasks visible: a mission that failed before planning is a session
    that happened, and hiding it would make the history look tidier than the record.
    """
    if not isinstance(limit, int):
        limit = DEFAULT_LIMIT
    rows = (
        await db.execute(
            text(
                """
                SELECT m.id, m.objective, m.status, m.report, m.mission_type, m.created_at, m.completed_at,
                       m.conversation_thread_id, count(t.id) AS task_count
                  FROM missions m
                  LEFT JOIN mission_tasks t ON t.mission_id = m.id AND t.tenant_id = m.tenant_id
                 WHERE m.tenant_id = CAST(:tenant AS uuid)
                 GROUP BY m.id
                 ORDER BY m.created_at DESC
                 LIMIT :limit
                """
            ),
            {"tenant": _tenant(current_user), "limit": limit},
        )
    ).mappings().all()
    return [session_row(dict(row)) for row in rows]


@router.get("/reports")
async def list_reports(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    if not isinstance(limit, int):
        limit = DEFAULT_LIMIT
    rows = (
        await db.execute(
            text(
                """
                SELECT id, report_type, title, audience, executive_summary, status, created_at
                  FROM copilot_reports
                 WHERE tenant_id = CAST(:tenant AS uuid)
                 ORDER BY created_at DESC
                 LIMIT :limit
                """
            ),
            {"tenant": _tenant(current_user), "limit": limit},
        )
    ).mappings().all()
    return [
        {
            "id": str(row["id"]),
            "report_type": row["report_type"],
            "title": row["title"],
            "audience": row["audience"],
            "executive_summary": row["executive_summary"],
            "status": row["status"],
            "created_date": row["created_at"].isoformat() if row["created_at"] else None,
        }
        for row in rows
    ]


@router.post("/reports", status_code=status.HTTP_201_CREATED)
async def create_report(
    body: dict = Body(...),
    current_user: CurrentUser = Depends(require_permission("findings:read")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Save an answer the operator asked to keep.

    A blank title or body is refused with a reason rather than stored: an empty saved report is a row that
    says a document exists. The author is the caller, never a field the browser sends.
    """
    title = str(body.get("title") or "").strip()
    text_body = str(body.get("executive_summary") or body.get("content") or "").strip()
    if not title:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail={"reason": "title_required"})
    if not text_body:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail={"reason": "report_body_required"})
    row = (
        await db.execute(
            text(
                """
                INSERT INTO copilot_reports
                    (tenant_id, report_type, title, audience, executive_summary, status, created_by)
                VALUES (CAST(:tenant AS uuid), :report_type, :title, :audience, :body, 'ready',
                        CAST(:created_by AS uuid))
                RETURNING id, report_type, title, audience, executive_summary, status, created_at
                """
            ),
            {
                "tenant": _tenant(current_user),
                "report_type": str(body.get("report_type") or "soc_summary")[:60],
                "title": title[:MAX_TITLE],
                "audience": str(body.get("audience") or "security_team")[:60],
                "body": text_body[:MAX_BODY],
                "created_by": _uid(current_user),
            },
        )
    ).mappings().first()
    await db.commit()
    return {
        "id": str(row["id"]),
        "report_type": row["report_type"],
        "title": row["title"],
        "audience": row["audience"],
        "executive_summary": row["executive_summary"],
        "status": row["status"],
        "created_date": row["created_at"].isoformat() if row["created_at"] else None,
    }


# --- the agent audit trail -----------------------------------------------------------------------------------

# A task's lifecycle, not a second table of the same facts. agent_tasks (m150) already records who asked
# (created_by), when it was claimed, started and finished, and what came back (outcome_summary / error).
# components/settings/AgentLogsDrawer.jsx asks for CopilotAuditLog, which has no table, so every agent read
# "No audit events recorded for this agent yet" while its tasks carried exactly that history.
#
# The modal that assigns a task used to write a separate audit row and throw the result away, inventing
# risk_level "low" and policy_verdict "pass" - two values nothing had assessed. This view reports only what
# the row holds and returns null for a risk level, because no risk was classified.
# The order a task moves through, used ONLY to break a tie when two transitions carry the same timestamp -
# which a fast worker really produces (claimed and started inside the same millisecond). Without it the sort
# is stable but arbitrary, and the list could show "started" above "completed" for one instant.
EVENT_RANK = {"agent_assigned": 0, "agent_task_claimed": 1, "agent_task_started": 2, "agent_task_completed": 3,
              "agent_task_failed": 3}

EVENT_STAGE = {
    "agent_assigned": "task_assignment",
    "agent_task_claimed": "dispatch",
    "agent_task_started": "execution",
    "agent_task_completed": "execution",
    "agent_task_failed": "execution",
}


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


def audit_events(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One event per recorded transition, newest first.

    A task that is still pending produces exactly one event (it was assigned). A finished task produces three
    or four. The id is task id plus the transition, so React keys are stable across polls and two transitions
    on the same task can never collide.
    """
    ranked: list[tuple[tuple[str, int], dict[str, Any]]] = []

    def add(event: dict[str, Any]) -> None:
        ranked.append(((event["created_date"] or "", EVENT_RANK.get(event["event_type"], 0)), event))

    for task in tasks:
        task_id = str(task.get("id"))
        name = task.get("task_name") or "(unnamed task)"
        agent = task.get("agent_id") or "unknown agent"
        status = task.get("status") or "pending"

        if task.get("created_at"):
            asked_by = task.get("created_by") or "an unidentified caller"
            add(
                {
                    "id": f"{task_id}:assigned",
                    "event_type": "agent_assigned",
                    "pipeline_stage": EVENT_STAGE["agent_assigned"],
                    "action_summary": f'Task "{name}" assigned to {agent} by {asked_by}',
                    "created_date": _iso(task.get("created_at")),
                    "risk_level": None,
                    "status": status,
                }
            )
        if task.get("claimed_at"):
            add(
                {
                    "id": f"{task_id}:claimed",
                    "event_type": "agent_task_claimed",
                    "pipeline_stage": EVENT_STAGE["agent_task_claimed"],
                    "action_summary": f'Task "{name}" claimed by {task.get("claimed_by") or "a worker"}',
                    "created_date": _iso(task.get("claimed_at")),
                    "risk_level": None,
                    "status": status,
                }
            )
        if task.get("started_at"):
            add(
                {
                    "id": f"{task_id}:started",
                    "event_type": "agent_task_started",
                    "pipeline_stage": EVENT_STAGE["agent_task_started"],
                    "action_summary": f'Task "{name}" started',
                    "created_date": _iso(task.get("started_at")),
                    "risk_level": None,
                    "status": status,
                }
            )
        if task.get("completed_at"):
            failed = status in ("failed", "error") or bool(task.get("error"))
            detail = task.get("error") or task.get("outcome_summary")
            add(
                {
                    "id": f"{task_id}:finished",
                    "event_type": "agent_task_failed" if failed else "agent_task_completed",
                    "pipeline_stage": EVENT_STAGE["agent_task_failed" if failed else "agent_task_completed"],
                    "action_summary": f'Task "{name}" {("failed: " + str(detail)) if failed and detail else ("completed" + (": " + str(detail) if detail else ""))}',
                    "created_date": _iso(task.get("completed_at")),
                    "risk_level": None,
                    "status": status,
                }
            )
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [event for _, event in ranked]


@router.get("/audit-logs")
async def list_audit_logs(
    actor_id: str | None = Query(None, max_length=200),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """The recorded lifecycle of this tenant's agent tasks, optionally for one agent.

    The limit applies to TASKS read, and the event list can therefore be longer than the limit: truncating
    the event list instead would drop a task's later transitions and show a finished task as merely assigned.
    """
    if not isinstance(limit, int):
        limit = DEFAULT_LIMIT
    params: dict[str, Any] = {"tenant": _tenant(current_user), "limit": limit}
    predicate = ""
    if actor_id:
        predicate = " AND agent_id = :agent_id"
        params["agent_id"] = actor_id
    rows = (
        await db.execute(
            text(
                """
                SELECT id, agent_id, task_name, created_by, status, claimed_by, claimed_at,
                       started_at, completed_at, outcome_summary, error, created_at
                  FROM agent_tasks
                 WHERE tenant_id = CAST(:tenant AS uuid)"""
                + predicate
                + """
                 ORDER BY created_at DESC
                 LIMIT :limit
                """
            ),
            params,
        )
    ).mappings().all()
    return audit_events([dict(row) for row in rows])
