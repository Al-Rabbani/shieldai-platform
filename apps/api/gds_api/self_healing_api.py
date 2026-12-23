"""The platform's own repairs, read from the remediation plan that performed them.

MEASURED 23 Dec 2026. pages/BlueTeamCommandPage.jsx lists SelfHealingEvent for its "auto-remediated" tile and
its evidence line. There is no self_healing_events table and never was, so the tile read "not recorded here"
while remediation_plans (m045) held every repair the platform executed: what was changed, at what risk, whether
an approval gate applied, who or what executed it, and the result of re-running the original check.

A plan counts as a self-healing event only once something was actually done to the estate - executed_at is set.
A plan that was merely drafted is a proposal, and counting it would inflate the tile with work that never
happened.

SUCCESS IS A MEASUREMENT, NOT AN ASSUMPTION. remediation.verify() re-runs the check that raised the finding and
sets the plan to 'verified' or 'failed' (remediation.py:534-547). So success is true only for 'verified', false
only for 'failed', and null for a plan executed but not yet re-checked - which is the honest third state, and
the reason this is not a boolean column.

NOT RECORDED, THEREFORE null: asset (a plan carries a finding id, not an asset), before_state/after_state (the
execution result is stored but no before/after snapshot of the configuration), and risk_before/risk_after (no
risk snapshot is taken around a repair). healing_seconds is real elapsed time between execution and the
verification that passed, so it exists only where a verification did.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, get_current_user

router = APIRouter(prefix="/remediation", tags=["self-healing"])

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

# Only a re-run check that passed or failed states an outcome. Any other status is "executed, not yet checked".
SUCCESS_BY_STATUS = {"verified": True, "failed": False}

SORT_COLUMNS = {
    "triggered_at": "executed_at",
    "-triggered_at": "executed_at DESC",
    "executed_at": "executed_at",
    "-executed_at": "executed_at DESC",
    "verified_at": "verified_at",
    "-verified_at": "verified_at DESC",
    "created_date": "executed_at",
    "-created_date": "executed_at DESC",
}
DEFAULT_ORDER = "executed_at DESC"


def _tenant(user: CurrentUser) -> str:
    tid = getattr(user, "tenant_id", None)
    if not tid:
        raise HTTPException(403, "Token carries no tenant identity")
    return str(tid)


def order_by(sort: str | None) -> str:
    """A closed set: an unknown ordering is refused rather than silently replaced by the default."""
    if sort in (None, ""):
        return DEFAULT_ORDER
    if sort not in SORT_COLUMNS:
        raise HTTPException(
            400,
            f"sort '{sort}' is not an ordering this record supports; accepted: {sorted(SORT_COLUMNS)}",
        )
    return SORT_COLUMNS[sort]


def self_healing_row(row: dict[str, Any]) -> dict[str, Any]:
    status = row.get("status")
    executed = row.get("executed_at")
    verified = row.get("verified_at")
    healing_seconds = None
    if executed and verified:
        healing_seconds = int((verified - executed).total_seconds())
    return {
        "id": str(row.get("id")),
        "finding_id": str(row.get("finding_id")) if row.get("finding_id") else None,
        "healing_action": row.get("fix_description"),
        "action_type": row.get("remediation_type"),
        "status": status,
        "risk_level": row.get("risk_level"),
        # No approval gate applied, so the platform executed it on its own. Not the same as "nobody approved":
        # requires_approval is what the plan declared.
        "was_automated": row.get("requires_approval") is False,
        "requires_approval": row.get("requires_approval"),
        "approved_by": row.get("approved_by"),
        "executed_by": row.get("executed_by"),
        "triggered_at": executed.isoformat() if executed else None,
        "verified_at": verified.isoformat() if verified else None,
        "healing_seconds": healing_seconds,
        "success": SUCCESS_BY_STATUS.get(status) if status in SUCCESS_BY_STATUS else None,
        "verification": row.get("verification_result") or None,
        # Nothing records these around a repair.
        "asset": None,
        "before_state": None,
        "after_state": None,
        "risk_before": None,
        "risk_after": None,
    }


@router.get("/self-healing")
async def list_self_healing_events(
    sort: str | None = Query(None),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Repairs the platform actually executed, newest first by default."""
    ordering = order_by(sort)
    rows = (
        await db.execute(
            text(
                f"""
                SELECT id::text AS id, finding_id::text AS finding_id, remediation_type, fix_description,
                       status, risk_level, requires_approval, approved_by, executed_by, executed_at,
                       verified_at, verification_result
                  FROM remediation_plans
                 WHERE tenant_id = CAST(:tenant AS uuid)
                   AND executed_at IS NOT NULL
                 ORDER BY {ordering}
                 LIMIT :limit
                """
            ),
            {"tenant": _tenant(current_user), "limit": limit},
        )
    ).mappings().all()
    return [self_healing_row(dict(row)) for row in rows]
