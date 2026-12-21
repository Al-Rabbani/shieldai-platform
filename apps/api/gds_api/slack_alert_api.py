"""The Slack alert filter the settings card reads and writes.

components/settings/SlackAlertSettingsCard.jsx calls SlackAlertSetting.list("-updated_date", 1), then
.update(id, payload) or .create({..., updated_by}). That entity had no table, so the card showed its
defaults and saved nothing while telling the operator "new alerts use it immediately". The second half of
that promise is delivered by alerts/slack_gate.py, which fire_alert, check_alerts.py and the posture
capture now consult before delivering.

ONE ROW PER TENANT, so a create is an UPSERT: two browsers must not produce two filters, because the
dispatcher would then apply one of them by an ordering nobody chose.

THE BODY MAY SET THE FILTER ONLY. updated_by is overwritten with the caller and tenant_id comes from the
session. A webhook URL is deliberately not a field here: it is a credential that can post into a customer's
workspace and it stays in the environment.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi import status as http_status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.alerts.slack_gate import MIN_SEVERITIES
from gds_api.db import get_db
from gds_api.security import CurrentUser, require_permission

router = APIRouter(prefix="/slack-alert-settings", tags=["alerts"])

COLUMNS = (
    "id", "is_enabled", "min_severity", "notify_findings", "notify_incidents", "notify_risk_limits",
    "updated_by", "created_at", "updated_at",
)
_SELECT = ", ".join(COLUMNS)
_BOOLEAN_FIELDS = ("is_enabled", "notify_findings", "notify_incidents", "notify_risk_limits")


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


def _payload(body: dict) -> dict:
    values: dict = {}
    for field in _BOOLEAN_FIELDS:
        if field in body:
            if not isinstance(body[field], bool):
                raise HTTPException(http_status.HTTP_400_BAD_REQUEST,
                                    detail={"reason": f"{field}_must_be_boolean", "value": body[field]})
            values[field] = body[field]
    if "min_severity" in body and body["min_severity"] is not None:
        severity = str(body["min_severity"]).strip().lower()
        if severity not in MIN_SEVERITIES:
            raise HTTPException(
                http_status.HTTP_400_BAD_REQUEST,
                detail={"reason": "unknown_min_severity", "value": severity, "allowed": list(MIN_SEVERITIES)},
            )
        values["min_severity"] = severity
    return values


@router.get("")
async def read_settings(
    current_user: CurrentUser = Depends(require_permission("findings:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The card's list() shape. An empty list means no filter is configured, and the gate then delivers
    every alert rather than applying a threshold nobody chose."""
    rows = (
        await db.execute(
            text(f"SELECT {_SELECT} FROM slack_alert_settings WHERE tenant_id = :tenant"),
            {"tenant": current_user.tenant_id},
        )
    ).mappings().all()
    return {
        "count": len(rows),
        "items": [_row(row) for row in rows],
        "basis": "One Slack alert filter per tenant. Read by the delivery gate before an alert reaches Slack.",
    }


@router.post("", status_code=http_status.HTTP_201_CREATED)
async def upsert_settings(
    body: dict,
    current_user: CurrentUser = Depends(require_permission("settings:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    values = _payload(body)
    if not values:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": "no_settable_fields"})
    assignments = ", ".join(f"{field} = EXCLUDED.{field}" for field in values)
    columns = ", ".join(values)
    placeholders = ", ".join(f":{field}" for field in values)
    row = (
        await db.execute(
            text(
                f"""
                INSERT INTO slack_alert_settings (tenant_id, updated_by, {columns})
                VALUES (:tenant, :updated_by, {placeholders})
                ON CONFLICT ON CONSTRAINT slack_alert_settings_one_per_tenant DO UPDATE SET
                    {assignments}, updated_by = EXCLUDED.updated_by, updated_at = now()
                RETURNING {_SELECT}
                """
            ),
            {**values, "tenant": current_user.tenant_id, "updated_by": _actor(current_user)},
        )
    ).mappings().one()
    await db.commit()
    return _row(row)


@router.patch("/{settings_id}")
async def update_settings(
    settings_id: uuid.UUID,
    body: dict,
    current_user: CurrentUser = Depends(require_permission("settings:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The card's update(id, payload) path. Another tenant's id reads as 404, not 403: a caller must not be
    able to learn that a filter exists elsewhere."""
    values = _payload(body)
    if not values:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": "no_settable_fields"})
    assignments = ", ".join(f"{field} = :{field}" for field in values)
    row = (
        await db.execute(
            text(
                f"UPDATE slack_alert_settings SET {assignments}, updated_by = :updated_by, updated_at = now() "
                f"WHERE id = :id AND tenant_id = :tenant RETURNING {_SELECT}"
            ),
            {**values, "id": settings_id, "tenant": current_user.tenant_id, "updated_by": _actor(current_user)},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, detail={"reason": "settings_not_found"})
    await db.commit()
    return _row(row)


def _actor(current_user) -> str:
    return str(getattr(current_user, "email", "") or getattr(current_user, "user_id", "") or "")
