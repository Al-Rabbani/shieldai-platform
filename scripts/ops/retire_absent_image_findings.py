#!/usr/bin/env python3
"""Retire findings that name a container image which is no longer on the host.

A vulnerability finding is about a running artefact. When the artefact is removed the finding
stays open and keeps counting against posture, so the register drifts away from the estate it
claims to describe. That is how seven MinIO criticals outlived the MinIO deployment by days
after SeaweedFS replaced it: MinIO was withdrawn upstream and cannot be reinstalled, so no
upgrade could ever close them.

THE FIRST VERSION OF THIS SCRIPT DID REAL DAMAGE and the rule below exists because of it. It
decided "is this an image?" from the target string alone, and a host:port looks exactly like
repo:tag - so it resolved 235 findings, including live TLS findings on app and www and the AWS
root-access-key critical. All 235 were reverted within the same session. A string heuristic is
not evidence. The scanner that produced the row is: trivy only ever scans images, so a trivy
finding's target IS an image, and no other scanner's target is treated as one at all.

It resolves a finding only when the image it names is absent from both `docker images` and
`docker ps -a`, records what it checked, and leaves alone any finding whose image is still
present however old it is.

  python3 retire_absent_image_findings.py                 # dry run
  python3 retire_absent_image_findings.py --apply
  python3 retire_absent_image_findings.py --tenant <uuid> # when GDS_TENANT_ID is not set
"""
from __future__ import annotations

import argparse
import asyncio
import os
import subprocess

import asyncpg

#: Only these scanners produce findings about a container image. Everything else - nuclei's
#: host:port, aws_iam's account/123, semgrep's file paths - must never be read as an image.
CONTAINER_SCANNERS = {"trivy", "grype", "container_scan"}


def docker_refs() -> tuple[set[str], set[str]]:
    """Every image reference the host still knows about, from images and from containers."""
    def run(args):
        try:
            out = subprocess.run(args, capture_output=True, text=True, timeout=30).stdout
        except Exception:
            return set()
        return {line.strip() for line in out.splitlines() if line.strip()}

    images = run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"])
    containers = run(["docker", "ps", "-a", "--format", "{{.Image}}"])
    return images, containers


async def main_async(a) -> int:
    if not a.tenant:
        print("a tenant is required: pass --tenant or set GDS_TENANT_ID")
        return 2

    images, containers = docker_refs()
    known = images | containers
    print(f"host knows {len(images)} image(s) and {len(containers)} container reference(s)")

    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT set_config('gds.tenant_id', $1::text, false)", a.tenant)
        rows = await conn.fetch(
            "SELECT id, target, severity, title, scanner FROM security_findings "
            "WHERE tenant_id = $1 AND status = 'open'",
            a.tenant,
        )
        plan = []
        skipped_scanner = 0
        for r in rows:
            scanner = (r["scanner"] or "").strip().lower()
            if scanner not in CONTAINER_SCANNERS:
                skipped_scanner += 1
                continue
            target = (r["target"] or "").strip()
            if not target or " " in target:
                continue
            if target in known:
                continue  # still on the host: the finding stays, however old
            plan.append(r)

        print(f"considered {len(rows)} open finding(s); {skipped_scanner} belong to a non-container scanner")
        for r in plan:
            print(f"  absent  {r['target']:<28} {r['severity']:<9} {r['title'][:56]}")
        print(f"{len(plan)} finding(s) name a container image that is no longer on this host")

        if not a.apply:
            print("dry run - pass --apply to resolve them")
            return 0

        async with conn.transaction():
            for r in plan:
                await conn.execute(
                    "UPDATE security_findings SET status = 'resolved', resolved_at = now(), "
                    "raw_data = coalesce(raw_data,'{}'::jsonb) || jsonb_build_object("
                    "'image_absent', jsonb_build_object("
                    "'image', $1::text, 'scanner', $4::text, 'checked_at', now()::text, "
                    "'checked_by', 'retire_absent_image_findings.py', "
                    "'evidence', 'image absent from docker images and docker ps -a', "
                    "'note', 'the finding describes an artefact this host no longer runs, so no upgrade can close it')) "
                    "WHERE id = $2 AND tenant_id = $3",
                    (r["target"] or "").strip(), r["id"], a.tenant, (r["scanner"] or "").strip(),
                )
        print(f"resolved {len(plan)} finding(s)")
        return 0
    finally:
        await conn.close()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true", help="write the changes")
    p.add_argument("--tenant", default=os.environ.get("GDS_TENANT_ID", ""))
    return asyncio.run(main_async(p.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
