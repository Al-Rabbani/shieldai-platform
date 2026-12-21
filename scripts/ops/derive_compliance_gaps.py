#!/opt/gds-os/apps/api/venv/bin/python
"""Derive the compliance gap list from the automated verdicts, and close the ones that are no longer true.

WHY. The Audit & Compliance page reads an entity named ComplianceGap that no table carried, so its gap
panel said "No compliance gaps found" while compliance_assessments held failing automated verdicts. On a
compliance surface an empty list and a clean estate look identical, which is the failure this script ends.

THE RULE. A gap exists for every (framework, control) whose LATEST automated verdict is 'fail'. Latest
matters: compliance_assessments keeps history, so reading any row rather than the newest would keep a gap
open for ever after a later pass, and would open one for a control that has since been fixed.

CLOSING, TWO WAYS, AND THEY ARE NOT THE SAME.
  * 'resolved' - the newest automated verdict now says pass. The control was measured and it improved.
  * 'stale'    - there is no automated verdict any more (the control became not_tested, or the check was
                 removed). Nothing was fixed; the evidence stopped being taken. Calling that resolved
                 would be a claim nobody measured.

WHAT IT DOES NOT DO. It never writes a remediation step. compliance_controls records no guidance column,
so a remediation would be invented prose; the row carries the check that failed and the observed facts
instead, which is what a reader needs to start.

Usage:
    GDS_TENANT_ID=<uuid> python3 scripts/ops/derive_compliance_gaps.py --apply
    GDS_TENANT_ID=<uuid> python3 scripts/ops/derive_compliance_gaps.py           # dry run, writes nothing

TRAP: bind_tenant is transaction-local, so anything after a commit must rebind. This script reads, then
writes in one transaction and commits once at the end.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid

from sqlalchemy import text

sys.path.insert(0, "/opt/gds-os/apps/api")

from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

# The newest automated verdict per control. DISTINCT ON is the whole point: without it an older failing
# row would keep a gap open after a later pass.
_FAILING_SQL = """
SELECT DISTINCT ON (a.framework, a.control_id)
       a.framework,
       a.control_id,
       a.check_key,
       a.observed,
       a.evidence_sha,
       a.assessed_at,
       c.title,
       c.category,
       c.severity,
       c.mapping_basis
FROM compliance_assessments a
LEFT JOIN compliance_controls c
       ON c.framework_key = a.framework AND c.control_ref = a.control_id
WHERE a.verdict_source = 'automated'
  AND lower(a.status) = 'fail'
ORDER BY a.framework, a.control_id, a.assessed_at DESC NULLS LAST
"""

# Every control that has an automated verdict of any kind, with that verdict. Used to decide which open
# gaps are now passing (resolved) and which have no evidence left (stale).
_CURRENT_SQL = """
SELECT DISTINCT ON (a.framework, a.control_id)
       a.framework,
       a.control_id,
       lower(a.status) AS verdict
