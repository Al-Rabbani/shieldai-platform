#!/opt/gds-os/apps/api/venv/bin/python
"""Generate the board pack for the current period from figures the platform already measures.

WHY THIS EXISTS. The executive dashboard's Board Reports panel asked for an entity called BoardReport
that no table carried, so it rendered "not available on this platform yet". It could not be aliased to
custom_reports either: that table is a SAVED QUERY and a board report is a GENERATED DOCUMENT (0 of 12
fields in common, measured by scripts/ops/project_entity_aliases.py).

The pack is not written by hand and nothing in it is typed. Two measured sources feed it:
  * score_from_counts() over security_findings - the same function and the same _COUNT_SQL that answer
    the dashboard's risk tile, so the pack cannot disagree with the dashboard it summarises;
  * the automated compliance verdicts (compliance_assessments where verdict_source='automated'), scored
    with compliance_api.score_of, which is the same arithmetic the compliance page uses.

WHAT IS DELIBERATELY ABSENT. sla_breached stays NULL and the reason is written into the pack, because
sla_due_at exists only in the base schema and no table records a breach event. A zero there would read
as "nothing breached", which is a claim nobody measured.

A REGENERATED PACK UPDATES ITS ROW. board_reports is unique on (tenant_id, period), so running this
twice in a month cannot produce two December packs that disagree and cannot be ordered.

Usage (cron):
    GDS_TENANT_ID=<uuid> python3 scripts/ops/generate_board_reports.py
    python3 scripts/ops/generate_board_reports.py --period 2026-12   # regenerate a named period
    python3 scripts/ops/generate_board_reports.py --dry-run          # print the pack, write nothing

TRAP, learned the hard way elsewhere on this platform: bind_tenant sets gds.tenant_id
transaction-locally, so a commit drops it. This script reads, then commits once at the end; anything
added after that commit must re-bind or it will silently see zero rows under FORCE RLS.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timezone

from sqlalchemy import text

sys.path.insert(0, "/opt/gds-os/apps/api")

from gds_api.compliance_api import score_of
from gds_api.db import async_session_factory
from gds_api.executive_risk_api import HIGH_EPSS, STALE_DAYS, _COUNT_SQL, score_from_counts
from gds_api.tenant_binding import bind_tenant

GENERATED_BY = "scripts/ops/generate_board_reports.py"

# The compliance half of the pack. Only AUTOMATED verdicts count, because a manual row is an assertion
# and this pack exists to carry measurements. A framework with no automated verdict is absent from the
# average rather than counted as zero.
_COMPLIANCE_SQL = """
SELECT
  count(*) FILTER (WHERE verdict_source = 'automated' AND lower(status) = 'pass') AS passing,
  count(*) FILTER (WHERE verdict_source = 'automated' AND lower(status) = 'fail') AS failing,
  count(*) FILTER (WHERE verdict_source = 'automated'
                     AND lower(status) NOT IN ('pass', 'fail'))                  AS not_tested,
  count(DISTINCT framework) FILTER (WHERE verdict_source = 'automated')          AS frameworks_assessed
