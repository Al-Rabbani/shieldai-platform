"""A compliance gap list is only worth reading if it closes for the right reason.

The Audit & Compliance page's gap panel read an entity no table carried, so it rendered "No compliance
gaps found" while automated verdicts were failing: an empty list and a clean estate looked identical.

The derivation (scripts/ops/derive_compliance_gaps.py, table compliance_gaps from m147) has one subtle
rule that these tests exist for: the verdict that decides a gap is the NEWEST one per control, and a gap
closes as 'resolved' only when a newer verdict actually passes. If the evidence disappears the gap closes
as 'stale', because a check that stopped being taken is not a fix.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MIGRATION = REPO / "migrations" / "security_isolation" / "m147_compliance_gaps.sql"
SCRIPT = REPO / "scripts" / "ops" / "derive_compliance_gaps.py"
CRONTAB = REPO / "config" / "cron" / "root.crontab"


@pytest.fixture(scope="module")
def gaps():
    spec = importlib.util.spec_from_file_location("derive_compliance_gaps", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fail(fw, ctl, sev="high", check="chk"):
    return {"framework": fw, "control_id": ctl, "severity": sev, "title": f"{ctl} title",
            "check_key": check, "observed": {"seen": True}, "evidence_sha": "a" * 64,
            "assessed_at": None, "category": "governance", "mapping_basis": "check maps to control"}


# ---- the migration -------------------------------------------------------------------------------

def test_the_table_is_tenant_scoped_and_forced():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert re.search(r"tenant_id\s+uuid NOT NULL", sql)
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "NULLIF(current_setting('gds.tenant_id', true), '')::uuid" in sql
    assert "UNIQUE (tenant_id, framework, control_id)" in sql, (
        "without the unique key a re-detection stacks duplicate gaps")


def test_the_columns_are_the_ones_the_page_reads():
    """The panel reads severity, title, description, framework, control_id and status by those names."""
    sql = MIGRATION.read_text(encoding="utf-8")
    for column in ("framework", "control_id", "title", "description", "severity", "status"):
        assert re.search(rf"^\s+{column}\s+", sql, re.M), f"the page reads {column} and the table lacks it"


def test_status_cannot_hold_a_word_that_means_nothing():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "CHECK (status IN ('open', 'resolved', 'stale'))" in sql, (
        "'stale' must exist as its own outcome; collapsing it into 'resolved' claims a fix")


# ---- the derivation ------------------------------------------------------------------------------

def test_a_failing_control_opens_a_gap(gaps):
    d = gaps.plan([_fail("iso27001", "A.8.8")], {}, [])
    assert [(r["framework"], r["control_id"]) for r in d["open"]] == [("iso27001", "A.8.8")]
    assert d["resolve"] == [] and d["stale"] == []


def test_an_already_open_gap_is_refreshed_not_duplicated(gaps):
    d = gaps.plan([_fail("iso27001", "A.8.8")], {("iso27001", "A.8.8"): "fail"}, [("iso27001", "A.8.8")])
    assert d["open"] == []
    assert len(d["refresh"]) == 1


def test_a_gap_closes_as_resolved_only_when_the_newest_verdict_passes(gaps):
    d = gaps.plan([], {("soc2", "CC6.1"): "pass"}, [("soc2", "CC6.1")])
    assert d["resolve"] == [("soc2", "CC6.1", "newest automated verdict is pass")]
    assert d["stale"] == []


def test_a_control_that_stopped_being_measured_closes_as_stale_not_resolved(gaps):
    """The distinction the whole table exists for: absent evidence is not a fix."""
    d = gaps.plan([], {("soc2", "CC6.1"): "not_tested"}, [("soc2", "CC6.1")])
    assert d["resolve"] == []
    assert d["stale"][0][0:2] == ("soc2", "CC6.1")
    assert "not pass" in d["stale"][0][2]

    gone = gaps.plan([], {}, [("pci_dss", "6.3.3")])
    assert gone["stale"][0][2].startswith("no automated verdict remains")


def test_a_still_failing_gap_is_neither_resolved_nor_stale(gaps):
    d = gaps.plan([_fail("pci_dss", "6.3.3")], {("pci_dss", "6.3.3"): "fail"}, [("pci_dss", "6.3.3")])
    assert d["resolve"] == [] and d["stale"] == [] and len(d["refresh"]) == 1


def test_the_description_names_the_check_and_never_invents_a_fix(gaps):
    text = gaps.describe(_fail("iso27001", "A.8.8", check="iso_backup_restore"))
    assert "iso_backup_restore" in text
    assert "fail" in text
    for invented in ("install", "patch", "should", "must be fixed by"):
        assert invented not in text.lower(), "the derivation must not write remediation prose"


# ---- the query and the schedule ------------------------------------------------------------------

def test_the_failing_query_takes_only_the_newest_verdict_per_control(gaps):
    sql = gaps._FAILING_SQL
    assert "DISTINCT ON (a.framework, a.control_id)" in sql, (
        "without DISTINCT ON an older failing row keeps a gap open after a later pass")
    assert "ORDER BY a.framework, a.control_id, a.assessed_at DESC" in sql
    assert "verdict_source = 'automated'" in sql, "a manual verdict is an assertion, not a measurement"
    assert "lower(a.status) = 'fail'" in sql


def test_the_script_refuses_to_run_without_a_bound_tenant(gaps, monkeypatch):
    monkeypatch.delenv("GDS_TENANT_ID", raising=False)
    monkeypatch.setattr("sys.argv", ["derive_compliance_gaps.py", "--apply"])
    assert gaps.main() == 2


def test_the_job_is_scheduled_after_the_assessment_it_reads():
    text = CRONTAB.read_text(encoding="utf-8")
    job = [l for l in text.splitlines() if "derive_compliance_gaps.py" in l and not l.startswith("#")]
    assert len(job) == 1
    line = job[0]
    assert line.startswith("20 5 * * *")
    assert "--apply" in line, "a scheduled dry run would leave the panel empty for ever"
    assert "flock -n" in line
    assert ". /opt/.env" in line and "GDS_TENANT_ID" not in line
    # It reads verdicts assess_compliance wrote at 03:15.
    assess = [l for l in text.splitlines() if "assess_compliance.py" in l and not l.startswith("#")]
    assert assess and assess[0].startswith("15 3 * * *")
