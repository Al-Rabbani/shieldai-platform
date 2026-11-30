"""Guards that cloud truth is refreshed on a schedule and counted where it lives.

Cloud discovery and posture evaluation were reachable only on request. The AWS estate was last
discovered 25 Nov and posture last evaluated 19 Nov, so every cloud number was a snapshot that aged
without complaint. Separately, cloud posture writes to the legacy `findings` table with status
'observed', which a register counting only security_findings status='open' never sees - so the cloud
domain read clean while holding three real misconfigurations.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RUNNER = REPO / "scripts" / "ops" / "run_cloud_scan.py"
MEASURE = REPO / "scripts" / "ops" / "measure_platform.py"
DEPLOY = REPO / "scripts" / "ops" / "deploy.sh"
CRON = REPO / "config" / "cron" / "root.crontab"


def test_the_runner_discovers_before_evaluating():
    src = RUNNER.read_text()
    assert "start_discovery" in src and "evaluate_cloud_posture" in src
    assert src.index("start_discovery") < src.index("evaluate_cloud_posture"), (
        "posture reads the inventory, so evaluating before discovery measures the past"
    )


def test_the_runner_rebinds_after_commit():
    assert "bind_tenant" in RUNNER.read_text(), (
        "bind_tenant is transaction-local; a read after a commit sees zero rows under FORCE RLS"
    )


def test_the_runner_is_scheduled_and_installed():
    assert "run_cloud_scan" in CRON.read_text(), "an unscheduled refresh is a snapshot that ages"
    assert "run_cloud_scan.py" in DEPLOY.read_text(), (
        "a cron entry calling a script deploy never installs fails every run"
    )


def test_measurement_counts_cloud_findings_where_they_live():
    src = MEASURE.read_text()
    assert "cspm" in src, (
        "cloud posture findings live in findings with status 'observed'; a measurement that omits "
        "them reports a clean cloud domain while holding real misconfigurations"
    )
