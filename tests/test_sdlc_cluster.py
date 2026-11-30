"""Guards for the SDLC and environment cluster.

The point of each collector is that it can FAIL. These tests drive every failure branch with an injected row, so a
verdict of "pass" can never come from a check that has forgotten how to say no.
"""
import importlib.util
import stat
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assess = load(ROOT / "scripts/ops/assess_compliance.py", "assess_sdlc_guard")


# ------------------------------------------------------------------ 8.31 environment separation
def test_a_failing_workflow_on_the_deployed_commit_fails_separation():
    result = assess.chk_environment_separation("4|1|0|1|2.0")
    assert result["verdict"] == "fail"
    assert "not currently a working gate" in result["detail"]


def test_a_still_running_workflow_fails_because_the_verdict_is_not_in():
    result = assess.chk_environment_separation("4|0|1|1|2.0")
    assert result["verdict"] == "fail"
    assert "still running" in result["detail"]


def test_untested_commit_fails_because_what_was_tested_is_not_what_runs():
    result = assess.chk_environment_separation("4|0|0|0|2.0")
    assert result["verdict"] == "fail"
    assert "not what is running" in result["detail"]


def test_a_stale_ci_record_fails():
    result = assess.chk_environment_separation("4|0|0|1|40.0")
    assert result["verdict"] == "fail"


def test_no_workflow_at_all_is_unknown_not_clean():
    assert assess.chk_environment_separation("0|0|0|0|1.0")["verdict"] == "not_tested"


def test_the_separation_pass_states_its_own_limitations():
    """There is no staging environment and CI is offline; a pass must not imply otherwise."""
    result = assess.chk_environment_separation("4|0|0|1|2.0")
    assert result["verdict"] == "pass"
    assert "no staging environment" in result["observed"]["stated_limitations"]
    assert "offline" in result["observed"]["stated_limitations"]


# ------------------------------------------------------------------ 8.33 test information
def test_a_test_writing_to_a_production_path_fails():
    result = assess.chk_test_information("166|1|0|0|2.0")
    assert result["verdict"] == "fail"
    assert "production state path" in result["detail"]


def test_a_real_secret_value_in_test_code_fails():
    result = assess.chk_test_information("166|0|1|0|2.0")
    assert result["verdict"] == "fail"
    assert "actual value of a configured secret" in result["detail"]


def test_a_test_pointing_at_the_production_database_fails():
    result = assess.chk_test_information("166|0|0|1|2.0")
    assert result["verdict"] == "fail"
    assert "production database" in result["detail"]


def test_a_stale_test_audit_fails():
    assert assess.chk_test_information("166|0|0|0|40.0")["verdict"] == "fail"


def test_no_audited_test_file_is_unknown():
    assert assess.chk_test_information("0|0|0|0|1.0")["verdict"] == "not_tested"


def test_clean_test_information_passes():
    assert assess.chk_test_information("166|0|0|0|2.0")["verdict"] == "pass"


# ------------------------------------------------------------------ 8.34 audit impact
def test_an_assessment_writing_outside_its_register_fails():
    result = assess.chk_audit_impact("11|86|12|0|1|1|1.0")
    assert result["verdict"] == "fail"
    assert "outside its own register" in result["detail"]


def test_removing_the_priority_mitigation_from_the_schedule_fails():
    result = assess.chk_audit_impact("11|86|12|0|0|0|1.0")
    assert result["verdict"] == "fail"
    assert "low CPU and IO priority" in result["detail"]


def test_a_failed_request_during_the_assessment_fails():
    result = assess.chk_audit_impact("11|86|12|3|0|1|1.0")
    assert result["verdict"] == "fail"
    assert "broke requests" in result["detail"]


def test_latency_past_the_user_visible_threshold_fails():
    result = assess.chk_audit_impact("11|400|12|0|0|1|1.0")
    assert result["verdict"] == "fail"
    assert "250ms user-visible" in result["detail"]


def test_an_old_impact_measurement_fails():
    assert assess.chk_audit_impact("11|86|12|0|0|1|60.0")["verdict"] == "fail"


def test_a_bounded_measured_impact_passes():
    result = assess.chk_audit_impact("11|86|12|0|0|1|1.0")
    assert result["verdict"] == "pass"
    assert result["observed"]["user_visible_threshold_ms"] == 250


# ------------------------------------------------------------------ operational wiring
def test_the_assessment_is_scheduled_at_low_priority():
    """Measured at normal priority the assessment took API p95 from 12ms to 104ms; the mitigation must not be tidied away."""
    cron = (ROOT / "config/cron/root.crontab").read_text()
    lines = [l for l in cron.splitlines() if "assess_compliance.py" in l and not l.lstrip().startswith("#")]
    assert lines, "the assessment is not scheduled at all"
    assert all("nice -n 19" in l and "ionice -c 3" in l for l in lines)


def test_the_three_measurements_are_scheduled():
    cron = (ROOT / "config/cron/root.crontab").read_text()
    for script in ("ci_status.py", "test_isolation.py", "audit_impact.py"):
        assert script in cron, f"{script} is never run, so its control cannot stay measured"
        assert (ROOT / "scripts/ops" / script).stat().st_mode & stat.S_IXUSR
