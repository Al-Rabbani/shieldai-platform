"""Record a review handoff after successful defensive finding triage."""

from uuid import UUID, uuid5

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from gds_api.models import PurpleMissionMessage


async def record_triage_handoff(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    mission_id: UUID,
    task_id: UUID,
    result: dict[str, object],
) -> None:
    """Persist a directed review notice in the task's transaction."""
    severity = result.get("severity")
    if (
        result.get("success") is not True
        or result.get("tool") != "triage_finding"
        or result.get("status") != "open"
        or severity not in ("high", "critical")
    ):
        return
    finding_id = result.get("finding_id")
    # security_findings uses integer IDs. The read adapter may serialise them.
    if isinstance(finding_id, str) and finding_id.isascii() and finding_id.isdecimal() and len(finding_id) <= 19:
        finding_id = int(finding_id)
    if type(finding_id) is not int or not 0 < finding_id <= 2**63 - 1:
        return
    await db.execute(
        insert(PurpleMissionMessage)
        .values(
            id=uuid5(task_id, "defensive-triage-review"),
            tenant_id=tenant_id,
            mission_id=mission_id,
            task_id=task_id,
            message_type="triage_review_requested",
            sender_agent="blue_team",
            recipient_agent="incident_response",
            classification="warning",
            content="Review the triage outcome for this open finding.",
            payload={"finding_id": finding_id, "severity": severity},
            evidence_references=[],
            correlation_id=task_id,
        )
        .on_conflict_do_nothing(index_elements=[PurpleMissionMessage.id])
    )
