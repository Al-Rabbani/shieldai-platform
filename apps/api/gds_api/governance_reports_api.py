"""Four surfaces that had a real table behind them and no route to it.

MEASURED 23 Dec 2026 at 8eab612. Four pages listed entities the adapter never mapped, so each printed "not
available on this platform yet" while a tenant-scoped table held the rows:
  BoardReport              <- board_reports                (m146) ExecutiveDashboardPage
  ComplianceGap            <- compliance_gaps              (m147) AuditCompliancePage
  ComplianceRecommendation <- compliance_gaps.remediation           AuditCompliancePage
  ContainmentAction        <- incident_containment_actions  (m107) BlueTeamCommandPage

The recommendation is not a second table: a gap row carries `remediation`, which IS the recommendation for that
gap. Serving it as its own collection would mean inventing a store, so the route returns the same rows with the
remediation text as the recommendation body and says so in `basis`. `priority` is the gap's severity and
`effort_level` is null, because compliance_gaps has no effort column and an invented "medium effort" is the kind
of claim this platform is not allowed to make.

Every query is tenant-predicated on current_user.tenant_id; none of these tables is global.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.security import CurrentUser, get_current_user
from gds_api.db import get_db

router = APIRouter(tags=["governance"])


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


@router.get("/executive/board-reports")
async def list_board_reports(
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
) -> dict:
    """Stored board reports, newest first. report_content is JSONB written by the generator."""
    rows = (await db.execute(text(
        """
        SELECT id, period, format, risk_score, risk_grade, compliance_score, critical_findings,
               sla_breached, report_content, generated_by, generated_at, approved_by, approved_at
          FROM board_reports
         WHERE tenant_id = :tenant_id
         ORDER BY generated_at DESC
         LIMIT :limit
        """), {"tenant_id": str(user.tenant_id), "limit": limit})).mappings().all()
    return {
        "count": len(rows),
        "items": [{
            "id": str(r["id"]),
            "period": r["period"],
            "format": r["format"],
            "risk_score": r["risk_score"],
            "risk_grade": r["risk_grade"],
            "compliance_score": r["compliance_score"],
            "critical_findings": r["critical_findings"],
            "sla_breached": r["sla_breached"],
            "report_content": r["report_content"],
            "generated_by": r["generated_by"],
            "generated_at": _iso(r["generated_at"]),
            "approved_by": r["approved_by"],
            "approved_at": _iso(r["approved_at"]),
            "created_date": _iso(r["generated_at"]),
        } for r in rows],
        "basis": "board_reports, tenant-predicated, newest generated_at first.",
    }


@router.get("/compliance/gaps")
async def list_compliance_gaps(
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    framework: str | None = Query(None),
    severity: str | None = Query(None),
    status: str | None = Query(None),
    limit: int = Query(500, ge=1, le=1000),
) -> dict:
    """Control gaps, open and resolved, newest detection first."""
    clauses = ["tenant_id = :tenant_id"]
    params: dict = {"tenant_id": str(user.tenant_id), "limit": limit}
    for index, (field, value) in enumerate(
        (("framework", framework), ("severity", severity), ("status", status))
    ):
        if value in (None, ""):
            continue
        clauses.append(f"lower({field}) = lower(:f{index})")
        params[f"f{index}"] = value
    rows = (await db.execute(text(
        f"""
        SELECT id, framework, control_id, title, description, severity, status, remediation,
               check_key, observed, evidence_sha, assessed_at, detected_at, last_seen_at,
               resolved_at, resolved_reason
          FROM compliance_gaps
         WHERE {' AND '.join(clauses)}
         ORDER BY detected_at DESC
         LIMIT :limit
        """), params)).mappings().all()
    return {
        "count": len(rows),
        "items": [{
            "id": str(r["id"]),
            "framework": r["framework"],
            "control_id": r["control_id"],
            "control_ref": r["control_id"],
            "title": r["title"],
            "description": r["description"],
            "severity": r["severity"],
            "status": r["status"],
            "remediation": r["remediation"],
            "check_key": r["check_key"],
            "observed": r["observed"],
            "evidence_sha": r["evidence_sha"],
            "assessed_at": _iso(r["assessed_at"]),
            "detected_at": _iso(r["detected_at"]),
            "last_seen_at": _iso(r["last_seen_at"]),
            "resolved_at": _iso(r["resolved_at"]),
            "resolved_reason": r["resolved_reason"],
        } for r in rows],
        "basis": "compliance_gaps, tenant-predicated, newest detected_at first.",
    }


@router.get("/compliance/recommendations")
async def list_compliance_recommendations(
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    framework: str | None = Query(None),
    limit: int = Query(200, ge=1, le=1000),
) -> dict:
    """The remediation a gap already carries, as its own list.

    There is no recommendations table. `priority` is the gap's severity; `effort_level` is null because no effort
    was ever recorded, and the page states that rather than showing a guess.
    """
    clauses = ["tenant_id = :tenant_id", "remediation IS NOT NULL", "btrim(remediation) <> ''"]
    params: dict = {"tenant_id": str(user.tenant_id), "limit": limit}
    if framework:
        clauses.append("lower(framework) = lower(:framework)")
        params["framework"] = framework
    rows = (await db.execute(text(
        f"""
        SELECT id, framework, control_id, title, description, severity, status, remediation, detected_at
          FROM compliance_gaps
         WHERE {' AND '.join(clauses)}
         ORDER BY detected_at DESC
         LIMIT :limit
        """), params)).mappings().all()
    return {
        "count": len(rows),
        "items": [{
            "id": str(r["id"]),
            "framework": r["framework"],
            "control_id": r["control_id"],
            "control_ref": r["control_id"],
            "title": r["title"],
            "description": r["remediation"],
            "gap_description": r["description"],
            "priority": r["severity"],
            "severity": r["severity"],
            "status": r["status"],
            "effort_level": None,
            "detected_at": _iso(r["detected_at"]),
            "created_date": _iso(r["detected_at"]),
        } for r in rows],
        "basis": (
            "No recommendations table exists. Each row is a compliance_gaps row that carries a remediation: "
            "description is that remediation, priority is the gap severity, effort_level is null because no "
            "effort was recorded."
        ),
    }


@router.get("/incidents/containment-actions")
async def list_containment_actions(
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    incident_id: str | None = Query(None),
    limit: int = Query(200, ge=1, le=1000),
) -> dict:
    """Containment actions recorded against incidents, newest execution first."""
    clauses = ["tenant_id = :tenant_id"]
    params: dict = {"tenant_id": str(user.tenant_id), "limit": limit}
    if incident_id:
        clauses.append("incident_id::text = :incident_id")
        params["incident_id"] = incident_id
    rows = (await db.execute(text(
        f"""
        SELECT id, incident_id, action_type, target, rationale, executed, executed_at,
               verified, verified_at, rollback_plan, created_at
          FROM incident_containment_actions
         WHERE {' AND '.join(clauses)}
         ORDER BY executed_at DESC NULLS LAST, created_at DESC
         LIMIT :limit
        """), params)).mappings().all()
    return {
        "count": len(rows),
        "items": [{
            "id": str(r["id"]),
            "incident_id": str(r["incident_id"]) if r["incident_id"] else None,
            "action_type": r["action_type"],
            "target": r["target"],
            "rationale": r["rationale"],
            "executed": r["executed"],
            "executed_at": _iso(r["executed_at"]),
            "verified": r["verified"],
            "verified_at": _iso(r["verified_at"]),
            "rollback_plan": r["rollback_plan"],
            "created_date": _iso(r["created_at"]),
        } for r in rows],
        "basis": "incident_containment_actions, tenant-predicated, newest execution first.",
    }
