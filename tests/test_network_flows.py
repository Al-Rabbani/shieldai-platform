"""ID.AM-03 must enforce the authorised map, not describe whatever is running.

Row: authorised|listening|matched|checked_at|egress_doc|egress_unlisted|unauthorised|public|firewalled|names
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSESS = ROOT / "scripts/ops/assess_compliance.py"
SCRIPT = ROOT / "scripts/ops/network_map.py"
CRON = ROOT / "config/cron/root.crontab"
DEPLOY = ROOT / "scripts/ops/deploy.sh"


def _fresh(hours_ago=1):
    """A timestamp DERIVED from the clock.

    These rows carried fixed 2026-12-01 dates while the collector refuses a record older than 26 hours, so
    the guards were time bombs that would go red the morning after they were written.
    """
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


def collector():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ac", str(ASSESS))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.COLLECTORS["network_flows"]


def test_a_fully_authorised_host_passes_and_states_exposure():
    r = collector()(f"29|29|29|{_fresh()}|30|0|0|3|8|")
    assert r["verdict"] == "pass"
    assert "3 public" in r["detail"]
    assert "firewalled" in r["detail"]


def test_an_unauthorised_listener_fails_and_names_it():
    r = collector()(f"29|30|29|{_fresh()}|30|0|1|3|8|0.0.0.0:4444 nc")
    assert r["verdict"] == "fail"
    assert "not in the authorised map" in r["detail"]
    assert "4444" in r["detail"]


def test_a_stale_map_fails():
    r = collector()(f"29|29|29|{_fresh(hours_ago=24 * 40)}|30|0|0|3|8|")
    assert r["verdict"] == "fail"
    assert "hours old" in r["detail"]


def test_no_listeners_is_not_evidence():
    """A running host always has listening sockets; zero means the measurement failed, not that the host is closed."""
    r = collector()(f"0|0|0|{_fresh()}|0|0|0|0|0|")
    assert r["verdict"] == "not_tested"


def test_the_map_is_not_generated_from_the_measurement():
    """If the script wrote the map from what it found, it would authorise everything and enforce nothing."""
    src = SCRIPT.read_text()
    assert "INSERT INTO network_flows" not in src
    assert "UPDATE network_flows" not in src
    assert "SELECT" in src, "the script must read the authorised map"


def test_an_unauthorised_listener_makes_the_script_exit_nonzero():
    src = SCRIPT.read_text()
    assert 'return 0 if not rec["unauthorised"] else 1' in src


def test_wildcard_exposure_is_decided_by_the_firewall_not_assumed():
    src = SCRIPT.read_text()
    assert "ufw_allowed()" in src, "exposure must consult the firewall"
    assert '"firewalled"' in src


def test_the_map_is_scheduled_and_installed():
    assert "network_map.py" in DEPLOY.read_text()
    assert "network_map.py" in CRON.read_text()
