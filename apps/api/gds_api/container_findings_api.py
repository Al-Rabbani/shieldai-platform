"""Container CVE findings: 314 real rows that no route served.

Measured on 22 Nov 2026, before writing this:

    findings            317 rows, all status 'observed', all tenant 2ec10dd0 (GDS)
      source='trivy_container'  314
      source='cspm'               3
    cloud_finding_contexts        3 rows, joined to exactly those 3 cspm findings

The only read route over that table was GET /cloud/findings, which filters `source == "cspm"` AND
inner-joins `cloud_finding_contexts`. So the platform's entire HTTP surface could return 3 of the 317
rows, and the 314 container CVEs - the same estate the weekly container watch reports on - were
readable by nothing. The builder's Container Security page had no mapping at all and showed its
"not served by this platform" banner, which was honest but pointed at the wrong fact: the data was
there, the route was missing.

This module adds the missing read surface. It reads only what exists:

  * image, package, installed_version, fixed_version, target and cwe_id live inside raw_data (jsonb),
    so they are flattened here once instead of every caller digging them out;
  * severity, cvss, epss, kev_listed and recommended_remediation are real columns;
  * nothing is inferred - a null field is returned as null rather than defaulted.

Both endpoints are tenant-scoped by explicit predicate (findings is FORCE RLS) and permission-gated.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, require_permission

router = APIRouter(prefix="/containers", tags=["container-findings"])

#: The one source value the container scanner writes. Not a guess: it is the value in the table.
CONTAINER_SOURCE = "trivy_container"

_COLUMNS = """
       id::text AS id,
       title,
       description,
       severity,
       status,
       cve,
       cvss,
       epss,
       kev_listed,
       raw_data->>'image' AS image,
       raw_data->>'package' AS package,
       raw_data->>'installed_version' AS installed_version,
       raw_data->>'fixed_version' AS fixed_version,
       raw_data->>'target' AS target,
       raw_data->>'cwe_id' AS cwe_id,
       recommended_remediation AS remediation,
       created_at
"""

#: One statement shape, with optional filters expressed as "param is null or column = param" so the
#: query text never changes with the caller's filters. No string interpolation of user input.
_LIST_SQL = f"""
    SELECT {_COLUMNS}
      FROM findings
     WHERE tenant_id = :tenant_id
       AND source = :source
       AND (cast(:severity AS text) IS NULL OR severity = cast(:severity AS text))
       AND (cast(:status_filter AS text) IS NULL OR status = cast(:status_filter AS text))
       AND (cast(:image AS text) IS NULL OR raw_data->>'image' = cast(:image AS text))
       AND (cast(:cve AS text) IS NULL OR cve = cast(:cve AS text))
       AND (cast(:search AS text) IS NULL OR title ILIKE cast(:search AS text) OR cve ILIKE cast(:search AS text))
     ORDER BY created_at DESC, id
     LIMIT :limit OFFSET :offset
"""

_COUNT_SQL = """
    SELECT count(*) AS total
      FROM findings
     WHERE tenant_id = :tenant_id
       AND source = :source
       AND (cast(:severity AS text) IS NULL OR severity = cast(:severity AS text))
       AND (cast(:status_filter AS text) IS NULL OR status = cast(:status_filter AS text))
       AND (cast(:image AS text) IS NULL OR raw_data->>'image' = cast(:image AS text))
       AND (cast(:cve AS text) IS NULL OR cve = cast(:cve AS text))
       AND (cast(:search AS text) IS NULL OR title ILIKE cast(:search AS text) OR cve ILIKE cast(:search AS text))
"""

_SUMMARY_SQL = """
    SELECT count(*) AS total,
           count(*) FILTER (WHERE _open) AS open,
           count(*) FILTER (WHERE _open AND severity = 'critical') AS critical,
           count(*) FILTER (WHERE _open AND severity = 'high') AS high,
           count(*) FILTER (WHERE _open AND severity = 'medium') AS medium,
           count(*) FILTER (WHERE _open AND severity = 'low') AS low,
           count(*) FILTER (WHERE _open AND severity = 'info') AS info,
           count(*) FILTER (WHERE status = 'closed') AS closed,
           count(*) FILTER (WHERE status = 'remediated') AS remediated,
           count(*) FILTER (WHERE status = 'rejected') AS rejected,
           count(*) FILTER (WHERE kev_listed AND _open) AS kev_listed,
           count(DISTINCT raw_data->>'image') AS images,
           max(created_at) AS newest
      FROM (
        SELECT *,
               -- "Open" cannot mean status = 'open': this table follows EDP-007's fifteen-state
               -- lifecycle, where a finding begins at 'observed' and only reaches a terminal state at
               -- the end. Counting only 'open' reported zero for every container finding in the estate.
               (status NOT IN ('closed', 'remediated', 'rejected')) AS _open
          FROM findings
         WHERE tenant_id = :tenant_id
           AND source = :source
      ) f