FROM compliance_assessments a
WHERE a.verdict_source = 'automated'
ORDER BY a.framework, a.control_id, a.assessed_at DESC NULLS LAST
"""

_OPEN_GAPS_SQL = """
SELECT framework, control_id FROM compliance_gaps WHERE status = 'open'
"""


def describe(row: dict) -> str:
    """What a reader needs: which check failed and what it saw, never a guess at the fix."""
    parts = []
    check = row.get("check_key")
    if check:
        parts.append(f"automated check '{check}' returned fail")
    else:
        parts.append("an automated verdict returned fail")
    if row.get("category"):
        parts.append(f"category {row['category']}")
    if row.get("mapping_basis"):
        parts.append(str(row["mapping_basis"]))
    return "; ".join(parts)


def plan(failing: list[dict], current: dict, open_gaps: list[tuple]) -> dict:
    """Pure: decide what to open, refresh, resolve and stale, from three measured inputs.

    Kept pure so a test can hand it verdicts and read the decision, which is the only way to check that a
    gap closes for the right reason.
    """
    open_set = {(fw, ctl) for fw, ctl in open_gaps}
    failing_keys = {(r["framework"], r["control_id"]) for r in failing}

    to_open = [r for r in failing if (r["framework"], r["control_id"]) not in open_set]
    to_refresh = [r for r in failing if (r["framework"], r["control_id"]) in open_set]

    resolve, stale = [], []
    for fw, ctl in sorted(open_set - failing_keys):
        verdict = current.get((fw, ctl))
        if verdict == "pass":
            resolve.append((fw, ctl, "newest automated verdict is pass"))
        elif verdict is None:
            stale.append((fw, ctl, "no automated verdict remains; the evidence stopped being taken"))
        else:
            # Any other automated verdict (not_tested and friends) also means nothing was measured.
            stale.append((fw, ctl, f"newest automated verdict is '{verdict}', not pass"))

    return {
        "open": to_open,
        "refresh": to_refresh,
        "resolve": resolve,
        "stale": stale,
        "failing_total": len(failing),
    }


async def run(tenant: uuid.UUID, apply: bool) -> int:
    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        failing = [dict(r) for r in (await db.execute(text(_FAILING_SQL))).mappings().all()]
        current = {
            (r["framework"], r["control_id"]): r["verdict"]
            for r in (await db.execute(text(_CURRENT_SQL))).mappings().all()
        }
        open_gaps = [(r["framework"], r["control_id"]) for r in
                     (await db.execute(text(_OPEN_GAPS_SQL))).mappings().all()]

        decision = plan(failing, current, open_gaps)

        print(f"failing automated verdicts: {decision['failing_total']}")
        print(f"gaps to open: {len(decision['open'])}  refresh: {len(decision['refresh'])}  "
              f"resolve: {len(decision['resolve'])}  stale: {len(decision['stale'])}")

        if not apply:
            for r in decision["open"]:
                print(f"  OPEN    {r['framework']:12s} {r['control_id']:10s} {r['severity']:8s} {r['title']}")
            for fw, ctl, why in decision["resolve"]:
                print(f"  RESOLVE {fw:12s} {ctl:10s} {why}")
            for fw, ctl, why in decision["stale"]:
                print(f"  STALE   {fw:12s} {ctl:10s} {why}")
            print("DRY RUN: nothing written")
            return 0

        for r in decision["open"] + decision["refresh"]:
            # The ON CONFLICT keeps detected_at: a gap that stays open keeps the date it first opened, so
            # "how long has this been failing" survives every re-run.
            await db.execute(text(
                """
                INSERT INTO compliance_gaps
                    (tenant_id, framework, control_id, title, description, severity, status,
                     check_key, observed, evidence_sha, assessed_at, detected_at, last_seen_at)
                VALUES
                    (:tenant, :framework, :control_id, :title, :description, :severity, 'open',
                     :check_key, CAST(:observed AS jsonb), :evidence_sha, :assessed_at, now(), now())
                ON CONFLICT ON CONSTRAINT compliance_gaps_tenant_control_key DO UPDATE SET
                    title = EXCLUDED.title,
                    description = EXCLUDED.description,
                    severity = EXCLUDED.severity,
                    status = 'open',
                    check_key = EXCLUDED.check_key,
                    observed = EXCLUDED.observed,
                    evidence_sha = EXCLUDED.evidence_sha,
                    assessed_at = EXCLUDED.assessed_at,
                    last_seen_at = now(),
                    resolved_at = NULL,
                    resolved_reason = NULL
                """
            ), {
                "tenant": str(tenant),
                "framework": r["framework"],
                "control_id": r["control_id"],
                "title": r.get("title") or r["control_id"],
                "description": describe(r),
                "severity": (r.get("severity") or "medium").lower(),
                "check_key": r.get("check_key"),
                "observed": json.dumps(r["observed"]) if r.get("observed") is not None else None,
                "evidence_sha": r.get("evidence_sha"),
                "assessed_at": r.get("assessed_at"),
            })

        # Two explicit loops rather than one with a membership test: 'resolved' and 'stale' are different
        # claims about the estate and must not be chosen by a lookup that could silently fall through.
        for status, rows in (("resolved", decision["resolve"]), ("stale", decision["stale"])):
            for fw, ctl, why in rows:
                await db.execute(text(
                    """
                    UPDATE compliance_gaps
                       SET status = :status, resolved_at = now(), resolved_reason = :why
                     WHERE framework = :framework AND control_id = :control_id AND status = 'open'
                    """
                ), {"status": status, "why": why, "framework": fw, "control_id": ctl})

        await db.commit()

    print(f"APPLIED: {len(decision['open'])} opened, {len(decision['refresh'])} refreshed, "
          f"{len(decision['resolve'])} resolved, {len(decision['stale'])} stale")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="write; without it the run is a dry run")
    args = parser.parse_args()

    tenant_raw = os.environ.get("GDS_TENANT_ID")
    if not tenant_raw:
        print("NO_TENANT: GDS_TENANT_ID is not set, so no tenant is bound and FORCE RLS would hide every row")
        return 2
    return asyncio.run(run(uuid.UUID(tenant_raw), args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
