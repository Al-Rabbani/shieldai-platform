"""The caller's own organisation and onboarding record - and the client list isolation forbids.

MEASURED 23 Dec 2026. OrganizationManagementPage listed Organization and MSSPClientOrganization; neither had a
store, so the org card and the client table were always empty.

WHAT THESE TESTS HOLD:
  - the surfaces read the caller's own rows only, because 011_rls_tenants and 030_mssp_onboarding_rls force
    exactly that: a provider cannot enumerate clients from a tenant-bound session;
  - client_name is the caller's own organisation, never a guessed one;
  - mrr_usd, risk_score, status and integrations_count are null because nothing records them, and the page
    cannot divide a null MRR or colour a score of zero as though it were measured;
  - isolation_verified is reported as measured true/false, and its evidence travels with it;
  - member_count is a real count of the users the tenant can see.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

from gds_api import organization_api as api  # noqa: E402

PAGE = ROOT / "apps" / "web" / "src" / "pages" / "dashboards" / "OrganizationManagementPage.jsx"
ADAPTER = ROOT / "apps" / "web" / "src" / "api" / "base44Client.js"
MIGRATIONS = ROOT / "migrations" / "security_isolation"


def _org(**overrides):
    row = {
        "id": "77777777-7777-7777-7777-777777777777",
        "name": "Global Digital Security",
        "display_name": "GDS",
        "plan_tier": "enterprise",
        "subscription_status": "active",
        "onboarding_status": "complete",
        "onboarded_at": dt.datetime(2026, 12, 20, 10, 0, tzinfo=dt.timezone.utc),
        "services_provisioned": ["monitoring", "vulnerability_management"],
        "sla_tier": "premium",
    }
    row.update(overrides)
    return api.organization_row(row, 12)


def _client(**overrides):
    row = {
        "id": "88888888-8888-8888-8888-888888888888",
        "plan_tier": "enterprise",
        "sla_tier": "premium",
        "services_provisioned": '["monitoring", "compliance_reporting"]',
        "isolation_verified": True,
        "isolation_evidence": {"findings": {"other_tenants_rows_invisible": 152056}},
        "baseline": {"findings": 3},
        "performed_by": "gds-copilot",
        "performed_at": dt.datetime(2026, 12, 20, 10, 5, tzinfo=dt.timezone.utc),
    }
    row.update(overrides)
    return api.client_row(row, "Global Digital Security")


def test_the_organisation_reports_its_real_plan_and_onboarding_state():
    row = _org()
    assert row["name"] == "Global Digital Security"
    assert (row["plan"], row["status"], row["sla_tier"]) == ("enterprise", "complete", "premium")
    assert row["services_provisioned"] == ["monitoring", "vulnerability_management"]
    assert row["member_count"] == 12
    assert row["onboarded_at"].startswith("2026-12-20T10:00")


def test_nothing_invents_an_integration_count_or_a_risk_score():
    row = _org()
    assert row["integrations_count"] is None
    assert row["risk_score"] is None


def test_the_client_row_names_the_callers_own_organisation_only():
    """030_mssp_onboarding_rls means the only client row a session can read is its own."""
    assert _client()["client_name"] == "Global Digital Security"
    assert _client()["client_name"] is not None


def test_billing_and_risk_are_null_because_nothing_records_them():
    row = _client()
    assert row["mrr_usd"] is None
    assert row["risk_score"] is None
    assert row["status"] is None


def test_isolation_is_reported_as_measured_and_keeps_its_evidence():
    row = _client()
    assert row["isolation_verified"] is True
    assert row["isolation_evidence"]["findings"]["other_tenants_rows_invisible"] == 152056
    assert _client(isolation_verified=False)["isolation_verified"] is False
    assert _client(isolation_verified=None)["isolation_verified"] is None


def test_a_jsonb_string_of_services_is_parsed_and_a_bad_one_does_not_raise():
    assert _client()["services_provisioned"] == ["monitoring", "compliance_reporting"]
    assert api._services("not json") == []
    assert api._services(None) == []


def test_the_isolation_policies_this_relies_on_still_exist():
    """If either policy is ever widened, the claim that this session reads only its own row becomes false."""
    tenants = (MIGRATIONS / "011_rls_tenants.sql").read_text(encoding="utf-8")
    onboarding = (MIGRATIONS / "030_mssp_onboarding_rls.sql").read_text(encoding="utf-8")
    assert "USING (id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)" in tenants
    assert "tenant_id = (NULLIF(current_setting('gds.tenant_id'::text, true), ''::text))::uuid" in onboarding
    assert "FORCE ROW LEVEL SECURITY" in tenants and "FORCE ROW LEVEL SECURITY" in onboarding


def test_the_routes_are_tenant_bound():
    body = (ROOT / "apps" / "api" / "gds_api" / "organization_api.py").read_text(encoding="utf-8").split('"""', 2)[2]
    assert "FROM tenants" in body and "WHERE id = CAST(:tenant AS uuid)" in body
    assert "FROM mssp_onboarding_records r" in body
    assert "WHERE r.tenant_id = CAST(:tenant AS uuid)" in body


def test_the_page_cannot_divide_a_null_mrr_or_colour_a_zero_score():
    page = PAGE.read_text(encoding="utf-8")
    assert 'typeof c.mrr_usd === "number"' in page
    assert "(c.mrr_usd / 1000).toFixed(0)" not in page.replace('typeof c.mrr_usd === "number" ? `$${(c.mrr_usd / 1000).toFixed(0)}K` : "—"', "")
    assert 'typeof org.risk_score === "number"' in page
    assert "Risk not recorded" in page
    assert "This session can read only its own organisation" in page


def test_the_entities_are_mapped_to_the_routes_that_serve_them():
    adapter = re.sub(r"/\*.*?\*/", "", ADAPTER.read_text(encoding="utf-8"), flags=re.S)
    assert "Organization: { path: '/organization/self' }" in adapter
    assert "MSSPClientOrganization: { path: '/organization/onboarding-records' }" in adapter
