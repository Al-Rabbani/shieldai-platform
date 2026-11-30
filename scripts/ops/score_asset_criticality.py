#!/usr/bin/env python3
"""Score every cloud asset with a criticality tier and the rule that produced it.

Deterministic by design: the same asset always scores the same way, so a tier can be re-derived and argued with
rather than trusted. See docs/security/asset-criticality-rules.md.
"""
import asyncio, os, sys
sys.path.insert(0, "/opt/gds-os/apps/api")
from sqlalchemy import text
from gds_api.db import async_session_factory
from gds_api.tenant_binding import bind_tenant

BASE = {
    "identity": ("critical", "control plane: holds the identity the estate trusts"),
    "account": ("critical", "control plane: the account everything else lives in"),
    "organisation": ("critical", "control plane: the organisation boundary"),
    "subscription": ("critical", "control plane: the subscription boundary"),
    "security_group": ("high", "boundary: its rules decide what is reachable"),
    "firewall": ("high", "boundary: its rules decide what is reachable"),
    "gateway": ("high", "boundary: traffic enters or leaves through it"),
    "network": ("medium", "structural: shapes the network without granting access"),
    "subnet": ("medium", "structural: shapes the network without granting access"),
    "region": ("medium", "structural: a placement boundary"),
}
ORDER = ["low", "medium", "high", "critical"]


def score(category, exposed):
    cat = (category or "").strip().lower()
    if cat in BASE:
        tier, why = BASE[cat]
    else:
        tier, why = "medium", f"unclassified category '{cat or 'none'}': unmeasured, not assumed safe"
    if exposed is True and tier != "critical":
        tier = ORDER[ORDER.index(tier) + 1]
        why += "; raised one tier because the asset is known to be internet-exposed"
    return tier, why


async def main(apply):
    async with async_session_factory() as db:
        await bind_tenant(db, os.environ["GDS_TENANT_ID"])
        rows = (await db.execute(text(
            "SELECT id, coalesce(normalized_category, provider_category), internet_exposure_known "
            "FROM cloud_assets"))).all()
        if not rows:
            print("no cloud assets to score"); return
        plan = []
        for rid, cat, exposed in rows:
            tier, why = score(cat, exposed)
            plan.append({"i": rid, "t": tier, "r": why})
        counts = {}
        for p in plan:
            counts[p["t"]] = counts.get(p["t"], 0) + 1
        print(f"{len(plan)} assets scored: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        if not apply:
            print("dry run - pass --apply to write"); return
        await db.execute(text(
            "UPDATE cloud_assets SET criticality_tier = :t, criticality_rationale = :r, "
            "criticality_scored_at = now() WHERE id = :i"), plan)
        await db.commit()
        print(f"wrote {len(plan)} rows")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
