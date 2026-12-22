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
