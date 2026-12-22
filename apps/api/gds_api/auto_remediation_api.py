"""The per-asset-type auto-remediation policy the settings page reads and writes.

pages/settings/AutoRemediationPage.jsx calls AutoRemediationPolicy.list("-created_date", 50), then
.update(id, {is_enabled}) or .create({asset_type, is_enabled}). That entity had no table, so every switch was
discarded and the page rendered all eleven types as ON through `policyFor(t)?.is_enabled !== false`.

ONE ROW PER (tenant, asset_type), enforced in m154. A create is therefore an UPSERT: a second browser toggling
the same type must move the same row, not add a rival that wins or loses on sort order.

THE DEFAULT IS OFF AND THE API SAYS SO. A create that omits is_enabled stores false, and the GET lists only
rows that exist - an absent type is absent, not enabled. The page was fixed to read it that way; the API does
not paper over the gap with a synthesised default row, because a row is a decision somebody made.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi import status as http_status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.remediation_policy import ASSET_TYPES, normalise_asset_type
from gds_api.security import CurrentUser, require_permission

router = APIRouter(prefix="/auto-remediation-policies", tags=["auto-remediation"])

COLUMNS = ("id", "asset_type", "is_enabled", "reason", "created_by", "updated_by", "created_at", "updated_at")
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


def _payload(body: dict, *, require_type: bool) -> dict:
    values: dict = {}
    if require_type or "asset_type" in body:
        asset_type = normalise_asset_type(body.get("asset_type"))
        if asset_type is None:
            raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={
                "reason": "asset_type_not_recognised",
                "value": body.get("asset_type"),
                "accepted": list(ASSET_TYPES),
                "basis": "a policy for a type no finding can carry would never match",
            })
        values["asset_type"] = asset_type
    if "is_enabled" in body:
        if not isinstance(body["is_enabled"], bool):
            raise HTTPException(http_status.HTTP_400_BAD_REQUEST,
                                detail={"reason": "is_enabled_must_be_boolean", "value": body["is_enabled"]})
        values["is_enabled"] = body["is_enabled"]
    if "reason" in body:
        values["reason"] = (str(body["reason"]).strip()[:500] or None) if body["reason"] is not None else None
    return values


@router.get("")
async def list_policies(
    current_user: CurrentUser = Depends(require_permission("findings:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The page's list() shape. Only rows that exist are returned; an empty list means nothing is enabled."""
    rows = (
        await db.execute(
            text(f"SELECT {_SELECT} FROM auto_remediation_policies WHERE tenant_id = :tenant "
                 "ORDER BY updated_at DESC"),
            {"tenant": current_user.tenant_id},
        )
    ).mappings().all()
    return {
        "count": len(rows),
        "items": [_row(row) for row in rows],
        "basis": ("One row per asset type. A type with no row is DISABLED: absence is not consent for an "
                  "automatic change to the estate."),
        "asset_types": list(ASSET_TYPES),
    }


@router.post("")
async def upsert_policy(
    body: dict,
    current_user: CurrentUser = Depends(require_permission("settings:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Create or update the row for one asset type. Omitted is_enabled stores false, never true."""
    values = _payload(body, require_type=True)
    values.setdefault("is_enabled", False)
    row = (
        await db.execute(
            text(
                f"INSERT INTO auto_remediation_policies (tenant_id, asset_type, is_enabled, reason, created_by, "
                f"updated_by) VALUES (:tenant, :asset_type, :is_enabled, :reason, :actor, :actor) "
                f"ON CONFLICT ON CONSTRAINT auto_remediation_policies_tenant_type_key DO UPDATE SET "
                f"is_enabled = EXCLUDED.is_enabled, reason = EXCLUDED.reason, updated_by = EXCLUDED.updated_by, "
                f"updated_at = now() RETURNING {_SELECT}"
            ),
            {"tenant": current_user.tenant_id, "reason": values.get("reason"),
             "asset_type": values["asset_type"], "is_enabled": values["is_enabled"],
             "actor": getattr(current_user, "email", None) or str(current_user.user_id)},
        )
    ).mappings().one()
    await db.commit()
    return _row(row)


@router.patch("/{policy_id}")
async def update_policy(
    policy_id: uuid.UUID,
    body: dict,
    current_user: CurrentUser = Depends(require_permission("settings:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Partial update. asset_type is immutable here: moving a row to a different type would silently move a
    decision onto a type nobody switched."""
    if "asset_type" in body:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={
            "reason": "asset_type_immutable",
            "basis": "a policy is a decision about one asset type; change the other type's row instead",
        })
    values = _payload(body, require_type=False)
    if not values:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": "nothing_to_update"})
    assignments = ", ".join(f"{field} = :{field}" for field in values)
    row = (
        await db.execute(
            text(
                f"UPDATE auto_remediation_policies SET {assignments}, updated_by = :actor, updated_at = now() "
                f"WHERE id = :id AND tenant_id = :tenant RETURNING {_SELECT}"
            ),
            {**values, "id": policy_id, "tenant": current_user.tenant_id,
             "actor": getattr(current_user, "email", None) or str(current_user.user_id)},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, detail={
            "reason": "policy_not_found", "policy_id": str(policy_id), "tenant": str(current_user.tenant_id)})
    await db.commit()
    return _row(row)