FROM compliance_assessments
"""


def period_of(when: datetime | None = None) -> str:
    return (when or datetime.now(timezone.utc)).strftime("%Y-%m")


def build_report(counts: dict, compliance: dict, period: str) -> dict:
    """The pack, from the two measured sources. Pure: no database, no clock, no tenant.

    Kept pure so a test can hand it counts and read the pack, which is the only way to check that the
    figures in a board document are the figures the platform measured.
    """
    scored = score_from_counts(counts)
    passing = int(compliance.get("passing") or 0)
    failing = int(compliance.get("failing") or 0)
    compliance_score = score_of(passing, failing)

    unavailable = {
        "sla_breached": (
            "not measured: sla_due_at exists only in the base schema and no table records a breach "
            "event, so any number here would be invented"
        ),
    }
    if passing + failing == 0:
        unavailable["compliance_score"] = (
            "no automated control verdict exists yet, so the average would be a division by zero; "
            "the column is NULL rather than 0%"
        )

    return {
        "period": period,
        "format": "json",
        "risk_score": scored["overall_score"],
        "risk_grade": scored["grade"],
        "compliance_score": compliance_score if passing + failing else None,
        "critical_findings": int(counts.get("critical") or 0),
        "sla_breached": None,
        "report_content": {
            "risk": {
                "score": scored["overall_score"],
                "grade": scored["grade"],
                "trend": scored["trend"],
                "score_delta": scored["score_delta"],
                "penalties": scored["penalties"],
                "freshness_bonus": scored["freshness_bonus"],
                "policy": scored["policy"],
            },
            "findings": {
                "open_total": int(counts.get("open_total") or 0),
                "critical": int(counts.get("critical") or 0),
                "high": int(counts.get("high") or 0),
                "medium": int(counts.get("medium") or 0),
                "low": int(counts.get("low") or 0),
                "kev_open": int(counts.get("kev_open") or 0),
                "high_epss": int(counts.get("high_epss") or 0),
                "internet_exposed": int(counts.get("internet_exposed") or 0),
                "stale": int(counts.get("stale") or 0),
                "new_7d": int(counts.get("new_7d") or 0),
                "resolved_7d": int(counts.get("resolved_7d") or 0),
                "mean_age_days": counts.get("mean_age_days"),
            },
            "compliance": {
                "score": compliance_score if passing + failing else None,
                "passing": passing,
                "failing": failing,
                "not_tested": int(compliance.get("not_tested") or 0),
                "frameworks_assessed": int(compliance.get("frameworks_assessed") or 0),
                "basis": "automated verdicts only; manual rows are assertions and are excluded",
            },
            "unavailable": unavailable,
            "sources": {
                "risk_and_findings": "security_findings via executive_risk_api._COUNT_SQL",
                "compliance": "compliance_assessments where verdict_source = 'automated'",
                "generated_by": GENERATED_BY,
            },
        },
    }


async def generate(tenant: uuid.UUID, period: str, dry_run: bool) -> int:
    async with async_session_factory() as db:
        await bind_tenant(db, tenant)
        counts = (await db.execute(
            text(_COUNT_SQL), {"high_epss": HIGH_EPSS, "stale_days": STALE_DAYS}
        )).mappings().one()
        compliance = (await db.execute(text(_COMPLIANCE_SQL))).mappings().one()

        pack = build_report(dict(counts), dict(compliance), period)

        if dry_run:
            print(json.dumps(pack, indent=2, default=str))
            print("DRY RUN: nothing written")
            return 0

        # One statement, so the row is written and the binding cannot die between a read and a commit.
        row = (await db.execute(text(
            """
            INSERT INTO board_reports
                (tenant_id, period, format, risk_score, risk_grade, compliance_score,
                 critical_findings, sla_breached, report_content, generated_by, generated_at)
            VALUES
                (:tenant, :period, :format, :risk_score, :risk_grade, :compliance_score,
                 :critical, NULL, CAST(:content AS jsonb), :generated_by, now())
            ON CONFLICT ON CONSTRAINT board_reports_tenant_period_key DO UPDATE SET
                format = EXCLUDED.format,
                risk_score = EXCLUDED.risk_score,
                risk_grade = EXCLUDED.risk_grade,
                compliance_score = EXCLUDED.compliance_score,
                critical_findings = EXCLUDED.critical_findings,
                report_content = EXCLUDED.report_content,
                generated_by = EXCLUDED.generated_by,
                generated_at = now()
            RETURNING id, period, risk_score, risk_grade, compliance_score, generated_at
            """
        ), {
            "tenant": str(tenant),
            "period": pack["period"],
            "format": pack["format"],
            "risk_score": pack["risk_score"],
            "risk_grade": pack["risk_grade"],
            "compliance_score": pack["compliance_score"],
            "critical": pack["critical_findings"],
            "content": json.dumps(pack["report_content"]),
            "generated_by": GENERATED_BY,
        })).mappings().one()
        await db.commit()

    print("BOARD REPORT %s: risk=%s (%s) compliance=%s critical=%s generated_at=%s" % (
        row["period"], row["risk_score"], row["risk_grade"], row["compliance_score"],
        pack["critical_findings"], row["generated_at"].isoformat()))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--period", default=None, help="YYYY-MM; defaults to the current month")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    tenant_raw = os.environ.get("GDS_TENANT_ID")
    if not tenant_raw:
        print("NO_TENANT: GDS_TENANT_ID is not set, so no tenant is bound and FORCE RLS would hide every row")
        return 2
    return asyncio.run(generate(uuid.UUID(tenant_raw), args.period or period_of(), args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
