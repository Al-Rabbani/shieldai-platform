"""The new collectors must be able to fail, and the triage must classify every unevidenced control.

A collector that can only pass is a certificate, not a measurement. These drive the failure branches directly with
injected rows, because each branch is the thing that makes the control worth having.
"""
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
TRIAGE = ROOT / "docs/security/control-gap-triage.md"
DRIFT = ROOT / "scripts/ops/drift_scan.py"

spec = importlib.util.spec_from_file_location("assess_guard", ASSESS)
assess = importlib.util.module_from_spec(spec)
spec.loader.exec_module(assess)


def test_control_effectiveness_fails_below_the_coverage_floor():
    # applicable, pass, fail, untested, automated, age_h, history_30d
    result = assess.chk_control_effectiveness("286|200|0|86|100|2|5000")
    assert result["verdict"] == "fail"
    assert "below the 70% floor" in result["detail"]
    assert result["observed"]["automated_coverage_pct"] == 35.0


def test_control_effectiveness_fails_on_a_stale_register():
    result = assess.chk_control_effectiveness("286|200|0|86|250|30|5000")
    assert result["verdict"] == "fail"
    assert "stale" in result["detail"]


def test_control_effectiveness_fails_without_verdict_history():
    result = assess.chk_control_effectiveness("286|200|0|86|250|2|0")
    assert result["verdict"] == "fail"
    assert "history" in result["detail"]


def test_control_effectiveness_passes_on_a_healthy_register():
    result = assess.chk_control_effectiveness("286|211|0|75|250|3|9000")
    assert result["verdict"] == "pass"
    assert result["observed"]["pass_rate_of_measured_pct"] == 100.0


def test_configuration_standard_fails_without_an_approved_baseline():
    result = assess.chk_configuration_standard("0|1")
    assert result["verdict"] == "fail"
    assert "no configuration baseline has been approved" in result["detail"]


def test_configuration_standard_cannot_pass_on_a_token_set_of_settings(monkeypatch):
    """The declared settings come from the database, not from the injected counts, so a baseline that declares only
    three settings fails even though one is approved. A sample is not a standard."""
    real = assess.one
    assess.one = lambda sql, default=None: "3" if "jsonb_object_keys" in sql else "0"
    try:
        result = assess.chk_configuration_standard("1|1")
    finally:
        assess.one = real
    assert result["verdict"] == "fail"
    assert "not a standard" in result["detail"]


def test_supplier_component_vulns_fails_when_a_release_was_not_scanned():
    # releases, scanned, tracked, vulns, criticals, age_days
    result = assess.chk_supplier_component_vulns("4|3|4|26|1|1")
    assert result["verdict"] == "fail"
    assert "no dependency scan" in result["detail"]


def test_supplier_component_vulns_fails_when_criticals_are_counted_not_named():
    result = assess.chk_supplier_component_vulns("3|3|0|26|1|1")
    assert result["verdict"] == "fail"
    assert "rather than a list" in result["detail"]


def test_supplier_component_vulns_fails_with_no_release_at_all():
    result = assess.chk_supplier_component_vulns("0|0|0|0|0|-1")
    assert result["verdict"] == "fail"
    assert "not tracked at all" in result["detail"]


def test_a_better_number_is_not_reported_as_drift():
    """Four more tables under FORCE RLS is hardening. Reporting it as high drift trains the reader to ignore alerts."""
    src = DRIFT.read_text()
    assert "HIGHER_IS_BETTER" in src
    assert "postgres.rls_forced_tables" in src.split("HIGHER_IS_BETTER")[1][:120]
    assert 'drift_type": "improved"' in src
    # improved rows must be removed before the open-drift insert, or the alert comes back as a row
    assert 'drifts = [d for d in drifts if d["drift_type"] != "improved"]' in src


def test_the_drift_job_is_scheduled_and_writes_evidence_of_running():
    cron = (ROOT / "config/cron/root.crontab").read_text()
    assert "drift_scan.py" in cron, "nothing schedules the drift comparison"
    assert "gds-drift-last.json" in DRIFT.read_text(), "the comparison records no evidence of having run"
    assert "26" in ASSESS.read_text().split("def chk_configuration_standard")[1][:2500]


def test_the_triage_classifies_every_control_it_lists():
    text = TRIAGE.read_text()
    for disposition in ("BUILD", "SIGN", "RECORD", "GAP", "SCOPE"):
        assert f"**{disposition}**" in text, f"the triage never uses the {disposition} disposition"
    rows = re.findall(r"^\| (?:Art\.)?[A-Za-z0-9][^|]*\|", text, re.M)
    assert len(rows) >= 75, f"the triage lists only {len(rows)} control rows"
    # every framework that has unevidenced controls must appear
    for framework in ("cis_v8", "dora", "iso27001", "nis2", "nist_ai_rmf", "nist_csf", "soc2_type2"):
        assert f"### {framework}" in text, f"{framework} is missing from the triage"


def test_the_triage_does_not_promise_certification():
    text = TRIAGE.read_text().lower()
    assert "nothing here certifies anything" in text
    assert "11 are genuinely not met" in text
