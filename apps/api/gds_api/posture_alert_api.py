"""The posture-drop alert settings the settings card reads and writes.

components/settings/PostureDropAlertCard.jsx calls PostureAlertConfig.list("-updated_date", 1), then
.update(id, payload) or .create(payload). That entity had no table, so the card showed defaults, saved
nothing, and looked like it had worked.

ONE ROW PER TENANT, enforced by a unique constraint in m151 rather than by the UI reading "the first row".
So a create is an UPSERT: a second create from a second browser must not produce a second threshold that
silently wins or loses depending on sort order.

WHAT THE CLIENT MAY SET: is_enabled, threshold_score, max_drop_points and the Slack channel. updated_by is
overwritten with the caller, and tenant_id comes from the session, never the body.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi import status as http_status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, require_permission

router = APIRouter(prefix="/posture-alert-config", tags=["posture-alerts"])

COLUMNS = (
    "id", "is_enabled", "threshold_score", "max_drop_points", "slack_channel_id", "slack_channel_name",
    "updated_by", "created_at", "updated_at",
)
_SELECT = ", ".join(COLUMNS)


def _row(row) -> dict:
    out = {}
    for key, value in row.items():
        if isinstance(value, uuid.UUID):
            out[key] = str(value)
        elif hasattr(value, "isoformat"):
            out[key] = value.isoformat()
        elif isinstance(value, float):
            out[key] = value
        else:
            out[key] = value
    return out


def _payload(body: dict) -> dict:
    """Validate the writable fields. A threshold outside 0..100 either always fires or never does, and both
    read as a working alert until someone needs it, so the range is refused here as well as in the schema."""
    values: dict = {}
    if "is_enabled" in body:
        if not isinstance(body["is_enabled"], bool):
            raise HTTPException(http_status.HTTP_400_BAD_REQUEST,
                                detail={"reason": "is_enabled_must_be_boolean"})
        values["is_enabled"] = body["is_enabled"]
    for field, low, high in (("threshold_score", 0, 100), ("max_drop_points", 0.1, 100)):
        if field in body and body[field] is not None:
            try:
                number = float(body[field])
            except (TypeError, ValueError):
                raise HTTPException(http_status.HTTP_400_BAD_REQUEST,
                                    detail={"reason": f"{field}_must_be_numeric", "value": body[field]})
            if not (low <= number <= high):
                raise HTTPException(
                    http_status.HTTP_400_BAD_REQUEST,
                    detail={"reason": f"{field}_out_of_range", "value": number, "min": low, "max": high},
                )
            values[field] = number
    for field in ("slack_channel_id", "slack_channel_name"):
        if field in body:
            values[field] = (str(body[field]).strip() or None) if body[field] is not None else None
    return values


@router.get("")
async def read_config(
    current_user: CurrentUser = Depends(require_permission("findings:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The card's list() shape. An empty list means nothing has been configured, which the card renders as
    defaults - it is not an error and not a configuration."""
    rows = (
        await db.execute(
            text(f"SELECT {_SELECT} FROM posture_alert_config WHERE tenant_id = :tenant"),
            {"tenant": current_user.tenant_id},
        )
    ).mappings().all()
    return {
        "count": len(rows),
        "items": [_row(row) for row in rows],
        "basis": "One posture alert configuration per tenant.",
    }


@router.post("", status_code=http_status.HTTP_201_CREATED)
async def upsert_config(
    body: dict,
    current_user: CurrentUser = Depends(require_permission("settings:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Create or replace this tenant's configuration. A create is an upsert, so two browsers cannot produce
    two thresholds."""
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
                INSERT INTO posture_alert_config (tenant_id, updated_by, {columns})
                VALUES (:tenant, :updated_by, {placeholders})
                ON CONFLICT ON CONSTRAINT posture_alert_config_one_per_tenant DO UPDATE SET
                    {assignments}, updated_by = EXCLUDED.updated_by, updated_at = now()
                RETURNING {_SELECT}
                """
            ),
            {**values, "tenant": current_user.tenant_id,
             "updated_by": str(getattr(current_user, "email", "") or getattr(current_user, "user_id", ""))},
        )
    ).mappings().one()
    await db.commit()
    return _row(row)


@router.patch("/{config_id}")
async def update_config(
    config_id: uuid.UUID,
    body: dict,
    current_user: CurrentUser = Depends(require_permission("settings:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The card's update(id, payload) path. 404 rather than 403 for another tenant's id: a caller must not be
    able to learn that a configuration exists elsewhere."""
    values = _payload(body)
    if not values:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": "no_settable_fields"})
    assignments = ", ".join(f"{field} = :{field}" for field in values)
    row = (
        await db.execute(
            text(
                f"UPDATE posture_alert_config SET {assignments}, updated_by = :updated_by, updated_at = now() "
                f"WHERE id = :id AND tenant_id = :tenant RETURNING {_SELECT}"
            ),
            {**values, "id": config_id, "tenant": current_user.tenant_id,
             "updated_by": str(getattr(current_user, "email", "") or getattr(current_user, "user_id", ""))},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, detail={"reason": "config_not_found"})
    await db.commit()
    return _row(row)
