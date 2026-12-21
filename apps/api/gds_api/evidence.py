"""Real evidence upload to MinIO with SHA-256 hashing. Findings/Incidents don't exist
until Phase 4/5, so subject_type/subject_id are free-form tags for now rather than a
foreign key to an entity that doesn't exist yet.

The minio-py client is synchronous; every call to it here goes through asyncio.to_thread
so it doesn't block the event loop.
"""

import asyncio
import hashlib
import io
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status
from minio import Minio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.audit import record_audit_event
from gds_api.config import settings
from gds_api.db import get_db
from gds_api.models import Evidence
from gds_api.schemas import EvidenceIntegrityOut, EvidenceOut
from gds_api.security import CurrentUser, require_permission

router = APIRouter(prefix="/evidence", tags=["evidence"])

# EDP-008 Part 8 API hardening audit finding: this endpoint had no upload size cap at
# all, so a single large (or several concurrent) upload(s) could exhaust API process
# memory via the unconditional `await file.read()` below. 100MB covers real evidence
# (screenshots, logs, small pcaps) generously while bounding the worst case. This
# checks Starlette's own post-parse `UploadFile.size` (already known by the time this
# handler runs, since ASGI multipart parsing completes before FastAPI calls the route)
# - it does not bound the ASGI layer's own body parsing itself, which would need a
# reverse-proxy/server-level max body size; noted as a real, disclosed limitation in
# the Deployment Guide rather than solved here (out of this hardening pass's scope).
_MAX_EVIDENCE_UPLOAD_BYTES = 100 * 1024 * 1024

_client = Minio(
    f"{settings.minio_host}:{settings.minio_api_port}",
    access_key=settings.minio_root_user,
    secret_key=settings.minio_root_password,
    secure=False,
)


def _ensure_bucket() -> None:
    if not _client.bucket_exists(settings.minio_evidence_bucket):
        _client.make_bucket(settings.minio_evidence_bucket)


async def create_evidence(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    subject_type: str,
    subject_id: str | None,
    content: bytes,
    content_type: str,
    filename: str,
) -> Evidence:
    """Shared by the /evidence upload route and gds_api.tool_gateway - one real MinIO
    upload + SHA-256 hash + audit event implementation, not duplicated per caller."""
    if not content:
        raise ValueError("Evidence content is empty")
    sha256 = hashlib.sha256(content).hexdigest()
    storage_key = f"{tenant_id}/{uuid.uuid4()}-{filename}"

    def _put() -> None:
        _ensure_bucket()
        _client.put_object(
            settings.minio_evidence_bucket,
            storage_key,
            io.BytesIO(content),
            length=len(content),
            content_type=content_type,
        )

    await asyncio.to_thread(_put)

    evidence = Evidence(
        tenant_id=tenant_id,
        subject_type=subject_type,
        subject_id=subject_id,
        storage_key=storage_key,
        sha256=sha256,
        content_type=content_type,
        size_bytes=len(content),
        created_by_user_id=user_id,
    )
    db.add(evidence)
    await record_audit_event(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        action="evidence.upload",
        detail={"subject_type": subject_type, "subject_id": subject_id, "sha256": sha256},
    )
    await db.flush()
    return evidence


async def download_evidence_content(storage_key: str) -> bytes:
    """Real MinIO download of a stored object's raw bytes - used by
    gds_api.tool_gateway's verify_evidence_integrity tool to recompute a real SHA-256
    over the actual stored content, not just trust the row's recorded hash."""

    def _get() -> bytes:
        _ensure_bucket()
        response = _client.get_object(settings.minio_evidence_bucket, storage_key)
        try:
            content = response.read(_MAX_EVIDENCE_UPLOAD_BYTES + 1)
            if len(content) > _MAX_EVIDENCE_UPLOAD_BYTES:
                raise ValueError("Evidence object exceeds the bounded verification limit")
            return content
        finally:
            response.close()
            response.release_conn()

    return await asyncio.to_thread(_get)


