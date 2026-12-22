"""The asset risk scoring model the settings page writes and the Assets page reads.

pages/settings/RiskScoringPage.jsx calls RiskScoringConfig.create(payload) or .update(id, payload) and then says
"Scoring model saved. Apply it to recalculate asset scores." That entity had no table, so the message was written
over a discarded write and lib/riskScoring.js always resolved to DEFAULT_SCORING_CONFIG. The read is real:
pages/Assets.jsx loads the config and weights every asset score it bands.

WHAT THE CLIENT MAY SET: the seven weights, the three band thresholds, the name, and is_active. tenant_id comes
from the session, never the body. updated_by is overwritten with the caller.

AT MOST ONE ACTIVE MODEL, and the database enforces it (partial unique index in m153) while this module keeps the
promise the UI makes. lib/riskScoring.js takes the FIRST active row it is handed, so two active rows would make
an asset's band depend on row order. Activating one therefore deactivates the rest in the same transaction; doing
it the other way round (index first, fix later) would make the save fail with a constraint error a user cannot act
on.

TWO MODELS, STATED RATHER THAN MERGED: these weights multiply a stored risk_score for display. The server's
criticality tier (scripts/ops/score_asset_criticality.py) assigns low/medium/high/critical from asset category and
internet exposure and has no numeric weight. They answer different questions and neither overwrites the other.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi import status as http_status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, require_permission

router = APIRouter(prefix="/risk-scoring-configs", tags=["risk-scoring"])

WEIGHT_FIELDS = (
    "database_weight", "ai_model_weight", "api_weight", "storage_weight",
    "container_weight", "serverless_weight", "compute_weight",
)
THRESHOLD_FIELDS = ("critical_threshold", "high_threshold", "medium_threshold")
# The schema's own defaults. A create that sends one threshold is checked against these for the other two, so a
# partial payload cannot slip an inverted pair past a check that only looked at the fields it was given.
THRESHOLD_DEFAULTS = {"critical_threshold": 85, "high_threshold": 70, "medium_threshold": 40}
COLUMNS = ("id", "name", *WEIGHT_FIELDS, *THRESHOLD_FIELDS, "is_active", "updated_by", "created_at", "updated_at")
_SELECT = ", ".join(COLUMNS)

# A weight above this is not a judgement, it is a typo that saturates every asset of that type at 100.
MAX_WEIGHT = 10.0


def validate_thresholds(critical: int, high: int, medium: int) -> str | None:
    """Pure. The page checks this too, but a client check is not a control: the page's own default is
    critical 85 > high 70 > medium 40, and an inverted pair makes a band unreachable while the legend still
    shows four colours."""
    if not (0 <= medium <= 100 and 0 <= high <= 100 and 0 <= critical <= 100):
        return "thresholds_out_of_range"
    if not (critical > high and high > medium):
        return "thresholds_not_ordered"
    return None


def _int(value, field: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST,
                            detail={"reason": f"{field}_must_be_integer", "value": value})
    if not (0 <= number <= 100):
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST,
                            detail={"reason": f"{field}_out_of_range", "value": number, "min": 0, "max": 100})
    return number


def _float(value, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST,
                            detail={"reason": f"{field}_must_be_numeric", "value": value})
    if not (0 <= number <= MAX_WEIGHT):
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST,
                            detail={"reason": f"{field}_out_of_range", "value": number, "min": 0, "max": MAX_WEIGHT})
    return number


def _payload(body: dict, existing: dict | None = None) -> dict:
    """Validate the writable fields. Thresholds are checked against the values the row will END UP with, not only
    against the ones in the body: raising high alone to 90 on a row whose critical is 85 inverts the pair, and the
    check would pass if it only looked at what was sent."""
    values: dict = {}
    if "name" in body and body["name"] is not None:
        name = str(body["name"]).strip()
        if not name:
            raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": "name_must_not_be_empty"})
        values["name"] = name[:120]
    for field in WEIGHT_FIELDS:
        if field in body and body[field] is not None:
            values[field] = _float(body[field], field)
    for field in THRESHOLD_FIELDS:
        if field in body and body[field] is not None:
            values[field] = _int(body[field], field)
    if "is_active" in body:
        if not isinstance(body["is_active"], bool):
            raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": "is_active_must_be_boolean"})
        values["is_active"] = body["is_active"]

    merged = {**THRESHOLD_DEFAULTS, **(existing or {}), **values}
    reason = validate_thresholds(
        int(merged["critical_threshold"]), int(merged["high_threshold"]), int(merged["medium_threshold"])
    )
    if reason:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={
            "reason": reason,
            "critical_threshold": merged["critical_threshold"],
            "high_threshold": merged["high_threshold"],
            "medium_threshold": merged["medium_threshold"],
            "rule": "critical > high > medium, so every band is reachable",
        })
    return values


def _row(row) -> dict:
    out = {}
    for key, value in row.items():
        if isinstance(value, uuid.UUID):
            out[key] = str(value)
        elif hasattr(value, "isoformat"):
            out[key] = value.isoformat()
        elif key in WEIGHT_FIELDS and value is not None:
            out[key] = float(value)
        elif key in THRESHOLD_FIELDS and value is not None:
            out[key] = int(value)
        else:
            out[key] = value
    return out


def _actor(current_user) -> str:
    return str(getattr(current_user, "email", "") or getattr(current_user, "user_id", ""))


@router.get("")
async def list_configs(
    limit: int = 5,
    current_user: CurrentUser = Depends(require_permission("findings:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The page's list("-updated_date", 5) shape, newest first, with the active row first so the caller does not
    have to know that ordering matters."""
    rows = (
        await db.execute(
            text(
                f"SELECT {_SELECT} FROM risk_scoring_configs WHERE tenant_id = :tenant "
                "ORDER BY is_active DESC, updated_at DESC LIMIT :lim"
            ),
            {"tenant": current_user.tenant_id, "lim": max(1, min(int(limit or 5), 50))},
        )
    ).mappings().all()
    return {"count": len(rows), "items": [_row(row) for row in rows],
            "basis": "Asset weighting models for this tenant, active first."}


