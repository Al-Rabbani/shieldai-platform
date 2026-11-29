"""B40: collect control evidence automatically, where the data actually exists.

The assessor decides pass or fail from a measurement and leaves the observed values on the assessment
row. That is a VERDICT, not evidence: nothing preserved what was measured at the moment a control
passed, so a later read of the register can state that a control passes without being able to show what
it passed on. An auditor asking "prove TLS was enforced on 29 November" had no artifact to pull.

This snapshots, for every measured control, a canonical JSON artifact of the measurement itself -
framework, control, collector, the basis it claims, the observed values, the assessment time and the
assessor's own evidence hash - and stores it through the SAME evidence writer the rest of the platform
uses, so it lands in the object store with a SHA-256 and is retrievable through the existing evidence
API. Subject is compliance_control/<assessment id>.

IDEMPOTENT BY CONTENT HASH: a control whose observation has not changed is not re-uploaded, so a daily
run does not pile 141 near-identical objects a day. A control whose observation DID change gets a new
artifact, because evidence of a different measurement is genuinely different evidence.

Deliberately NOT covered: the 145 controls with no collector. There is no observation to snapshot, and
manufacturing a document for them is the fake evidence this exists to prevent.
"""
import asyncio
import hashlib
import json
import os
import sys
import uuid

from sqlalchemy import select, text

from gds_api.db import async_session_factory
from gds_api.evidence import create_evidence
from gds_api.models import Evidence
from gds_api.tenant_binding import bind_tenant

SUBJECT_TYPE = "compliance_control"


async def main() -> None:
    tenant_id = uuid.UUID(os.environ["GDS_TENANT_ID"])
    user_id = uuid.UUID(os.environ["GDS_ASSESSMENT_PRINCIPAL_ID"])

    created = unchanged = 0
    async with async_session_factory() as db:
        await bind_tenant(db, tenant_id)
        rows = (await db.execute(text("""
            SELECT id, framework, control_id, control_name, status, check_key,
                   collector, observed, assessment_date, evidence_sha
            FROM compliance_assessments
            WHERE check_key IS NOT NULL AND check_key <> ''
              AND status IN ('pass', 'fail')
            ORDER BY framework, control_id
        """))).mappings().all()

        if not rows:
            print("no measured controls found - run assess_compliance.py first")
            return

        for r in rows:
            artifact = {
                "framework": r["framework"],
                "control_id": r["control_id"],
                "control_name": r["control_name"],
                "verdict": r["status"],
                "collector": r["check_key"],
                "collector_class": r["collector"],
                "observed": r["observed"],
                "assessed_at": r["assessment_date"].isoformat() if r["assessment_date"] else None,
                "assessor_evidence_sha": r["evidence_sha"],
                "evidence_format": "gds-control-evidence/v1",
            }
            content = json.dumps(artifact, sort_keys=True, separators=(",", ":")).encode()
            digest = hashlib.sha256(content).hexdigest()

            existing = (await db.execute(
                select(Evidence).where(
                    Evidence.subject_type == SUBJECT_TYPE,
                    Evidence.subject_id == str(r["id"]),
                ).order_by(Evidence.created_at.desc()).limit(1)
            )).scalars().first()

            if existing is not None and existing.sha256 == digest:
                unchanged += 1
                continue

            await create_evidence(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                subject_type=SUBJECT_TYPE,
                subject_id=str(r["id"]),
                content=content,
                content_type="application/json",
                filename=f"{r['framework']}-{r['control_id']}-evidence.json",
            )
            created += 1

        await db.commit()

    total = created + unchanged
    print(f"control evidence: {total} measured controls, {created} stored, {unchanged} unchanged")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:  # noqa: BLE001 - surfaced, never swallowed
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
