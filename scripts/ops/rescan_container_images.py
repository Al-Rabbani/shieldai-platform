#!/usr/bin/env python3
"""Re-scan the running container images and reconcile the register against what they carry now.

The 28 Nov rebuild removed every scanner binary from this host, so the container findings in the
register described images the host had already replaced and nothing could re-check them: trivy was
not installed, so a finding could neither be confirmed nor cleared. trivy is back, so this re-scans
each RUNNING image and reconciles rather than only inserting:

  * a vulnerability the image still carries stays open, refreshed with the current versions
  * a vulnerability the image no longer carries is resolved, with the re-scan time and reason

WRITES DIRECTLY WITH ASYNCPG ON PURPOSE. The first version of this script called
scanner_engines.store_findings(db=None, ...); that function needs a SQLAlchemy AsyncSession, so
handed None it did nothing at all while this script happily printed "stored 830". The register
looked unchanged and 22 real criticals were never recorded. A store that cannot fail loudly is
worse than no store, so the writes here are explicit and every one is counted.

  python3 rescan_container_images.py --tenant <uuid>            # dry run
  python3 rescan_container_images.py --tenant <uuid> --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys

import asyncpg

sys.path.insert(0, "/opt/gds-os/apps/api")
from gds_api.scanner_engines import trivy_findings  # noqa: E402

SCANNER = "trivy"
VALID = {"critical", "high", "medium", "low", "info"}


def running_images() -> list[str]:
    out = subprocess.run(
        ["docker", "ps", "--format", "{{.Image}}"], capture_output=True, text=True, timeout=60
    ).stdout
    return sorted({line.strip() for line in out.splitlines() if line.strip()})


async def main_async(a) -> int:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT set_config('gds.tenant_id', $1::text, false)", a.tenant)
        images = running_images()
        if not images:
            print("no running images found")
            return 1
        for image in images:
            findings = await trivy_findings(image)
            titles = [f["title"] for f in findings]
            crit = sum(1 for f in findings if f["severity"] == "critical")
            high = sum(1 for f in findings if f["severity"] == "high")

            stale = await conn.fetch(
                "SELECT id FROM security_findings WHERE tenant_id = $1 AND scanner = $2 "
                "AND target = $3 AND status = 'open' AND NOT (title = ANY($4::text[]))",
                a.tenant, SCANNER, image, titles,
            )
            print(f"{image}: scanned {len(findings)} (critical {crit}, high {high}), "
                  f"stale {len(stale)}")

            if not a.apply:
                continue

            inserted = updated = honoured = 0
            for f in findings:
                sev = str(f.get("severity") or "medium").lower()
                if sev not in VALID:
                    sev = "medium"
                payload = json.dumps({
                    "package": f.get("package"),
                    "installed_version": f.get("installed_version"),
                    "fixed_version": f.get("fixed_version"),
                    "description": f.get("description"),
                    "evidence": f.get("evidence"),
                })
                # Look for a row in ANY status, not just open. A finding a human already triaged to
                # accepted_risk or false_positive must NOT be re-inserted as open: doing so resurrects
                # the decision on every scan and quietly undoes it, which is exactly what happened when
                # this matched open rows only - 62 accepted highs and 5 accepted criticals came back as
                # fresh duplicates. A triage decision has to survive a re-scan.
                # Ask directly whether a triaged row exists, rather than picking one row and hoping
                # it is the triaged one. Ordering by recency can surface a resolved duplicate instead,
                # which made the previous version honour triage only by accident.
                triaged = await conn.fetchval(
                    "SELECT id FROM security_findings WHERE tenant_id = $1 AND scanner = $2 "
                    "AND target = $3 AND title = $4 "
                    "AND status IN ('accepted_risk', 'false_positive') LIMIT 1",
                    a.tenant, SCANNER, image, f["title"],
                )
                if triaged:
                    honoured += 1
                    continue
                existing = await conn.fetchval(
                    "SELECT id FROM security_findings WHERE tenant_id = $1 AND scanner = $2 "
                    "AND target = $3 AND title = $4 AND status = 'open' LIMIT 1",
                    a.tenant, SCANNER, image, f["title"],
                )
                if existing:
                    await conn.execute(
                        "UPDATE security_findings SET severity = $2, details = $3::jsonb "
                        "WHERE id = $1",
                        existing, sev, payload,
                    )
                    updated += 1
                else:
                    await conn.execute(
                        "INSERT INTO security_findings (tenant_id, scanner, title, severity, "
                        "target, cve, details, status, detected_at) VALUES "
                        "($1, $2, $3, $4, $5, $6, $7::jsonb, 'open', now())",
                        a.tenant, SCANNER, f["title"][:250], sev, image, f.get("cve"), payload,
                    )
                    inserted += 1
            if stale:
                await conn.execute(
                    "UPDATE security_findings SET status = 'resolved', resolved_at = now(), "
                    "raw_data = coalesce(raw_data, '{}'::jsonb) || jsonb_build_object("
                    "'rescan', jsonb_build_object('at', now()::text, 'image', $2::text, "
                    "'reason', 'the running image no longer carries this vulnerability')) "
                    "WHERE tenant_id = $1 AND scanner = $3 AND target = $2 AND status = 'open' "
                    "AND NOT (title = ANY($4::text[]))",
                    a.tenant, image, SCANNER, titles,
                )
            print(f"  inserted {inserted}, updated {updated}, resolved {len(stale)}, "
                  f"kept-as-triaged {honoured}")
        # Retire findings for image references that are no longer running. Reconciliation is keyed by
        # the image reference, so replacing a container with a locally built image silently ORPHANS
        # every finding recorded against the old tag: temporal's 244 rows stayed "open" describing an
        # image the host had already replaced, and the register then showed 7 criticals that no longer
        # existed. Resolve them with the reason instead of leaving them to rot.
        running = set(images)
        orphaned = await conn.fetch(
            "SELECT DISTINCT target FROM security_findings WHERE tenant_id = $1 AND scanner = $2 "
            "AND status = 'open' AND NOT (target = ANY($3::text[]))",
            a.tenant, SCANNER, list(running),
        )
        if orphaned:
            print(f"image references no longer running: {[r['target'] for r in orphaned]}")
            if a.apply:
                n = await conn.execute(
                    "UPDATE security_findings SET status = 'resolved', resolved_at = now(), "
                    "raw_data = coalesce(raw_data, '{}'::jsonb) || jsonb_build_object("
                    "'superseded', jsonb_build_object('at', now()::text, "
                    "'reason', 'this image reference is no longer running on the host; the estate "
                    "is tracked against the images that are')) "
                    "WHERE tenant_id = $1 AND scanner = $2 AND status = 'open' "
                    "AND NOT (target = ANY($3::text[]))",
                    a.tenant, SCANNER, list(running),
                )
                print(f"  retired rows for non-running references: {n}")
        if not a.apply:
            print("dry run - pass --apply to write")
        return 0
    finally:
        await conn.close()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--tenant", default=os.environ.get("GDS_TENANT_ID", ""))
    p.add_argument("--apply", action="store_true")
    a = p.parse_args()
    if not a.tenant:
        print("--tenant is required")
        return 2
    return asyncio.run(main_async(a))


if __name__ == "__main__":
    raise SystemExit(main())