@router.post("", status_code=http_status.HTTP_201_CREATED)
async def create_config(
    body: dict,
    current_user: CurrentUser = Depends(require_permission("settings:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """A new model. The page always sends a complete payload with is_active true, so activating it also
    deactivates whatever was active: two active models make the band depend on row order."""
    values = _payload(body)
    if not values:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": "no_settable_fields"})
    values.setdefault("name", "Default scoring model")
    values.setdefault("is_active", True)

    if values["is_active"]:
        await db.execute(
            text("UPDATE risk_scoring_configs SET is_active = false, updated_at = now() "
                 "WHERE tenant_id = :tenant AND is_active"),
            {"tenant": current_user.tenant_id},
        )

    columns = ", ".join(values)
    placeholders = ", ".join(f":{field}" for field in values)
    row = (
        await db.execute(
            text(
                f"INSERT INTO risk_scoring_configs (tenant_id, updated_by, {columns}) "
                f"VALUES (:tenant, :updated_by, {placeholders}) RETURNING {_SELECT}"
            ),
            {**values, "tenant": current_user.tenant_id, "updated_by": _actor(current_user)},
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
    """The page's update(id, payload) path. 404 rather than 403 for another tenant's id, so a caller cannot learn
    that a model exists elsewhere."""
    existing = (
        await db.execute(
            text(f"SELECT {_SELECT} FROM risk_scoring_configs WHERE id = :id AND tenant_id = :tenant"),
            {"id": config_id, "tenant": current_user.tenant_id},
        )
    ).mappings().first()
    if existing is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, detail={"reason": "config_not_found"})

    values = _payload(body, existing=dict(existing))
    if not values:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": "no_settable_fields"})

    if values.get("is_active"):
        await db.execute(
            text("UPDATE risk_scoring_configs SET is_active = false, updated_at = now() "
                 "WHERE tenant_id = :tenant AND is_active AND id <> :id"),
            {"tenant": current_user.tenant_id, "id": config_id},
        )

    assignments = ", ".join(f"{field} = :{field}" for field in values)
    row = (
        await db.execute(
            text(
                f"UPDATE risk_scoring_configs SET {assignments}, updated_by = :updated_by, updated_at = now() "
                f"WHERE id = :id AND tenant_id = :tenant RETURNING {_SELECT}"
            ),
            {**values, "id": config_id, "tenant": current_user.tenant_id, "updated_by": _actor(current_user)},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, detail={"reason": "config_not_found"})
    await db.commit()
    return _row(row)
