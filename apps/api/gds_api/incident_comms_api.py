"""The incident war-room messages, stored where the incident record already keeps its history.

MEASURED 22 Dec 2026. components/incidents/IncidentCommsPanel.jsx is a war-room chat on the incident page. It read
and wrote `IncidentComment`, an entity with no table, so the panel always said "No updates yet. Say something to
the team." and `create()` was discarded with a `.catch(() => {})` - a responder typing into a void during an
incident, with the send button reporting nothing.

A COMMENT IS A TIMELINE ENTRY. incident_timeline already carries the incident's history, is FORCE RLS, and every
entry carries a sha256 of its own canonical content (m115) so an entry edited after the fact stops verifying. A
second comment table would be a second history that no control reads, so a message is written here with
entry_type='comment'.

THE HASH IS NOT OPTIONAL AND NOT A NEW FORMAT. RS.AN-07 counts timeline entries that carry no hash, and the
expression is the one scripts/ops/correlate_findings.py already writes. It is reproduced verbatim in SQL rather
than in Python: the hash covers the row's own id and its microsecond occurred_at, so hashing in Python would
mean computing the timestamp, sending it back, and hoping Postgres stored the same value. One INSERT ... SELECT
generates id and occurred_at in a CTE and hashes exactly what it stores.

WHAT A READER GETS: the comments, oldest first, tenant-predicated. Not the whole timeline - analysis and
containment entries are the incident record, and a chat panel is not the place that reads them.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi import status as http_status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.db import get_db
from gds_api.security import CurrentUser, require_permission

router = APIRouter(prefix="/incidents", tags=["incident-comms"])

MAX_MESSAGE_CHARS = 4000

# The canonical hash, byte for byte as correlate_findings.py writes it. Kept as one constant so a guard test can
# compare it against that script and fail if either drifts.
CONTENT_HASH_SQL = """encode(sha256(convert_to(concat_ws('|', n.id::text, n.incident_id::text,
                       to_char(n.occurred_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US'), n.entry_type,
                       coalesce(n.actor, ''), n.description, coalesce(n.evidence_ref, '')), 'UTF8')), 'hex')"""

_INSERT_SQL = text(
    f"""
    WITH new_entry AS (
        SELECT gen_random_uuid() AS id,
               CAST(:incident_id AS uuid) AS incident_id,
               now() AS occurred_at,
               'comment'::text AS entry_type,
               CAST(:actor AS text) AS actor,
               CAST(:description AS text) AS description,
               NULL::text AS evidence_ref
    )
    INSERT INTO incident_timeline
        (id, tenant_id, incident_id, occurred_at, entry_type, actor, description, evidence_ref,
         content_hash, hashed_at, created_at)
    SELECT n.id, CAST(:tenant_id AS uuid), n.incident_id, n.occurred_at, n.entry_type, n.actor, n.description,
           n.evidence_ref, {CONTENT_HASH_SQL}, now(), now()
      FROM new_entry n
    RETURNING id, incident_id, occurred_at, entry_type, actor, description, content_hash
    """
)

_LIST_SQL = text(
    """
    SELECT id, incident_id, occurred_at, entry_type, actor, description, content_hash
      FROM incident_timeline
     WHERE tenant_id = CAST(:tenant_id AS uuid)
       AND incident_id = CAST(:incident_id AS uuid)
       AND entry_type = 'comment'
     ORDER BY occurred_at ASC, id ASC
     LIMIT :lim
    """
)

_INCIDENT_EXISTS_SQL = text(
    "SELECT 1 FROM incidents WHERE id = CAST(:incident_id AS uuid) AND tenant_id = CAST(:tenant_id AS uuid)"
)


class CommentCreate(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


def _row(row) -> dict:
    out = {}
    for key, value in row.items():
        out[key] = str(value) if isinstance(value, uuid.UUID) else value
    return out


def clean_message(raw: str) -> str:
    """Pure, so the refusal can be tested without a request. Whitespace is not a message: a blank bubble in an
    incident channel reads as a responder having said something."""
    message = (raw or "").strip()
    if not message:
        raise ValueError("message_is_empty")
    if len(message) > MAX_MESSAGE_CHARS:
        raise ValueError("message_too_long")
    return message


@router.get("/{incident_id}/comments")
async def list_comments(
    incident_id: uuid.UUID,
    limit: int = Query(200, ge=1, le=500),
    current_user: CurrentUser = Depends(require_permission("incidents:read")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    rows = (
        await db.execute(
            _LIST_SQL,
            {"tenant_id": str(current_user.tenant_id), "incident_id": str(incident_id), "lim": limit},
        )
    ).mappings().all()
    return {
        "count": len(rows),
        "items": [_row(row) for row in rows],
        "basis": "incident_timeline entries with entry_type='comment', oldest first, tenant-predicated",
    }


@router.post("/{incident_id}/comments", status_code=http_status.HTTP_201_CREATED)
async def post_comment(
    incident_id: uuid.UUID,
    body: CommentCreate,
    current_user: CurrentUser = Depends(require_permission("incidents:write")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The author is the caller, never the body. `author_name` from the client is ignored on purpose: an incident
    record that can name someone else as its author is not a record."""
    try:
        message = clean_message(body.message)
    except ValueError as exc:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail={"reason": str(exc)})

    tenant = str(current_user.tenant_id)
    exists = (
        await db.execute(_INCIDENT_EXISTS_SQL, {"incident_id": str(incident_id), "tenant_id": tenant})
    ).first()
    if exists is None:
        raise HTTPException(
            http_status.HTTP_404_NOT_FOUND,
            detail={"reason": "incident_not_found", "incident_id": str(incident_id)},
        )

    actor = (getattr(current_user, "email", None) or "").strip() or "unknown"
    row = (
        await db.execute(
            _INSERT_SQL,
            {
                "tenant_id": tenant,
                "incident_id": str(incident_id),
                "actor": actor,
                "description": message,
            },
        )
    ).mappings().one()
    await db.commit()
    return {"item": _row(row), "basis": "written to incident_timeline as a hashed entry"}