"""

_IMAGES_SQL = """
    SELECT raw_data->>'image' AS image,
           count(*) AS total_findings,
           count(*) FILTER (WHERE severity = 'critical') AS critical_count,
           count(*) FILTER (WHERE severity = 'high') AS high_count,
           count(*) FILTER (WHERE severity = 'medium') AS medium_count,
           count(*) FILTER (WHERE severity = 'low') AS low_count,
           max(created_at) AS last_seen
      FROM findings
     WHERE tenant_id = :tenant_id
       AND source = :source
       AND raw_data->>'image' IS NOT NULL
     GROUP BY 1
     ORDER BY 3 DESC, 2 DESC, 1
"""

_BY_IMAGE_SQL = """
    SELECT raw_data->>'image' AS image,
           count(*) AS total,
           count(*) FILTER (WHERE severity = 'critical') AS critical,
           count(*) FILTER (WHERE severity = 'high') AS high
      FROM findings
     WHERE tenant_id = :tenant_id
       AND source = :source
       AND raw_data->>'image' IS NOT NULL
     GROUP BY 1
     ORDER BY 3 DESC, 2 DESC, 1
"""


def _row_to_out(row) -> dict:
    mapping = row._mapping
    return {
        "id": mapping["id"],
        "title": mapping["title"],
        "description": mapping["description"],
        "severity": mapping["severity"],
        "status": mapping["status"],
        "cve_id": mapping["cve"],
        "cvss_score": mapping["cvss"],
        "epss_score": mapping["epss"],
        "kev_listed": mapping["kev_listed"],
        "image": mapping["image"],
        "package": mapping["package"],
        "installed_version": mapping["installed_version"],
        "fixed_version": mapping["fixed_version"],
        "target": mapping["target"],
        "cwe_id": mapping["cwe_id"],
        "remediation": mapping["remediation"],
        "created_at": mapping["created_at"].isoformat() if isinstance(mapping["created_at"], datetime) else mapping["created_at"],
    }


def _params(tenant_id, severity, status_filter, image, cve, search) -> dict:
    return {
        "tenant_id": tenant_id,
        "source": CONTAINER_SOURCE,
        "severity": severity,
        "status_filter": status_filter,
        "image": image,
        "cve": cve,
        "search": f"%{search}%" if search else None,
    }


@router.get("/findings")
async def list_container_findings(
    severity: str | None = None,
    status_filter: str | None = None,
    image: str | None = None,
    cve: str | None = None,
    search: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: CurrentUser = Depends(require_permission("cloud:findings:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Container CVE findings that exist, with the count of everything matching, not just this page."""
    base = _params(current_user.tenant_id, severity, status_filter, image, cve, search)
    # _COUNT_SQL is a module-level constant with no interpolation, and every value is a bound
    # parameter in `base`, so this statement cannot carry attacker input. The rule fires on any
    # text() call; this codebase binds parameters rather than formatting SQL. The nosemgrep line
    # must sit directly above the statement or semgrep does not associate it.
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
    total = (await db.execute(text(_COUNT_SQL), base)).scalar_one()
    # _LIST_SQL is likewise a module-level constant and every value, including limit and offset,
    # is a bound parameter.
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
    rows = await db.execute(text(_LIST_SQL), {**base, "limit": limit, "offset": offset})
    findings = [_row_to_out(row) for row in rows]
    return {
        "count": total,
        "returned": len(findings),
        "limit": limit,
        "offset": offset,
        "findings": findings,
    }


