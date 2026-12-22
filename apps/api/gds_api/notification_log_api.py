"""What was actually dispatched, read from the record the comms layer already writes.

MEASURED 22 Dec 2026. pages/dashboards/AlertsNotificationsPage.jsx lists NotificationDispatch and showed
"Notifications Dispatched: 0" with "No notifications dispatched" underneath, for every tenant. The dispatches
are not missing: threat_notifications (m117) is written whenever a threat decision is taken, and it carries
the decision (notify / not_notify), its reason, the channel, the provider message id, whether delivery
succeeded and when. It is a decision log first and a delivery log second, which is exactly what a security
operator needs to see: what was decided, and whether it went out.

WHAT IS NOT INVENTED. `status` is DERIVED from delivery_success and never guessed: a notify decision with a
null delivery_success is "pending" (the send was attempted or is about to be, nothing confirmed it), a
not_notify decision is "suppressed" (the platform decided not to send), true is "delivered", false is
"failed". `sent_at` is delivered_at, and falls back to decided_at only so a row can be ordered; the page
prints the field as the time of the event it describes.

THE RECIPIENT FIELD IS A LIST. affected_recipients is jsonb, and the page renders one string, so it is
summarised as a count plus the first address rather than joined into something that looks like a single
recipient.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, get_current_user

router = APIRouter(prefix="/notifications", tags=["notification-log"])

DEFAULT_LIMIT = 20
MAX_LIMIT = 200


def _tenant(user: CurrentUser) -> str:
    tid = getattr(user, "tenant_id", None)
    if not tid:
        from fastapi import HTTPException

        raise HTTPException(403, "Token carries no tenant identity")
    return str(tid)


def dispatch_status(decision: str | None, delivery_success: bool | None) -> str:
    """The one place a status is decided, so the page and any test agree on what each state means."""
    if decision == "not_notify":
        return "suppressed"
    if delivery_success is True:
        return "delivered"
    if delivery_success is False:
        return "failed"
    return "pending"


def recipient_summary(raw: Any) -> str | None:
    """One readable line for a jsonb list of recipients, or None when the list is empty.

    Returning None rather than "" lets the page omit the line instead of printing "To: " with nothing after it.
    """
    if raw is None:
        return None
    recipients = raw
    if isinstance(raw, str):
        try:
            recipients = json.loads(raw)
        except (ValueError, TypeError):
            return raw or None
    if isinstance(recipients, dict):
        recipients = list(recipients.values())
    if not isinstance(recipients, list) or not recipients:
        return None
    shown = [str(item) for item in recipients if item]
    if not shown:
        return None
    if len(shown) == 1:
        return shown[0]
    return f"{shown[0]} +{len(shown) - 1} more"


def dispatch_row(row: dict[str, Any]) -> dict[str, Any]:
    decision = row.get("decision")
    return {
        "id": str(row.get("id")),
        "subject": row.get("threat_title"),
        "message": row.get("decision_reason"),
        "recipient": recipient_summary(row.get("affected_recipients")),
        "channel": row.get("channel"),
        "severity": row.get("severity"),
        "decision": decision,
        "decision_reason": row.get("decision_reason"),
        "status": dispatch_status(decision, row.get("delivery_success")),
        "delivery_success": row.get("delivery_success"),
        "sent_at": (row.get("delivered_at") or row.get("decided_at")).isoformat()
        if (row.get("delivered_at") or row.get("decided_at"))
        else None,
        "decided_at": row["decided_at"].isoformat() if row.get("decided_at") else None,
        "threat_ref": row.get("threat_ref"),
    }


@router.get("/dispatches")
async def list_dispatches(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """The tenant's notification decisions, newest decision first."""
    if not isinstance(limit, int):
        limit = DEFAULT_LIMIT
    rows = (
        await db.execute(
            text(
                """
                SELECT id, threat_ref, threat_title, severity, affected_recipients, decision,
                       decision_reason, channel, provider_message_id, delivery_success, delivered_at, decided_at
                  FROM threat_notifications
                 WHERE tenant_id = CAST(:tenant AS uuid)
                 ORDER BY decided_at DESC
                 LIMIT :limit
                """
            ),
            {"tenant": _tenant(current_user), "limit": limit},
        )
    ).mappings().all()
    return [dispatch_row(dict(row)) for row in rows]
