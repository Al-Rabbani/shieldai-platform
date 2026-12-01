"""Guards for the detection cluster (DE.AE-02, DE.AE-03, DE.AE-07) and the correlation script.

The three controls read as detection, so the failure modes that matter are the ones where detection looks present and
is not: a rule set that never fired, a correlation that spans one source, an analysis that names nothing, intel that
is received and never applied, and - the one that bit twice in this codebase - a counter that reports a number the
table does not show.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "assess_compliance", ROOT / "scripts" / "ops" / "assess_compliance.py")
assess = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(assess)


# --- DE.AE-03: correlation must span sources and must have produced something -------------------------------------
def test_a_rule_set_with_no_output_is_not_correlation():
    row = "3|0|0|0|0|0"
    r = assess.chk_siem_correlation(row=row)
    assert r["verdict"] == "fail" and "no correlation has been produced" in r["detail"]


def test_correlation_that_spans_one_source_is_not_correlation_across_sources():
    row = "3|8|1|0|0|2"
    r = assess.chk_siem_correlation(row=row)
    assert r["verdict"] == "fail" and "ACROSS sources" in r["detail"]


def test_a_correlation_without_finding_ids_cannot_be_checked():
    row = "3|8|4|0|1|2"
    r = assess.chk_siem_correlation(row=row)
    assert r["verdict"] == "fail" and "cite no finding ids" in r["detail"]


def test_stale_correlation_fails():
    row = "3|8|4|40|0|2"
    r = assess.chk_siem_correlation(row=row)
    assert r["verdict"] == "fail" and "not running" in r["detail"]


def test_correlation_passes_with_a_real_rule_set_and_output():
    row = "3|8|9|1|0|2"
    r = assess.chk_siem_correlation(row=row)
    assert r["verdict"] == "pass"


# --- DE.AE-02: an adverse event without an analysis is a ticket ---------------------------------------------------
def test_an_open_incident_without_an_analysis_fails():
    row = "8|8|8|8|3|2"
    r = assess.chk_detection_analysis(row=row)
    assert r["verdict"] == "fail" and "no completed analysis" in r["detail"]


def test_a_correlation_with_no_substantive_analysis_fails():
    row = "8|5|8|8|2|2"
    r = assess.chk_detection_analysis(row=row)
    assert r["verdict"] == "fail" and "no substantive analysis" in r["detail"]


def test_analysis_naming_no_source_fails():
    row = "8|8|8|6|2|2"
    r = assess.chk_detection_analysis(row=row)
    assert r["verdict"] == "fail" and "name no source" in r["detail"]


def test_analysis_passes_when_everything_is_traced():
    row = "8|8|8|8|2|2"
    r = assess.chk_detection_analysis(row=row)
    assert r["verdict"] == "pass"


# --- DE.AE-07: received is not applied ----------------------------------------------------------------------------
def test_intel_received_but_never_joined_fails():
    row = "1816|0|0|0|1"
    r = assess.chk_threat_intel_joined(row=row)
    assert r["verdict"] == "fail" and "never applied" in r["detail"]


def test_intel_joined_but_absent_from_analysis_fails():
    row = "1816|4|4|0|1"
    r = assess.chk_threat_intel_joined(row=row)
    assert r["verdict"] == "fail" and "not part of the analysis" in r["detail"]


def test_stale_intel_fails():
    row = "1816|4|4|4|30"
    r = assess.chk_threat_intel_joined(row=row)
    assert r["verdict"] == "fail" and "not refreshed" in r["detail"]


def test_intel_joined_and_used_passes():
    row = "1816|4|4|4|1"
    r = assess.chk_threat_intel_joined(row=row)
    assert r["verdict"] == "pass"


# --- The script's own honesty ------------------------------------------------------------------------------------
def test_a_dry_run_cannot_write():
    """The first version ran the intel UPDATE unconditionally: 'dry run' changed 1,816 rows and reported joining 0."""
    src = (ROOT / "scripts" / "ops" / "correlate_findings.py").read_text()
    assert "A DRY RUN MUST NOT WRITE" in src
    update_at = src.index("UPDATE threat_intel_advisories SET affects_our_estate = false")
    apply_at = src.rindex("if apply:", 0, update_at)
    assert apply_at < update_at, "the intel reset must sit inside the apply branch"


def test_the_script_never_counts_returning_lines():
    """RETURNING line counts have lied twice here (96 for 48, 3 for 2). Counts must be measured deltas."""
    src = (ROOT / "scripts" / "ops" / "correlate_findings.py").read_text()
    assert "splitlines() if ln.strip()])" not in src, "a RETURNING line count has crept back in"
    assert "measured delta" in src


def test_the_seeded_rule_set_matches_the_rules_the_script_runs():
    """A rule set recorded in the database that the script does not run would be an artefact of nothing."""
    script = (ROOT / "scripts" / "ops" / "correlate_findings.py").read_text()
    migration = (ROOT / "migrations" / "security_isolation" / "m127_findings_correlation_rules.sql").read_text()
    for rule in ("FIND-MULTI-SCANNER", "FIND-INTEL-MATCHED", "FIND-ASSET-MULTI-SCANNER"):
        assert rule in script, f"{rule} is seeded but the script does not run it"
        assert rule in migration, f"{rule} is run but not recorded as a rule"
