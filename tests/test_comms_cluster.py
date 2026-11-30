"""The communications collectors must be able to fail, and a plain-http channel must never pass.

Each branch is a real way communication fails: a channel configured without TLS, an emergency channel nobody tested, an
open critical nobody decided to mention, a notification log that was never written.
"""
import importlib.util
import stat
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
VERIFY = ROOT / "scripts/ops/verify_comms.py"
NOTIFY = ROOT / "scripts/ops/threat_notify.py"
CRON = ROOT / "config/cron/root.crontab"
DEPLOY = ROOT / "scripts/ops/deploy.sh"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assess = load(ASSESS, "assess_comms_guard")
verify = load(VERIFY, "verify_comms_guard")


# ---------------------------------------------------------------- secured communications
def test_a_plaintext_channel_fails_however_good_the_intention():
    result = assess.chk_secured_communications("2|1|0|0|0|1.0")
    assert result["verdict"] == "fail"
    assert "not encrypted at all" in result["detail"]


def test_a_channel_below_tls_1_2_fails():
    result = assess.chk_secured_communications("2|0|1|0|0|1.0")
    assert result["verdict"] == "fail"
    assert "below TLSv1.2" in result["detail"]


def test_a_certificate_expiring_within_a_fortnight_fails():
    result = assess.chk_secured_communications("2|0|0|1|0|1.0")
    assert result["verdict"] == "fail"
    assert "expiring within 14 days" in result["detail"]


def test_a_channel_not_re_verified_in_26_hours_fails():
    result = assess.chk_secured_communications("2|0|0|0|1|1.0")
    assert result["verdict"] == "fail"


def test_a_stale_channel_check_fails():
    result = assess.chk_secured_communications("2|0|0|0|0|40.0")
    assert result["verdict"] == "fail"


def test_no_verified_channel_is_unknown_not_clean():
    assert assess.chk_secured_communications("0|0|0|0|0|-1")["verdict"] == "not_tested"


def test_the_secured_channel_pass_states_that_voice_and_video_are_out_of_scope():
    """The control covers voice and video; the platform operates neither, and must not imply it secures them."""
    result = assess.chk_secured_communications("2|0|0|0|0|1.0")
    assert result["verdict"] == "pass"
    assert "voice and video" in result["detail"]
    assert "out of scope" in result["observed"]["out_of_scope"]


def test_a_plain_http_url_is_refused_without_connecting():
    result = verify.inspect_tls("http://api.resend.com/emails")
    assert result["ok"] is False
    assert "NOT encrypted" in result["error"]
    assert result["tls_version"] is None


# ---------------------------------------------------------------- emergency channel
def test_an_emergency_channel_that_was_never_tested_fails():
    result = assess.chk_emergency_channel("0|-1|0|-1")
    assert result["verdict"] == "fail"
    assert "NEVER been tested" in result["detail"]


def test_a_failed_latest_test_fails_even_if_an_earlier_one_passed():
    result = assess.chk_emergency_channel("3|1.0|3|0")
    assert result["verdict"] == "fail"
    assert "most recent emergency channel test FAILED" in result["detail"]


def test_a_test_with_no_provider_id_proves_nothing():
    result = assess.chk_emergency_channel("2|1.0|0|1")
    assert result["verdict"] == "fail"
    assert "no message is proven to have left" in result["detail"]


def test_an_emergency_channel_untested_for_40_days_fails():
    result = assess.chk_emergency_channel("2|60.0|2|1")
    assert result["verdict"] == "fail"
    assert "rots" in result["detail"]


def test_the_emergency_pass_states_that_delivery_is_not_reading():
    result = assess.chk_emergency_channel("2|1.0|2|1")
    assert result["verdict"] == "pass"
    assert "not that a human read it" in result["observed"]["stated_limitation"]


# ---------------------------------------------------------------- threat notification
def test_an_open_critical_with_no_decision_fails():
    result = assess.chk_threat_notification("3|1|0")
    assert result["verdict"] == "fail"
    assert "no recorded decision" in result["detail"]


def test_a_notify_decision_without_delivery_proof_fails():
    result = assess.chk_threat_notification("3|0|1")
    assert result["verdict"] == "fail"
    assert "no delivery proof" in result["detail"]


def test_no_open_incident_is_a_genuine_pass():
    result = assess.chk_threat_notification("0|0|0")
    assert result["verdict"] == "pass"


def test_the_notification_pass_states_that_delivery_is_not_reading():
    result = assess.chk_threat_notification("3|0|0")
    assert result["verdict"] == "pass"
    assert "does not prove they read it" in result["observed"]["stated_limitation"]


# ---------------------------------------------------------------- stakeholder log
def test_a_sharing_log_never_written_fails():
    result = assess.chk_stakeholder_notification("0|-1|0|0")
    assert result["verdict"] == "fail"
    assert "no sharing log" in result["detail"]


def test_a_log_with_no_delivery_proof_fails():
    result = assess.chk_stakeholder_notification("2|1.0|0|2")
    assert result["verdict"] == "fail"


def test_one_unproven_notification_fails_the_log():
    result = assess.chk_stakeholder_notification("2|1.0|1|1")
    assert result["verdict"] == "fail"
    assert "no delivery proof" in result["detail"]


def test_a_complete_log_passes():
    assert assess.chk_stakeholder_notification("2|1.0|2|0")["verdict"] == "pass"


# ---------------------------------------------------------------- operational wiring
def test_channel_verification_is_scheduled_and_executable():
    cron = CRON.read_text()
    assert "verify_comms.py" in cron, "an unscheduled verification lets a channel drift to plaintext unnoticed"
    assert "--emergency-test" in cron, "an emergency channel that is never exercised is an assumption"
    assert VERIFY.stat().st_mode & stat.S_IXUSR


def test_the_cron_runs_the_script_where_the_release_puts_it():
    """deploy.sh installs a NAMED list of /usr/local/bin scripts; these are invoked from the repo path instead, so what
    matters is that the scheduled path is the one the release actually creates."""
    cron = CRON.read_text()
    for line in cron.splitlines():
        if "verify_comms.py" in line and not line.lstrip().startswith("#"):
            assert "scripts/ops/verify_comms.py" in line, "the cron calls a path the release does not create"
            assert line.split("cd ")[1].split(" ")[0] == "/opt/gds-os"
    assert (ROOT / "scripts/ops/verify_comms.py").exists()
    assert NOTIFY.exists()
