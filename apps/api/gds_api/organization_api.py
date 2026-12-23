"""The caller's own organisation and its onboarding record - the only rows tenant isolation permits.

MEASURED 23 Dec 2026. pages/dashboards/OrganizationManagementPage.jsx lists Organization and
MSSPClientOrganization; neither had a store, so the org card and the "MSSP Clients" table were always empty.

WHAT IS READABLE, AND WHY IT IS ONLY THIS. tenants carries plan_tier, subscription_status, onboarding_status,
onboarded_at, services_provisioned and sla_tier (m025), and scripts/ops/onboard_tenant.py writes them together
with a row in mssp_onboarding_records holding the plan, the SLA tier, the services configured, whether isolation
was MEASURED and the evidence for it. But 011_rls_tenants.sql limits tenants reads to id = gds.tenant_id and
030_mssp_onboarding_rls.sql forces the same rule on mssp_onboarding_records. So a session can read its own
organisation and its own onboarding record and no other - which is the isolation working as designed.

CONSEQUENCE, STATED RATHER THAN FAKED: an MSSP provider cannot enumerate client tenants through this session,
so `client_name` here is always the caller's own organisation. A client LIST would need a provider scope that
does not exist (a policy allowing a provider tenant to read named client tenants), and inventing one in a page
would be inventing the isolation model. The page says so where the table is.

NOT RECORDED, THEREFORE null: mrr_usd and risk_score (nothing bills or scores a client here), and
integrations_count. member_count IS real: it counts the users rows this tenant can see, which under RLS is
exactly its own.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, get_current_user

router = APIRouter(prefix="/organization", tags=["organization"])


def _tenant(user: CurrentUser) -> str:
    tid = getattr(user, "tenant_id", None)
    if not tid:
        raise HTTPException(403, "Token carries no tenant identity")
    return str(tid)


def _services(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(item) for item in raw]
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return []
        return [str(item) for item in parsed] if isinstance(parsed, list) else []
    return []


def organization_row(row: dict[str, Any], member_count: int) -> dict[str, Any]:
    onboarded = row.get("onboarded_at")
    return {
        "id": str(row.get("id")),
        "name": row.get("name"),
        "display_name": row.get("display_name"),
        "plan": row.get("plan_tier"),
        "subscription_status": row.get("subscription_status"),
        # tenants.onboarding_status is the platform's own vocabulary (pending / complete).
        "status": row.get("onboarding_status"),
        "onboarded_at": onboarded.isoformat() if onboarded else None,
        "services_provisioned": _services(row.get("services_provisioned")),
        "sla_tier": row.get("sla_tier"),
        "member_count": member_count,
        # Nothing counts integrations for a tenant and nothing scores it here.
        "integrations_count": None,
        "risk_score": None,
    }


def client_row(row: dict[str, Any], org_name: str | None) -> dict[str, Any]:
    performed = row.get("performed_at")
    return {
        "id": str(row.get("id")),
        # Always the caller's own organisation: see the module note on tenant isolation.
        "client_name": org_name,
        "plan": row.get("plan_tier"),
        "sla_tier": row.get("sla_tier"),
        "services_provisioned": _services(row.get("services_provisioned")),
        "isolation_verified": row.get("isolation_verified"),
        "isolation_evidence": row.get("isolation_evidence") or None,
        "baseline": row.get("baseline") or None,
        "performed_by": row.get("performed_by"),
        "performed_at": performed.isoformat() if performed else None,
        "activated_at": performed.isoformat() if performed else None,
        # A tenant session cannot read another tenant's billing or risk, and nothing records either here.
        "mrr_usd": None,
        "risk_score": None,
        "status": None,
    }


@router.get("/self")
async def get_organization(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """The caller's own organisation, as a one-row list (the page reads list()[0])."""
    tenant = _tenant(current_user)
    row = (
        await db.execute(
            text(
                """
                SELECT id::text AS id, name, display_name, plan_tier, subscription_status,
                       onboarding_status, onboarded_at, services_provisioned, sla_tier
                  FROM tenants
                 WHERE id = CAST(:tenant AS uuid)
                """
            ),
            {"tenant": tenant},
        )
    ).mappings().first()
    if row is None:
        return []
    members = (
        await db.execute(text("SELECT count(*) FROM users WHERE tenant_id = CAST(:tenant AS uuid)"), {"tenant": tenant})
    ).scalar()
    return [organization_row(dict(row), int(members or 0))]


@router.get("/onboarding-records")
async def list_onboarding_records(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """The caller's own onboarding record(s): what was configured, and whether isolation was measured."""
    tenant = _tenant(current_user)
    rows = (
        await db.execute(
            text(
                """
                SELECT r.id::text AS id, r.plan_tier, r.sla_tier, r.services_provisioned, r.isolation_verified,
                       r.isolation_evidence, r.baseline, r.performed_by, r.performed_at, t.name AS org_name
                  FROM mssp_onboarding_records r
                  LEFT JOIN tenants t ON t.id = r.tenant_id
                 WHERE r.tenant_id = CAST(:tenant AS uuid)
                 ORDER BY r.performed_at DESC
                """
            ),
            {"tenant": tenant},
        )
    ).mappings().all()
    return [client_row(dict(row), row.get("org_name")) for row in rows]
