"""The incident-lifecycle collectors must be able to fail, and the writer and verifier must hash identically.

Every branch below is the reason the control is worth having: an incident nobody was told about, a record edited after
the fact, a closure that was only a status change.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
SCRIPT = ROOT / "scripts/ops/incident_lifecycle.py"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assess = load(ASSESS, "assess_incident_guard")
script = load(SCRIPT, "incident_lifecycle_guard")


# ---------------------------------------------------------------- escalation
def test_escalation_fails_when_a_critical_incident_has_no_escalation_record():
    result = assess.chk_incident_escalation("3|1|0")
    assert result["verdict"] == "fail"
    assert "no escalation record" in result["detail"]


def test_escalation_fails_when_the_record_never_reached_anybody():
    result = assess.chk_incident_escalation("3|0|2")
    assert result["verdict"] == "fail"
    assert "did not reach anybody" in result["detail"]


def test_escalation_passes_when_all_are_recorded_and_delivered():
    result = assess.chk_incident_escalation("2|0|0")
    assert result["verdict"] == "pass"
    assert result["observed"]["open_critical_or_high"] == 2


def test_escalation_does_not_fail_when_nothing_is_open():
    result = assess.chk_incident_escalation("0|0|0")
    assert result["verdict"] == "pass"


def test_escalation_excludes_exercises_in_source():
    """Paging the management body about a tabletop trains everyone to ignore the escalation."""
    src = ASSESS.read_text().split("def chk_incident_escalation")[1][:2600]
    assert "tabletop" in src
    assert "is_exercise" in src


# ---------------------------------------------------------------- analysis
def test_analysis_fails_on_a_missing_root_cause():
    result = assess.chk_incident_analysis("3|1|0|0|3")
    assert result["verdict"] == "fail"
    assert "no root cause" in result["detail"]


def test_analysis_fails_on_a_missing_magnitude():
    result = assess.chk_incident_analysis("3|0|0|3|3")
    assert result["verdict"] == "fail"
    assert "no magnitude" in result["detail"]


def test_analysis_passes_and_reports_how_many_were_derived():
    result = assess.chk_incident_analysis("3|0|0|0|3")
    assert result["verdict"] == "pass"
    assert result["observed"]["records_derived_by_platform"] == 3


def test_analysis_reports_not_tested_rather_than_passing_on_no_incidents():
    result = assess.chk_incident_analysis("0|0|0|0|0")
    assert result["verdict"] == "not_tested"


# ---------------------------------------------------------------- review
def test_review_is_not_tested_when_no_review_exists():
    result = assess.chk_incident_review("0|0|0")
    assert result["verdict"] == "not_tested"
    assert "nothing evidences" in result["detail"]


def test_a_draft_the_owner_never_adopted_does_not_count_as_learning():
    result = assess.chk_incident_review("1|0|1")
    assert result["verdict"] == "not_tested"
    assert "not adopted it" in result["detail"]


def test_review_passes_only_when_the_management_body_countersigned():
    result = assess.chk_incident_review("1|1|0")
    assert result["verdict"] == "pass"


def test_the_platform_never_countersigns_its_own_review():
    src = SCRIPT.read_text()
    assert "countersigned" in src
    # the insert must leave the countersignature columns alone
    insert = src.split("INSERT INTO incident_reviews")[1][:900]
    assert "countersigned_by" not in insert.split("VALUES")[0]


# ---------------------------------------------------------------- eradication and baseline
def test_eradication_is_unknown_while_nothing_has_closed():
    result = assess.chk_incident_eradication("0|0")
    assert result["verdict"] == "not_tested"


def test_eradication_fails_when_closure_was_only_a_status_change():
    result = assess.chk_incident_eradication("2|1")
    assert result["verdict"] == "fail"
    assert "status change" in result["detail"]


def test_eradication_passes_when_every_closure_records_it():
    assert assess.chk_incident_eradication("2|0")["verdict"] == "pass"


def test_post_incident_baseline_is_unknown_while_nothing_has_closed():
    assert assess.chk_post_incident_baseline("0|0")["verdict"] == "not_tested"


def test_post_incident_baseline_fails_when_one_is_missing():
    result = assess.chk_post_incident_baseline("2|2")
    assert result["verdict"] == "fail"


# ---------------------------------------------------------------- notification routing
def test_notification_is_unknown_with_no_incident_notification():
    assert assess.chk_incident_notification("0|0|0|0|0")["verdict"] == "not_tested"


def test_notification_fails_when_a_message_names_no_recipient():
    result = assess.chk_incident_notification("2|2|1|2|0")
    assert result["verdict"] == "fail"
    assert "name no recipient" in result["detail"]


def test_notification_fails_when_acknowledgement_is_not_required():
    result = assess.chk_incident_notification("2|1|2|2|0")
    assert result["verdict"] == "fail"
    assert "do not require acknowledgement" in result["detail"]


def test_notification_passes_when_every_message_is_traceable():
    result = assess.chk_incident_notification("2|2|2|2|1")
    assert result["verdict"] == "pass"


# ---------------------------------------------------------------- evidence integrity
def test_integrity_fails_on_an_edited_record():
    result = assess.chk_incident_evidence_integrity("5|0|1|2|0|0")
    assert result["verdict"] == "fail"
    assert "edited after the fact" in result["detail"]


def test_integrity_fails_on_an_unhashed_record():
    result = assess.chk_incident_evidence_integrity("5|2|0|2|0|0")
    assert result["verdict"] == "fail"
    assert "carry no hash" in result["detail"]


def test_integrity_passes_when_everything_verifies():
    result = assess.chk_incident_evidence_integrity("5|0|0|2|0|0")
    assert result["verdict"] == "pass"
    assert result["observed"]["timeline_entries"] == 5


def test_integrity_is_unknown_with_no_evidence_at_all():
    assert assess.chk_incident_evidence_integrity("0|0|0|0|0|0")["verdict"] == "not_tested"


def test_a_mismatch_is_never_re_hashed():
    """Re-hashing a changed row would launder the edit, so the writer may only fill NULL hashes."""
    src = SCRIPT.read_text()
    update = src.split("UPDATE {table} SET content_hash")[1][:400]
    assert "WHERE id = $1" in update
    # the branch that writes is guarded by content_hash IS NULL, never by a mismatch
    assert 'if row["content_hash"] is None:' in src
    assert "mismatched += 1" in src


def test_the_writer_and_the_verifier_hash_the_same_string():
    """A verifier computing a different expression from the writer proves nothing at all."""
    assert assess.TIMELINE_HASH_EXPR == script.TIMELINE_HASH
    assert assess.ACTION_HASH_EXPR == script.ACTION_HASH