@router.post("", response_model=EvidenceOut)
async def upload_evidence(
    file: UploadFile,
    subject_type: str = Form(default="manual-upload"),
    subject_id: str | None = Form(default=None),
    current_user: CurrentUser = Depends(require_permission("evidence:write")),
    db: AsyncSession = Depends(get_db),
) -> Evidence:
    if file.size is not None and file.size > _MAX_EVIDENCE_UPLOAD_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"Uploaded file exceeds the {_MAX_EVIDENCE_UPLOAD_BYTES // (1024 * 1024)}MB limit",
        )
    content = await file.read()
    if not content:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Uploaded file is empty")
    if len(content) > _MAX_EVIDENCE_UPLOAD_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"Uploaded file exceeds the {_MAX_EVIDENCE_UPLOAD_BYTES // (1024 * 1024)}MB limit",
        )
    evidence = await create_evidence(
        db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.user_id,
        subject_type=subject_type,
        subject_id=subject_id,
        content=content,
        content_type=file.content_type or "application/octet-stream",
        filename=file.filename or "upload",
    )
    await db.commit()
    await db.refresh(evidence)
    return evidence


@router.get("", response_model=list[EvidenceOut])
async def list_evidence(
    limit: int = 50,
    offset: int = 0,
    current_user: CurrentUser = Depends(require_permission("evidence:read")),
    db: AsyncSession = Depends(get_db),
) -> list[EvidenceOut]:
    """Chain-of-custody listing - no download_url (that requires a real per-item MinIO
    presigned-URL call, done by GET /evidence/{id} only, to avoid generating N URLs for a
    list nobody may click through)."""
    limit = max(1, min(limit, 200))
    rows = (
        (
            await db.execute(
                select(Evidence)
                .where(Evidence.tenant_id == current_user.tenant_id)
                .order_by(Evidence.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return [
        EvidenceOut(
            id=e.id,
            subject_type=e.subject_type,
            subject_id=e.subject_id,
            sha256=e.sha256,
            content_type=e.content_type,
            size_bytes=e.size_bytes,
            created_at=e.created_at,
            download_url=None,
        )
        for e in rows
    ]


@router.get("/{evidence_id}/verify", response_model=EvidenceIntegrityOut)
async def verify_evidence_integrity_route(
    evidence_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_permission("evidence:read")),
) -> EvidenceIntegrityOut:
    """Recompute the stored object's SHA-256 and compare it with the hash recorded at write time.

    This does not reimplement the check: gds_api.platform_data.evidence_integrity is the engine the agent tool
    verify_evidence_integrity already runs, including the tenant scope check on the storage key, the bounded read and the
    constant-time comparison. The route only exposes it, so the vault and the agent cannot disagree about the same bytes.

    Three outcomes are kept apart deliberately: 200 intact, 200 modified, and 409 for "the object could not be read". A
    missing object is not evidence of integrity, so it must never answer 200.
    """
    from gds_api import platform_data

    result = await platform_data.evidence_integrity(str(evidence_id))
    code = result.get("code")
    if code == "EVIDENCE_NOT_FOUND":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evidence not found")
    if code:
        # Every other refusal means the check could not run. Answering 200 here would claim a verification that never
        # happened.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"cannot verify: {code}: {result.get('error') or 'no reason recorded'}",
        )

    evidence = result["evidence"]
    intact = bool(result.get("intact"))
    return EvidenceIntegrityOut(
        evidence_id=uuid.UUID(str(evidence["id"])),
        subject_type=evidence["subject_type"],
        subject_id=evidence.get("subject_id"),
        intact=intact,
        verdict="intact" if intact else "modified",
        stored_sha256=str(result.get("stored_sha256") or ""),
        measured_sha256=str(result.get("measured_sha256") or ""),
        stored_size_bytes=int(evidence.get("size_bytes") or 0),
        measured_size_bytes=int(result.get("measured_size_bytes") or 0),
        checked_content=str(result.get("checked_content") or ""),
        basis=(
            "SHA-256 recomputed over the stored object bytes and compared in constant time with the hash recorded when "
            "the evidence was written. This is an integrity check, not a signature: no signing key exists here, so it "
            "cannot prove who wrote the bytes."
        ),
    )


@router.get("/{evidence_id}", response_model=EvidenceOut)
async def get_evidence(
    evidence_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_permission("evidence:read")),
    db: AsyncSession = Depends(get_db),
) -> EvidenceOut:
    evidence = await db.get(Evidence, evidence_id)
    if evidence is None or evidence.tenant_id != current_user.tenant_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evidence not found")

    # EDP-008 Part 8 security review finding: without forcing an attachment
    # disposition, a client-supplied content_type (e.g. text/html) would render
    # inline in the browser tab that opens this URL instead of downloading -
    # low practical impact given MinIO is a separate origin from the app (no
    # session/cookie exposure), but a real, easy, standard mitigation regardless.
    download_url = await asyncio.to_thread(
        _client.presigned_get_object,
        settings.minio_evidence_bucket,
        evidence.storage_key,
        timedelta(minutes=15),
        response_headers={"response-content-disposition": "attachment"},
    )
    return EvidenceOut(
        id=evidence.id,
        subject_type=evidence.subject_type,
        subject_id=evidence.subject_id,
        sha256=evidence.sha256,
        content_type=evidence.content_type,
        size_bytes=evidence.size_bytes,
        created_at=evidence.created_at,
        download_url=download_url,
    )


# ---------------------------------------------------------------------------------------------------
# Evidence activity: the chain-of-custody trail.
#
# lib/evidenceActivity.js calls EvidenceActivity.create for every evidence action from five call sites and
# the entity had no store, so every entry was discarded and the forensic timeline rendered "no activity".
# The write swallows its own failure by design (logging must never break the action it records), which is
# why the loss was silent rather than reported.
#
# The table (m149) has a SELECT policy and an INSERT policy and nothing else, so under FORCE RLS neither an
# UPDATE nor a DELETE can match a row. These two routes are the only writers and the only readers.
# ---------------------------------------------------------------------------------------------------

ACTIVITY_ACTIONS = (
    "upload", "view", "download", "export", "share", "verify", "delete",
    "collect", "seal", "transfer", "access_denied", "other",
)

_ACTIVITY_MAX_LIMIT = 500


def activity_hash(row: dict) -> str:
    """sha256 over the canonical fields, so an entry edited by anything that ever gains write access no
    longer matches its own hash.

    The fields are joined in a fixed order with a separator that cannot appear in any of them (\\x1f) and
    every value is rendered as the empty string when absent, so a missing detail and the string "None"
    cannot hash the same. This is per-row tamper evidence, NOT a hash chain: a chain needs one writer and
    a gap-free sequence, and claiming one would overstate what this code does.
    """
    parts = [
        str(row.get("tenant_id") or ""),
        str(row.get("evidence_id") or ""),
        str(row.get("evidence_title") or ""),
        str(row.get("action") or ""),
        str(row.get("actor") or ""),
        str(row.get("actor_type") or ""),
        str(row.get("agent_id") or ""),
        str(row.get("agent_type") or ""),
        str(row.get("incident_type") or ""),
        str(row.get("detail") or ""),
        str(row.get("occurred_at") or ""),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


@router.post("/activity", status_code=status.HTTP_201_CREATED)
async def record_activity(
    body: dict,
    current_user: CurrentUser = Depends(require_permission("evidence:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Append one chain-of-custody entry. The tenant is the caller's, never the body's."""
    action = str(body.get("action") or "").strip().lower()
    if action not in ACTIVITY_ACTIONS:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={
                "reason": "unknown_action",
                "action": action or None,
                "allowed": list(ACTIVITY_ACTIONS),
                "basis": "An action word outside this set would be a free-text field on a custody trail.",
            },
        )

    occurred_at = body.get("occurred_at")
    if occurred_at:
        try:
            occurred_at = datetime.fromisoformat(str(occurred_at).replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail={"reason": "unreadable_occurred_at", "value": str(occurred_at)},
            ) from None
    else:
        occurred_at = datetime.now(timezone.utc)

    row = {
        "tenant_id": str(current_user.tenant_id),
        "evidence_id": body.get("evidence_id"),
        "evidence_title": body.get("evidence_title"),
        "action": action,
        "actor": body.get("actor"),
        "actor_type": body.get("actor_type") or "human",
        "agent_id": body.get("agent_id"),
        "agent_type": body.get("agent_type"),
        "incident_type": body.get("incident_type"),
        "detail": body.get("detail"),
        "occurred_at": occurred_at.isoformat(),
    }
    inserted = (
        await db.execute(
            text(
                """
                INSERT INTO evidence_activity
                    (tenant_id, evidence_id, evidence_title, action, actor, actor_type, agent_id,
                     agent_type, incident_type, detail, occurred_at, content_hash)
                VALUES
                    (:tenant_id, :evidence_id, :evidence_title, :action, :actor, :actor_type, :agent_id,
                     :agent_type, :incident_type, :detail, :occurred_at, :content_hash)
                RETURNING id, occurred_at, recorded_at, content_hash
                """
            ),
            {
                **row,
                "tenant_id": current_user.tenant_id,
                "occurred_at": occurred_at,
                "content_hash": activity_hash(row),
            },
        )
    ).mappings().one()
    await db.commit()
    return {
        "id": str(inserted["id"]),
        **{k: v for k, v in row.items() if k != "tenant_id"},
        "recorded_at": inserted["recorded_at"].isoformat(),
        "content_hash": inserted["content_hash"],
    }


@router.get("/activity")
async def list_activity(
    action: str | None = None,
    actor: str | None = None,
    agent_id: str | None = None,
    incident_type: str | None = None,
    occurred_from: str | None = None,
    occurred_to: str | None = None,
    limit: int = 200,
    current_user: CurrentUser = Depends(require_permission("evidence:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The trail, newest first. Exact matches on the four named fields, a range on the time.

    A range is expressed as two parameters rather than an operator object because the adapter's filter
    vocabulary has no operators for store-served entities, and a page that asked for "since Monday" and was
    handed everything would read as a busy week rather than a broken filter.
    """
    clauses = ["tenant_id = :tenant_id"]
    params: dict = {"tenant_id": current_user.tenant_id, "limit": max(1, min(limit, _ACTIVITY_MAX_LIMIT))}

    for index, (field, value) in enumerate(
        (("action", action), ("actor", actor), ("agent_id", agent_id), ("incident_type", incident_type))
    ):
        if value in (None, ""):
            continue
        clauses.append(f"{field} = :f{index}")
        params[f"f{index}"] = value

    for index, (field, value, operator) in enumerate(
        (("occurred_from", occurred_from, ">="), ("occurred_to", occurred_to, "<=")), start=10
    ):
        if not value:
            continue
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail={"reason": "unreadable_time_bound", "field": field, "value": str(value)},
            ) from None
        clauses.append(f"occurred_at {operator} :t{index}")
        params[f"t{index}"] = parsed

    rows = (
        await db.execute(
            text(
                f"""
                SELECT id, evidence_id, evidence_title, action, actor, actor_type, agent_id, agent_type,
                       incident_type, detail, occurred_at, recorded_at, content_hash
                  FROM evidence_activity
                 WHERE {' AND '.join(clauses)}
                 ORDER BY occurred_at DESC, recorded_at DESC
                 LIMIT :limit
                """
            ),
            params,
        )
    ).mappings().all()

    items = [
        {
            **{k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in row.items()},
            "occurred_at": row["occurred_at"].isoformat() if row["occurred_at"] else None,
            "recorded_at": row["recorded_at"].isoformat() if row["recorded_at"] else None,
        }
        for row in rows
    ]
    return {
        "count": len(items),
        "limit": params["limit"],
        "items": items,
        "basis": "Append-only trail from public.evidence_activity, ordered newest first.",
    }
