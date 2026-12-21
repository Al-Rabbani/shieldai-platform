"""A board pack is worth reading only if every figure in it was measured.

The Board Reports panel asked for an entity no table carried, so it showed "not available on this
platform yet" beside figures the platform already measures. board_reports (m146) and
scripts/ops/generate_board_reports.py close it: the pack is computed from security_findings through the
same score_from_counts() the dashboard tile uses, and from the automated compliance verdicts through the
same score_of() the compliance page uses. Two different formulas for one number is how a board pack
starts disagreeing with the dashboard it summarises.
"""
from __future__ import annotations

import importlib.util
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MIGRATION = REPO / "migrations" / "security_isolation" / "m146_board_reports.sql"
GENERATOR = REPO / "scripts" / "ops" / "generate_board_reports.py"
CRONTAB = REPO / "config" / "cron" / "root.crontab"


def _generator():
    spec = importlib.util.spec_from_file_location("generate_board_reports", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gen():
    return _generator()


COUNTS = {
    "open_total": 40, "critical": 6, "high": 12, "medium": 15, "low": 7,
    "kev_open": 2, "high_epss": 4, "internet_exposed": 9, "stale": 11,
    "new_7d": 5, "resolved_7d": 9, "accepted_risk": 1, "accepted_critical": 0,
    "total": 41, "mean_age_days": 21.4,
}
COMPLIANCE = {"passing": 120, "failing": 30, "not_tested": 8, "frameworks_assessed": 4}


def test_the_migration_scopes_the_table_to_one_tenant(gen):
    sql = MIGRATION.read_text(encoding="utf-8")
    assert re.search(r"tenant_id\s+uuid NOT NULL", sql)
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql, "without FORCE the owner role reads every tenant's packs"
    assert "NULLIF(current_setting('gds.tenant_id', true), '')::uuid" in sql, (
        "a bare cast raises on an empty setting after a session reset (the m108 trap)")
    assert "UNIQUE (tenant_id, period)" in sql, "a regenerated pack must update its row, not add a second"
    assert "CHECK (period ~ '^[0-9]{4}-[0-9]{2}$')" in sql


def test_the_pack_uses_the_dashboard_formula_not_a_second_one(gen):
    from gds_api.executive_risk_api import score_from_counts

    pack = gen.build_report(COUNTS, COMPLIANCE, "2026-12")
    expected = score_from_counts(COUNTS)
    assert pack["risk_score"] == expected["overall_score"]
    assert pack["risk_grade"] == expected["grade"]
    assert pack["report_content"]["risk"]["penalties"] == expected["penalties"]


def test_the_compliance_half_uses_the_compliance_pages_arithmetic(gen):
    from gds_api.compliance_api import score_of

    pack = gen.build_report(COUNTS, COMPLIANCE, "2026-12")
    assert pack["compliance_score"] == score_of(120, 30) == 80.0
    assert pack["report_content"]["compliance"]["basis"].startswith("automated verdicts only")


def test_no_automated_verdict_is_null_and_says_so_rather_than_zero(gen):
    pack = gen.build_report(COUNTS, {"passing": 0, "failing": 0, "not_tested": 0, "frameworks_assessed": 0}, "2026-12")
    assert pack["compliance_score"] is None, "0% would claim a measured failure; nothing was measured"
    assert "division by zero" in pack["report_content"]["unavailable"]["compliance_score"]


def test_sla_breaches_are_absent_with_the_reason_recorded(gen):
    pack = gen.build_report(COUNTS, COMPLIANCE, "2026-12")
    assert pack["sla_breached"] is None
    assert "sla_due_at exists only in the base schema" in pack["report_content"]["unavailable"]["sla_breached"]


def test_the_pack_carries_every_field_the_panel_reads(gen):
    # ExecutiveDashboardPage reads period, risk_score, risk_grade, compliance_score and sorts on generated_at.
    pack = gen.build_report(COUNTS, COMPLIANCE, "2026-12")
    for field in ("period", "risk_score", "risk_grade", "compliance_score"):
        assert field in pack, f"the panel reads {field} and the pack does not carry it"
    assert MIGRATION.read_text(encoding="utf-8").count("generated_at") >= 2, (
        "generated_at must exist for the panel's -generated_at ordering")


def test_the_period_is_the_month_it_describes(gen):
    assert gen.period_of(datetime(2026, 12, 21, 16, 0, tzinfo=timezone.utc)) == "2026-12"
    assert gen.period_of(datetime(2027, 1, 1, 0, 5, tzinfo=timezone.utc)) == "2027-01"


def test_the_generator_refuses_to_run_without_a_bound_tenant(gen, monkeypatch):
    monkeypatch.delenv("GDS_TENANT_ID", raising=False)
    monkeypatch.setattr("sys.argv", ["generate_board_reports.py"])
    assert gen.main() == 2, "an unbound run would read zero rows under FORCE RLS and write a pack of zeros"


def test_the_job_is_scheduled_and_the_script_it_runs_exists(gen):
    text = CRONTAB.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if "generate_board_reports.py" in line and not line.startswith("#")]
    assert len(lines) == 1, f"expected exactly one scheduled board pack, found {len(lines)}"
    line = lines[0]
    assert line.startswith("20 5 * * *"), "the current period's pack must refresh daily, not once a month"
    assert "flock -n" in line, "two overlapping runs would race on the same period row"
    assert "GDS_TENANT_ID" not in line and ". /opt/.env" in line, "the tenant comes from /opt/.env, not the crontab"
    for path in re.findall(r"(scripts/ops/[a-z_]+\.py)", line):
        assert (REPO / path).exists(), f"cron runs {path}, which does not exist"


def test_the_entity_is_now_servable_by_the_store_route(gen):
    """BoardReport must resolve to board_reports, or the panel stays dark even with the table in place."""
    spec = importlib.util.spec_from_file_location(
        "project_entity_aliases", REPO / "scripts" / "ops" / "project_entity_aliases.py")
    projection = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(projection)
    columns = projection.declared_columns()
    assert "board_reports" in columns, "m146 is not being read as declaring the table"
    assert "tenant_id" in columns["board_reports"]
    from gds_api.entity_read_api import table_candidates
    assert "board_reports" in table_candidates("BoardReport")
