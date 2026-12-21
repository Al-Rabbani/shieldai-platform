#!/usr/bin/env python3
"""Can a page's missing entity be served from a table that already exists under another name?

B24 has 42 shipped entities with no declared table. The obvious cheap fix is an alias: point
`ContainmentAction` at `incident_containment_actions`, `DataCatalog` at `data_inventory`, and so on.
This script asks whether that would be TRUE, by comparing the fields each page expects (the entity
contract the frontend was written against) with the columns the migration actually declares.

An alias is only honest when the table can answer what the page asks. A table that carries four of
fifteen fields renders eleven blanks, and eleven blanks on a security page read as "nothing to report"
- the same defect as a dashboard tile printing zero. So each candidate is scored, and the answer this
script gives is allowed to be "no".

Measured 21 Dec 2026: none of the twelve candidates clears the bar. The tables hold adjacent concepts,
not these ones - `custom_reports` is a saved query (name, columns, filters) and `BoardReport` is a
generated document (period, risk_score, compliance_score, report_content). Recording that is the point:
it stops the cheap fix being attempted a second time, and it makes the 42 a build-or-delete decision
rather than a mapping exercise.

Usage:
    python3 scripts/ops/project_entity_aliases.py           # human table
    python3 scripts/ops/project_entity_aliases.py --json    # the same as JSON
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MIGRATIONS = REPO / "migrations"

# Below this share of the contract, the alias would show more blanks than values.
MIN_COVERAGE = 0.6

# entity -> the table that looked like the same thing, and why. `fields` is what the page actually
# reads, and `fields_source` says where that list came from - the app's own entity schema, or the page
# that reads it. A guessed contract would make this script a measurement of my assumptions.
CANDIDATES: dict[str, dict] = {
    "ContainmentAction": {
        "table": "incident_containment_actions",
        "why_it_looked_alike": "containment actions taken during an incident",
        "fields": ["action_type", "target", "target_type", "target_details", "rationale", "executed_by",
                   "approved_by", "requires_approval", "is_automated", "impact_assessed", "rollback_plan",
                   "rollback_executed", "executed_at", "rolled_back_at", "verification_status"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "the table records what was done (executed, verified, verified_at); the page expects an "
                     "approval workflow (approved_by, requires_approval, verification_status)",
    },
    "DataCatalog": {
        "table": "data_inventory",
        "why_it_looked_alike": "the platform's inventory of data assets",
        "fields": ["name", "description", "catalog_type", "dataset_count", "source_count", "schema_count",
                   "tagged_assets", "last_scan", "data_classifications", "owner", "steward"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "data_inventory inventories database tables one row per table; the page is a catalogue of "
                     "datasets with owners and stewardship",
    },
    "EvidenceLibrary": {
        "table": "finding_evidence",
        "why_it_looked_alike": "the evidence store",
        "fields": ["title", "control_ids", "control_ref", "file_url"],
        "fields_source": "page: components/compliance/EvidenceControlUploader.jsx",
        "same_thing": False,
        "semantics": "finding_evidence holds captured HTTP proof bound to a finding; the page lists uploaded "
                     "compliance artefacts bound to controls",
    },
    "MSSPClientOrganization": {
        "table": "mssp_onboarding_records",
        "why_it_looked_alike": "MSSP client records",
        "fields": ["client_name", "client_domain", "contract_start", "contract_end", "plan", "mrr_usd",
                   "arr_usd", "sla_tier", "sla_response_hours", "managed_cloud_accounts", "managed_agents",
                   "primary_contact_email", "risk_score", "compliance_score", "open_findings"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "mssp_onboarding_records records one provisioning event; the page is the client roster "
                     "with commercial terms and per-client risk",
    },
    "SlackAlertSetting": {
        "table": "webhook_endpoints",
        "why_it_looked_alike": "an alert destination with a severity floor",
        "fields": ["is_enabled", "min_severity", "notify_findings", "notify_incidents", "notify_risk_limits"],
        "fields_source": "page: components/settings/SlackAlertSettingsCard.jsx",
        "same_thing": False,
        "semantics": "webhook_endpoints is a delivery target; the page is a preference row choosing which "
                     "event classes are announced, which the table has no columns for",
    },
    "Organization": {
        "table": "org_settings",
        "why_it_looked_alike": "the tenant's own organisation record",
        "fields": ["name", "display_name", "description", "parent_org_id", "org_type", "industry", "country",
                   "timezone", "owner_id", "admin_ids", "member_count", "risk_score", "compliance_score"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "org_settings is one configuration row for the tenant; the page is an organisation record "
                     "with hierarchy, membership and its own risk and compliance scores",
    },
    "BoardReport": {
        "table": "custom_reports",
        "why_it_looked_alike": "a generated report",
        "fields": ["period", "format", "risk_score", "risk_grade", "compliance_score", "critical_findings",
                   "sla_breached", "report_content", "generated_by", "generated_at", "approved_by", "approved_at"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "custom_reports is a SAVED QUERY (columns, filters, row limit); the page is a generated "
                     "document with a period and measured figures. Same word, different object",
    },
    "CopilotReport": {
        "table": "custom_reports",
        "why_it_looked_alike": "a generated report",
        "fields": ["report_type", "title", "headline", "executive_summary", "key_findings", "risk_score",
                   "risk_grade", "recommendations", "evidence_count", "confidence_score", "audience", "format"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "same as BoardReport: a saved query cannot stand in for a generated narrative",
    },
    "ComplianceEvidenceAudit": {
        "table": "compliance_assessment_history",
        "why_it_looked_alike": "an audit of control evidence",
        "fields": ["occurred_at", "event_type", "framework"],
        "fields_source": "page: pages/compliance/ComplianceAuditLogPage.jsx",
        "same_thing": False,
        "semantics": "compliance_assessment_history stores control status over time; the page is an append-only "
                     "log of evidence events (who did what, when)",
    },
    "LicenseRisk": {
        "table": "component_lifecycle",
        "why_it_looked_alike": "per-component lifecycle and licence posture",
        "fields": ["package_name", "version", "license", "risk_level", "risk_reason", "is_direct", "is_transitive",
                   "eol_date", "is_eol", "replacement"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "component_lifecycle tracks end-of-life dates; the page is licence risk per dependency "
                     "including direct/transitive and a replacement suggestion",
    },
    "OrganizationRiskProfile": {
        "table": "risk_register",
        "why_it_looked_alike": "the organisation's risk posture",
        "fields": ["overall_risk_score", "risk_grade", "cloud_risk", "code_risk", "identity_risk",
                   "compliance_risk", "open_findings", "critical_findings", "sla_breached",
                   "kev_unpatched", "trend", "last_calculated"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "risk_register holds individual risks with likelihood and impact; the page is one computed "
                     "score per domain",
    },
    "NationalThreat": {
        "table": "threat_intel_advisories",
        "why_it_looked_alike": "threat intelligence affecting the estate",
        "fields": ["title", "threat_type", "severity", "origin_country", "threat_actor_name", "targeted_sectors",
                   "campaign_active", "ioc_count", "probability_of_attack_30d", "advisory_ref"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "threat_intel_advisories is keyed on a CVE; the page is a nation-state threat with an "
                     "actor, target sectors and a probability, which the table has no columns for",
    },
    "SBOM": {
        "table": "component_lifecycle",
        "why_it_looked_alike": "the component inventory an SBOM describes",
        "fields": ["total_packages", "vulnerable_packages", "generated_at"],
        "fields_source": "page: pages/code/SBOMDependenciesPage.jsx",
        "same_thing": False,
        "semantics": "component_lifecycle is per-component EOL tracking; the page counts packages and vulnerable "
                     "packages per generated SBOM document",
    },
    "PostureAlertConfig": {
        "table": "drift_alert_configs",
        "why_it_looked_alike": "an alert configuration with an enabled flag",
        "fields": ["is_enabled"],
        "fields_source": "page: components/settings/PostureDropAlertCard.jsx",
        "same_thing": False,
        "semantics": "THE ONE THAT PASSES ON COLUMNS AND STILL MUST BE REFUSED: the page asks whether an alert "
                     "fires when the POSTURE SCORE drops; drift_alert_configs configures CONFIGURATION DRIFT "
                     "alerts. Reading its is_enabled would answer a different question with a confident boolean",
    },
    "SelfHealingEvent": {
        "table": "remediation_plans",
        "why_it_looked_alike": "an automated fix",
        "fields": ["trigger_type", "trigger_source", "asset", "healing_action", "autonomy_level",
                   "was_automated", "before_state", "after_state", "healing_time_seconds", "success",
                   "risk_before", "risk_after"],
        "fields_source": "app entity schema",
        "same_thing": False,
        "semantics": "remediation_plans is a plan with steps; the page is an EVENT with before and after state "
                     "and a healing duration",
    },
}

_CREATE = re.compile(r"CREATE TABLE (?:IF NOT EXISTS )?([a-z_]+)\s*\((.*?)\n\);", re.S | re.I)
_ALTER = re.compile(r"ALTER TABLE (?:IF EXISTS )?([a-z_]+)\s+ADD COLUMN (?:IF NOT EXISTS )?([a-z_]+)", re.I)


def declared_columns() -> dict[str, set[str]]:
    """Every table a migration declares, with the columns from its CREATE body and later ALTERs.

    Reading only CREATE bodies misses a tenant_id added by a later ALTER, which misclassified five
    tables during the B24 projection. The same trap is avoided here.
    """
    tables: dict[str, set[str]] = {}
    for path in sorted(MIGRATIONS.rglob("*.sql")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for name, body in _CREATE.findall(text):
            columns = tables.setdefault(name.lower(), set())
            for line in body.splitlines():
                stripped = line.strip().rstrip(",")
                if not stripped or stripped.startswith(("--", "CONSTRAINT", "PRIMARY", "FOREIGN", "UNIQUE", "CHECK")):
                    continue
                column = stripped.split()[0].strip('"').lower()
                if re.fullmatch(r"[a-z_][a-z0-9_]*", column):
                    columns.add(column)
        for name, column in _ALTER.findall(text):
            tables.setdefault(name.lower(), set()).add(column.lower())
    return tables


def score(entity: str, candidate: dict, columns: dict[str, set[str]]) -> dict:
    table = candidate["table"]
    fields = candidate["fields"]
    present = columns.get(table, set())
    answerable = [f for f in fields if f in present]
    missing = [f for f in fields if f not in present]
    coverage = round(len(answerable) / len(fields), 3) if fields else 0.0
    if table not in columns:
        verdict, reason = "no_table", f"{table} is not declared by any migration"
    elif "tenant_id" not in present:
        verdict, reason = "no_tenant_scope", f"{table} has no tenant_id column, so it cannot be read per tenant"
    elif coverage < MIN_COVERAGE:
        verdict, reason = "too_few_columns", (
            f"{table} answers {len(answerable)} of {len(fields)} fields the page reads "
            f"({coverage:.0%}); the page would render {len(missing)} blanks as 'nothing to report'")
    elif not candidate["same_thing"]:
        verdict, reason = "different_question", candidate["semantics"]
    else:
        verdict, reason = "alias", "columns and meaning both hold"
    return {
        "entity": entity,
        "table": table,
        "table_declared": table in columns,
        "table_has_tenant_id": "tenant_id" in present,
        "why_it_looked_alike": candidate["why_it_looked_alike"],
        "fields_source": candidate["fields_source"],
        "fields_expected": len(fields),
        "fields_answerable": len(answerable),
        "coverage": coverage,
        "missing": missing,
        "verdict": verdict,
        "reason": reason,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    columns = declared_columns()
    results = [score(entity, candidate, columns) for entity, candidate in CANDIDATES.items()]
    results.sort(key=lambda r: -r["coverage"])

    if args.json:
        print(json.dumps({"min_coverage": MIN_COVERAGE, "candidates": results}, indent=2))
        return 0

    print(f"minimum coverage for an alias to be honest: {MIN_COVERAGE:.0%}\n")
    print(f"{'entity':26} {'table':28} {'cov':>5}  verdict")
    for row in results:
        print(f"{row['entity']:26} {row['table']:28} {row['coverage']:5.0%}  {row['verdict']}")
    usable = [r for r in results if r["verdict"] == "alias"]
    print(f"\n{len(usable)} of {len(results)} candidates can serve their page without inventing values")
    by_reason: dict[str, int] = {}
    for row in results:
        by_reason[row["verdict"]] = by_reason.get(row["verdict"], 0) + 1
    print("  rejected: " + ", ".join(f"{k} {v}" for k, v in sorted(by_reason.items()) if k != "alias"))
    for row in results:
        if row["verdict"] == "different_question":
            print(f"\n  closest: {row['entity']} <- {row['table']} ({row['coverage']:.0%} of fields)")
            print(f"    {row['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
