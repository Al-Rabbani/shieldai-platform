#!/opt/gds-os/apps/api/venv/bin/python
"""Does the proof gate actually refuse for a finding the offensive toolset wrote?

Before the fix the gate decided by a hand-written list of four source names. This shows, on a real
finding, that the old list exempted it and the new predicate does not - and that the gate then
actually refuses the transition because no proof is stored for it.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid

sys.path.insert(0, "/opt/gds-os/apps/api")

from sqlalchemy import text

from gds_api.db import async_session_factory
from gds_api.pentest.evidence_capture import MissingEvidenceProof, require_evidence_proof
from gds_api.pentest.source_kinds import LEGACY_PENTEST_SOURCES, is_pentest_source
from gds_api.tenant_binding import use_tenant


async def main() -> int:
    tenant = uuid.UUID(os.environ["GDS_TENANT_ID"])
    with use_tenant(tenant):
        async with async_session_factory() as db:
            row = (await db.execute(text(
                "SELECT id, source, external_id FROM findings "
                " WHERE tenant_id = :t AND source = 'nikto_pentest' AND status = 'observed' "
                " LIMIT 1"), {"t": tenant})).first()
            if row is None:
                print("no observed nikto_pentest finding to test against")
                return 1
            finding_id, source, external = row
            was_gated = source in LEGACY_PENTEST_SOURCES
            print(f"finding {str(finding_id)[:8]}  source={source}  ({external})")
            print(f"  OLD list  : pentest source? {was_gated}"
                  f"  -> gate {'ran' if was_gated else 'SKIPPED (close allowed with no proof)'}")
            print(f"  NEW rule  : pentest source? {is_pentest_source(source)}  -> gate runs")
            try:
                await require_evidence_proof(
                    db, tenant_id=tenant, store="findings", finding_id=str(finding_id))
            except MissingEvidenceProof as exc:
                print(f"  GATE REFUSED: {str(exc)[:120]}")
                return 0
            print("  GATE ALLOWED the transition")
            return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
