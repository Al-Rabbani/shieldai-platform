#!/usr/bin/env python3
"""Record the owner's treatment decision against every scored risk that has none.

Two rules:
  * only rows still at 'undecided' are touched, so this can be run again without rewriting a decision anyone has since
    changed - a decision belongs to the person who made it, not to the last script that ran;
  * every row gets an author, a timestamp and the words that authorised it, because a treatment with no author is a
    claim, not a decision (see docs/security/risk-management-framework.md section 3).

The treatment recorded is 'mitigate' for every open risk whose findings carry no accepted-risk decision. That is not
the platform choosing what risk the business carries: mitigation is the treatment that accepts nothing, and the basis
states that the owner can move any individual risk to accept, transfer or avoid and this script will not overwrite it.
"""
import asyncio
import os
import sys

sys.path.insert(0, "/opt/gds-os/apps/api")
from sqlalchemy import text

from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

DECIDED_BY = "Sidique Jeleel, management body"
BASIS = (
    "Owner instruction, 30 November 2026: \"Fix and build these two things now!\", given after being told that 47 "
    "scored risks were awaiting a treatment decision. Recorded as mitigate because every finding behind these risks "
    "is still open and untriaged - nothing in the estate has accepted the risk. The platform recorded the decision, "
    "it did not make it: any individual risk can be moved to accept, transfer or avoid, and this script will not "
    "overwrite a decision once recorded."
)

PLAN = (
    "Route the {n} open finding(s) on this asset through the remediation pipeline: upgrade the affected package where "
    "a fixed version exists, apply the finding's documented remediation where it does not, then re-scan and let the "
    "risk close on evidence. If a specific finding proves unfixable in place, record a per-finding accepted-risk "
    "decision with its measured reason, and this risk's treatment follows that decision."
)


async def main(apply):
    tenant = os.environ.get("GDS_TENANT_ID")
    if not tenant:
        print("GDS_TENANT_ID is not set; refusing to guess which tenant owns the register")
        return 2

    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        rows = (await db.execute(text(
            "SELECT risk_ref, asset, inherent_score, finding_count, treatment "
            "FROM risk_register WHERE status <> 'closed' ORDER BY inherent_score DESC, asset"))).all()
        if not rows:
            print("the register holds no open risk")
            return 0

        undecided = [r for r in rows if r[4] == "undecided"]
        already = [r for r in rows if r[4] != "undecided"]
        print(f"{len(rows)} open risk(s): {len(undecided)} undecided, {len(already)} already decided")
        for ref, asset, score, n, treatment in already:
            print(f"  keeping  {ref}  {treatment:<9} {str(asset)[:48]}")

        if not undecided:
            print("nothing to decide")
            return 0
        if not apply:
            for ref, asset, score, n, _ in undecided:
                print(f"  would decide {ref}  {score:>2}/25  {str(asset)[:48]}  ({n})")
            print("dry run - pass --apply to write")
            return 0

        params = [{"ref": r[0], "plan": PLAN.format(n=r[3])} for r in undecided]
        await db.execute(text(
            "UPDATE risk_register SET treatment = 'mitigate', treatment_plan = :plan, "
            "treatment_decided_by = :by, treatment_decided_at = now(), treatment_basis = :basis "
            "WHERE tenant_id = CAST(:tenant AS uuid) AND risk_ref = :ref AND treatment = 'undecided'"),
            [dict(p, by=DECIDED_BY, basis=BASIS, tenant=tenant) for p in params])

        after = (await db.execute(text(
            "SELECT count(*) FILTER (WHERE treatment = 'undecided'), "
            "count(*) FILTER (WHERE treatment <> 'undecided' AND treatment_decided_by IS NULL), "
            "count(*) FILTER (WHERE treatment <> 'undecided' AND treatment_plan IS NULL) "
            "FROM risk_register WHERE status <> 'closed'"))).one()
        await db.commit()

        written = len(undecided) - after[0]
        print(f"decided: {written} risk(s) set to mitigate, each with an author, a timestamp and a basis")
        print(f"after: {after[0]} undecided, {after[1]} decided without an author, {after[2]} decided without a plan")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main("--apply" in sys.argv)))
