#!/opt/gds-os/apps/api/venv/bin/python
"""Run the A4 learning pass: measure what past engagements produced, and judge whether it teaches anything.

This is the caller the learning bridge never had. Before it existed, `weights_evidence` produced a
verdict and `autonomy.learning_bridge` could act on one, but nothing joined the two, so no past result
ever changed anything.

WHAT IT DOES
  reads weights_evidence  ->  converts it to measured outcome records  ->  asks the judge
  ->  persists the permitted adjustment to the advisory store

WHAT IT DOES NOT DO
  It does not change the M5 ranking score. target_selection.py carries an explicit invariant - yield
  is reported, never scored - and this script respects it. The adjustment is written to
  /opt/gds-os/target_adjustments.json as ADVISORY, and the live ranking does not read it. Applying it
  to the score is a deliberate decision for the owner, not a side effect of running this.

  With --shadow it does the one thing that makes that decision answerable instead of arguable: it
  ranks the current candidates twice, with and without the prior, and prints both orders plus the
  per-target difference. shadow_rank() is not wired into the scheduler, so the comparison is a report
  and cannot reorder an engagement.

  It also refuses to learn from evidence the judge will not accept: self-referential sources, fewer
  than five grounded samples, or a verdict of not_yet_measurable / inconclusive.

DRY RUN BY DEFAULT. Nothing is written without --apply.

Usage:
    GDS_TENANT_ID=<uuid> learn_from_engagements.py [--apply] [--json]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid

sys.path.insert(0, "/opt/gds-os/apps/api")

from gds_api.autonomy.learning_bridge import learn_from_evidence
from gds_api.autonomy.target_adjustments import load_adjustments, save_adjustments
from gds_api.db import async_session_factory
from gds_api.pentest import target_selection
from gds_api.tenant_binding import bind_tenant


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true",
                        help="persist the adjustment (default is a dry run)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--shadow", action="store_true",
                        help="also rank the targets with and without the learned prior (advisory)")
    args = parser.parse_args()

    tenant_id = uuid.UUID(os.environ["GDS_TENANT_ID"])
    async with async_session_factory() as db:
        await bind_tenant(db, tenant_id)
        evidence = await target_selection.weights_evidence(db, tenant_id=tenant_id)

    # No weights are passed in because none are being changed. The judge is asked what it would
    # permit, and the answer is recorded either way.
    report = learn_from_evidence(evidence, weights={})

    before = load_adjustments()
    written = None
    if args.apply and report.get("learned"):
        written = save_adjustments(report["deltas"], basis=report["reason"])

    # The question the owner still has to answer, answered with numbers instead of opinion.
    shadow = None
    if args.shadow:
        async with async_session_factory() as db:
            await bind_tenant(db, tenant_id)
            entries = await target_selection.candidates(db, tenant_id=tenant_id)
        priors = {host: int(entry.get("adjustment") or 0)
                  for host, entry in load_adjustments().items()}
        shadow = target_selection.shadow_rank(entries, priors)

    if args.json:
        print(json.dumps({
            "verdict": evidence.get("verdict"),
            "basis": evidence.get("basis"),
            "learned": report.get("learned"),
            "reason": report.get("reason"),
            "deltas": report.get("deltas"),
            "decision": report.get("decision"),
            "applied": args.apply,
            "advisory_store_before": before,
            "advisory_store_after": written,
            "shadow": shadow,
        }, default=str, indent=2))
        return 0

    print(f"RANKING VERDICT: {evidence.get('verdict')}")
    print(f"  {evidence.get('basis')}")
    print()
    print(f"LEARNED: {report.get('learned')}")
    print(f"  {report.get('reason')}")

    decision = report.get("decision") or {}
    for entry in decision.get("applied", []):
        print(f"  PERMITTED {entry['choice']}: {entry['delta']:+.3f}")
        print(f"            {entry['reason']}")
    for entry in decision.get("refused", []):
        print(f"  REFUSED   {entry['choice']}: {entry['reason']}")

    if not report.get("learned"):
        print("\nnothing learned; the advisory store is unchanged")
        return 0

    if not args.apply:
        print("\nDRY RUN. Re-run with --apply to persist the advisory adjustment.")
        print(f"  would write: {report.get('deltas')}")
        return 0

    if shadow is not None:
        print("\nRANKING SHADOW (advisory; the live ranking applies nothing)")
        print(f"  live order:  {', '.join(shadow['live_order']) or '(none)'}")
        print(f"  with prior:  {', '.join(shadow['shadow_order']) or '(none)'}")
        print(f"  top would change: {'YES' if shadow['top_would_change'] else 'NO'}")
        for row in shadow["deltas"]:
            print(f"  {row['target']}: {row['live_score']} -> {row['shadow_score']} "
                  f"({row['adjustment']:+d})")

    print(f"\npersisted advisory adjustment to /opt/gds-os/target_adjustments.json")
    print("  NOTE: the live ranking does not read this. Yield is reported, never scored.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
