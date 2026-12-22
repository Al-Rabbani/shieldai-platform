"""The findings an offensive engagement actually produced, with the tool and technique that produced them.

MEASURED 22 Dec 2026. pages/RedTeamCommandPage.jsx lists AttackFinding, which had no store, so the page could
not show a single offensive finding. The findings exist: tool_executor.py writes every hit into `findings`
(source '<tool>_pentest', status 'observed'), and pentest_finding_provenance (m140) records, for each one, the
task run, tool, technique and target that produced it. That join is the attack finding.

WHAT THIS ROUTE WILL NOT SAY. The page counts `exploited === true` as "exploits validated". Nothing on this
platform validates exploitation: nuclei and sqlmap confirm a signature match or an injection response, they do
not establish that an attacker exploited anything, and there is no exploitation-validation record anywhere. So
`exploited` is null for every row, and the count is a statement that nothing measured it - not zero exploits.

PENDING VALIDATION is derived from EDP-007 Part 9's 15-state lifecycle (finding_lifecycle.FindingStatus): a
finding is still awaiting a human decision while it sits in observed, triaged, enriched, prioritised or
awaiting_validation. That is the honest reading of the page's "exploits pending" tile, which used to filter on
the status "in_review" - a word that appears in no lifecycle on this platform, so it could only ever show 0.

ONE ROW PER FINDING. A finding can carry several provenance rows (one per run that touched it); the newest is
the one shown, because it is the run whose evidence the row is describing.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.finding_lifecycle import FindingStatus
from gds_api.security import CurrentUser, get_current_user

router = APIRouter(prefix="/red-team", tags=["red-team-findings"])

DEFAULT_LIMIT = 200
MAX_LIMIT = 500

# The lifecycle states that still await a human decision, per EDP-007 Part 9.
PENDING_VALIDATION_STATES = frozenset(
    {
        FindingStatus.OBSERVED.value,
        FindingStatus.TRIAGED.value,
        FindingStatus.ENRICHED.value,
        FindingStatus.PRIORITISED.value,
        FindingStatus.AWAITING_VALIDATION.value,
    }
)

SORT_COLUMNS = {
    "detected_at": "produced_at",
    "-detected_at": "produced_at DESC",
    "created_date": "produced_at",
    "-created_date": "produced_at DESC",
}
DEFAULT_ORDER = "produced_at DESC"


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


def attack_finding_row(row: dict[str, Any]) -> dict[str, Any]:
    status = row.get("status")
    produced = row.get("produced_at")
    return {
        "id": str(row.get("id")),
        "title": row.get("title"),
        "severity": row.get("severity"),
        "status": status,
        "cve": row.get("cve"),
        "source": row.get("source"),
        "external_id": row.get("external_id"),
        "confidence": row.get("confidence"),
        "kev_listed": row.get("kev_listed"),
        "remediation": row.get("recommended_remediation"),
        "tool": row.get("tool"),
        "technique": row.get("technique"),
        "target": row.get("target"),
        "detected_at": produced.isoformat() if produced else None,
        # Nothing on this platform validates that a finding was exploited; null states that.
        "exploited": None,
        "pending_validation": status in PENDING_VALIDATION_STATES,
    }


@router.get("/attack-findings")
async def list_attack_findings(
    sort: str | None = Query(None),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Findings produced by an offensive tool, newest first by default."""
    ordering = order_by(sort)
    rows = (
        await db.execute(
            text(
                f"""
                SELECT f.id::text AS id, f.title, f.severity, f.status, f.cve, f.source, f.external_id,
                       f.confidence, f.kev_listed, f.recommended_remediation,
                       p.tool, p.technique, p.target, p.created_at AS produced_at
                  FROM findings f
                  JOIN LATERAL (
                        SELECT pv.tool, pv.technique, pv.target, pv.created_at
                          FROM pentest_finding_provenance pv
                         WHERE pv.finding_id = f.id
                           AND pv.tenant_id = f.tenant_id
                         ORDER BY pv.created_at DESC
                         LIMIT 1
                       ) p ON true
                 WHERE f.tenant_id = CAST(:tenant AS uuid)
                 ORDER BY {ordering}
                 LIMIT :limit
                """
            ),
            {"tenant": _tenant(current_user), "limit": limit},
        )
    ).mappings().all()
    return [attack_finding_row(dict(row)) for row in rows]