@router.get("/summary")
async def container_findings_summary(
    current_user: CurrentUser = Depends(require_permission("cloud:findings:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Counts over the whole container estate, so a tile can never show a page size as a total."""
    params = {"tenant_id": current_user.tenant_id, "source": CONTAINER_SOURCE}
    row = (await db.execute(text(_SUMMARY_SQL), params)).one()._mapping
    by_image = [
        {
            "image": r._mapping["image"],
            "total": r._mapping["total"],
            "critical": r._mapping["critical"],
            "high": r._mapping["high"],
        }
        for r in await db.execute(text(_BY_IMAGE_SQL), params)
    ]
    newest = row["newest"]
    return {
        "source": CONTAINER_SOURCE,
        "total": row["total"],
        "by_severity": {
            "critical": row["critical"],
            "high": row["high"],
            "medium": row["medium"],
            "low": row["low"],
            "info": row["info"],
        },
        "kev_listed": row["kev_listed"],
        "images": row["images"],
        "newest": newest.isoformat() if isinstance(newest, datetime) else newest,
        "by_image": by_image,
    }

@router.get("/images")
async def container_images(
    current_user: CurrentUser = Depends(require_permission("cloud:findings:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The scanned image estate, aggregated from the findings themselves - one row per image, not a page."""
    params = {"tenant_id": current_user.tenant_id, "source": CONTAINER_SOURCE}
    images = []
    for r in await db.execute(text(_IMAGES_SQL), params):
        m = r._mapping
        last_seen = m["last_seen"]
        images.append({
            "id": m["image"],
            "image": m["image"],
            "total_findings": m["total_findings"],
            "critical_count": m["critical_count"],
            "high_count": m["high_count"],
            "medium_count": m["medium_count"],
            "low_count": m["low_count"],
            "last_seen": last_seen.isoformat() if isinstance(last_seen, datetime) else last_seen,
        })
    return {"count": len(images), "images": images}


#: The platform's own lifecycle, not a locally invented vocabulary. EDP-007 Part 9 defines exactly
#: fifteen states and finding_lifecycle asserts that count, so this route validates against it rather
#: than accepting any string that looks reasonable.
# A pentest finding may not reach a status that asserts it was real, or that it is fixed, without
# stored proof that re-hashes. Container and cloud findings are proven by their scanner's own
# output and are deliberately not gated here - gating them would freeze a working flow to satisfy
# a rule that was never about them.
_PROOF_REQUIRED_STATUSES = frozenset({"validated", "remediated", "closed"})
# DECIDED BY PREDICATE, NOT BY LIST. The hand-written set that used to live here named four sources
# and missed every one the offensive toolset writes (nmap_pentest, nikto_pentest, semgrep_pentest,
# trivy_pentest, sqlmap_pentest), so the gate exempted exactly the findings it exists to gate. See
# gds_api.pentest.source_kinds for the measurement.
from gds_api.pentest.source_kinds import is_pentest_source  # noqa: E402

_TERMINAL_STATUSES = {"closed", "remediated", "rejected"}


@router.patch("/findings/{finding_id}/status")
async def set_finding_status(
    finding_id: str,
    payload: dict,
    current_user: CurrentUser = Depends(require_permission("cloud:findings:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Advance a container or cloud finding one legal step along the lifecycle.

    WHY THIS EXISTS: measured 30 Nov 2026, findings.status held exactly one value across all 317 rows,
    'observed', and nothing in the codebase ever wrote that column. A container CVE therefore stayed in
    the estate permanently, and the summary counted every row regardless of status, so the open count
    could only ever grow. A finding store with no way out is a list, not a lifecycle.

    Transitions are checked by finding_lifecycle.validate_finding_transition, so an illegal jump is
    refused with the reason rather than silently accepted.
    """
    from gds_api.finding_lifecycle import (
        FINDING_STATUSES,
        InvalidFindingTransition,
        validate_finding_transition,
    )

    requested = str((payload or {}).get("status") or "").strip().lower()
    if requested not in FINDING_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"status must be one of {sorted(FINDING_STATUSES)}")

    current = (await db.execute(text(
        "SELECT status FROM findings WHERE id = CAST(:id AS uuid) AND tenant_id = :tenant_id"),
        {"id": finding_id, "tenant_id": current_user.tenant_id})).scalar()
    if current is None:
        raise HTTPException(status_code=404, detail="finding not found")

    try:
        validate_finding_transition(
            current, requested, reopen_reason=(payload or {}).get("reopen_reason"))
    except InvalidFindingTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if requested in _PROOF_REQUIRED_STATUSES:
        source = (await db.execute(text(
            "SELECT source FROM findings WHERE id = CAST(:id AS uuid) AND tenant_id = :tenant_id"),
            {"id": finding_id, "tenant_id": current_user.tenant_id})).scalar() or ""
        if is_pentest_source(source):
            # The proof gate: stored request/response, re-hashed from the blob, or no transition.
            from gds_api.pentest.evidence_capture import (
                MissingEvidenceProof,
                require_evidence_proof,
            )
            try:
                await require_evidence_proof(
                    db,
                    tenant_id=current_user.tenant_id,
                    store="findings",
                    finding_id=finding_id,
                )
            except MissingEvidenceProof as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

            # M8: evidence proves the finding was REAL. It never proved the finding was FIXED, so a
            # pentest finding could be closed on the strength of the very evidence that opened it.
            if requested in {"remediated", "closed"}:
                from gds_api.pentest.retest_binding import (
                    MissingRetestProof,
                    require_retest_proof,
                )
                try:
                    await require_retest_proof(
                        db, tenant_id=current_user.tenant_id, finding_id=finding_id)
                except MissingRetestProof as exc:
                    raise HTTPException(status_code=409, detail=str(exc)) from exc

    row = (await db.execute(text("""
        UPDATE findings
           SET status = :status,
               resolved_at = CASE WHEN :status = ANY(:terminal) THEN now() ELSE resolved_at END
         WHERE id = CAST(:id AS uuid)
           AND tenant_id = :tenant_id
     RETURNING id::text, status
    """), {"status": requested, "id": finding_id, "terminal": sorted(_TERMINAL_STATUSES),
           "tenant_id": current_user.tenant_id})).first()
    await db.commit()
    return {"id": row[0], "previous_status": current, "status": row[1]}
