"""The Slack alert filter: a card that promised "new alerts use it immediately", and delivery that never read it.

components/settings/SlackAlertSettingsCard.jsx has written SlackAlertSetting since it was built. The entity
had no table, so the card showed defaults and saved nothing; and even a saved filter would have changed
nothing, because fire_alert() and check_alerts.py delivered to every configured channel regardless of
severity. m152 ships the table AND alerts/slack_gate.py, and the gate is called from all three delivery
paths - a filter with no reader is the same defect one layer down.

The rules guarded here:
  * no configuration delivers everything: a filter nobody set must never drop an alert;
  * an unclassifiable entity_type is delivered, with the reason recorded;
  * an unranked severity is delivered, not treated as low;
  * switching Slack off removes Slack only - email and pager duty still deliver;
  * every delivery path that dispatches Slack consults the gate.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MIGRATION = REPO / "migrations" / "security_isolation" / "m152_slack_alert_settings.sql"
GATE = REPO / "apps" / "api" / "gds_api" / "alerts" / "slack_gate.py"
API = REPO / "apps" / "api" / "gds_api" / "slack_alert_api.py"
ENGINE = REPO / "apps" / "api" / "gds_api" / "alerts" / "engine.py"
CRON = REPO / "apps" / "api" / "check_alerts.py"
POSTURE = REPO / "scripts" / "ops" / "capture_posture_snapshot.py"
ADAPTER = REPO / "apps" / "web" / "src" / "api" / "base44Client.js"

ON = {
    "is_enabled": True,
    "min_severity": "high",
    "notify_findings": True,
    "notify_incidents": True,
    "notify_risk_limits": True,
}


@pytest.fixture(scope="module")
def gate():
    sys.path.insert(0, str(REPO / "apps" / "api"))
    from gds_api.alerts import slack_gate

    return slack_gate


def _alert(severity="high", entity_type="findings"):
    return {"severity": severity, "entity_type": entity_type}


def test_no_configuration_delivers_everything(gate):
    """A filter nobody set must never drop an alert: the card's displayed defaults are not a decision."""
    decision = gate.evaluate_slack_delivery(None, _alert("low"))
    assert decision.verdict == "no_settings"
    assert decision.deliver is True
    assert "every alert is delivered" in decision.reason


def test_a_severity_below_the_minimum_is_filtered(gate):
    decision = gate.evaluate_slack_delivery(ON, _alert("medium"))
    assert decision.verdict == "below_severity"
    assert decision.deliver is False


def test_the_minimum_itself_is_delivered(gate):
    assert gate.evaluate_slack_delivery(ON, _alert("high")).deliver is True


def test_critical_only_keeps_critical_and_drops_high(gate):
    settings = {**ON, "min_severity": "critical"}
    assert gate.evaluate_slack_delivery(settings, _alert("critical")).deliver is True
    assert gate.evaluate_slack_delivery(settings, _alert("high")).deliver is False


def test_all_severities_keeps_a_low_alert(gate):
    settings = {**ON, "min_severity": "low"}
    assert gate.evaluate_slack_delivery(settings, _alert("low")).deliver is True


def test_switching_slack_off_stops_slack(gate):
    decision = gate.evaluate_slack_delivery({**ON, "is_enabled": False}, _alert("critical"))
    assert decision.verdict == "disabled"
    assert decision.deliver is False


def test_a_category_toggle_off_stops_that_category_only(gate):
    settings = {**ON, "notify_incidents": False}
    assert gate.evaluate_slack_delivery(settings, _alert("critical", "incidents")).verdict == "category_off"
    assert gate.evaluate_slack_delivery(settings, _alert("critical", "findings")).deliver is True


def test_the_three_toggles_map_to_the_cards_categories(gate):
    assert gate.category_for("findings") == gate.CATEGORY_FINDINGS
    assert gate.category_for("security_finding") == gate.CATEGORY_FINDINGS
    assert gate.category_for("incident") == gate.CATEGORY_INCIDENTS
    assert gate.category_for("risk_limit") == gate.CATEGORY_RISK_LIMITS
    assert gate.category_for("posture_score") == gate.CATEGORY_RISK_LIMITS
    assert gate.category_for("something_new") is None


def test_an_unclassifiable_alert_is_delivered_not_dropped(gate):
    """A filter that cannot tell what an alert is must not decide it is unwanted."""
    decision = gate.evaluate_slack_delivery(ON, _alert("low", "brand_new_entity"))
    assert decision.verdict == "unclassified"
    assert decision.deliver is True
    assert "delivered rather than filtered" in decision.reason


def test_an_unranked_severity_is_delivered(gate):
    decision = gate.evaluate_slack_delivery(ON, _alert("catastrophic"))
    assert decision.verdict == "unranked_severity"
    assert decision.deliver is True


def test_filtering_removes_slack_and_leaves_the_other_channels(gate):
    decision = gate.evaluate_slack_delivery({**ON, "min_severity": "critical"}, _alert("low"))
    channels = [{"type": "slack"}, {"type": "email"}, {"type": "pagerduty"}]
    assert decision.channels_without_slack(channels) == [{"type": "email"}, {"type": "pagerduty"}]


def test_every_verdict_is_in_the_closed_set(gate):
    verdicts = {
        gate.evaluate_slack_delivery(None, _alert()).verdict,
        gate.evaluate_slack_delivery({**ON, "is_enabled": False}, _alert()).verdict,
        gate.evaluate_slack_delivery({**ON, "min_severity": "critical"}, _alert("low")).verdict,
        gate.evaluate_slack_delivery({**ON, "notify_findings": False}, _alert()).verdict,
        gate.evaluate_slack_delivery(ON, _alert("low", "zzz")).verdict,
        gate.evaluate_slack_delivery(ON, _alert("zzz")).verdict,
        gate.evaluate_slack_delivery(ON, _alert()).verdict,
    }
    assert verdicts <= set(gate.VERDICTS)


def test_the_table_is_tenant_scoped_and_forced():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "slack_alert_settings_one_per_tenant UNIQUE (tenant_id)" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "NULLIF(current_setting('gds.tenant_id', true), '')::uuid" in sql


def test_no_webhook_url_is_stored_in_the_table():
    """A webhook URL can post into a customer's workspace; it stays in the environment."""
    sql = MIGRATION.read_text(encoding="utf-8")
    body = sql.split("CREATE TABLE IF NOT EXISTS slack_alert_settings", 1)[1].split(");", 1)[0]
    assert "webhook" not in body.lower()


def test_the_severity_vocabulary_is_closed_in_the_schema():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "CHECK (min_severity IN ('critical', 'high', 'medium', 'low'))" in sql


def test_the_engine_consults_the_gate_before_dispatching():
    source = ENGINE.read_text(encoding="utf-8")
    fire = source.split("async def fire_alert", 1)[1]
    assert "apply_to_channels(db, tenant_id, channels, alert_data)" in fire
    assert fire.index("apply_to_channels") < fire.index("await dispatch_all("), (
        "the filter must run before delivery, not after")


def test_the_cron_path_consults_the_gate():
    """check_alerts.py bypasses the engine, so a filter wired only there would miss every counts alert."""
    source = CRON.read_text(encoding="utf-8")
    assert "apply_to_channels_sync" in source
    assert source.count("conn=conn, tenant=alert_tenant") == 2, "both alert types must pass the tenant"


def test_the_posture_capture_consults_the_gate():
    source = POSTURE.read_text(encoding="utf-8")
    assert "evaluate_slack_delivery" in source
    assert 'SLACK_FILTERED' in source


def test_a_gate_that_cannot_be_read_does_not_stop_an_alert():
    assert "Slack filter unread" in CRON.read_text(encoding="utf-8")
    assert "SLACK_FILTER_UNREAD" in POSTURE.read_text(encoding="utf-8")


def test_a_create_is_an_upsert_so_two_browsers_cannot_make_two_filters():
    assert "ON CONFLICT ON CONSTRAINT slack_alert_settings_one_per_tenant DO UPDATE" in API.read_text(encoding="utf-8")


def test_an_unknown_severity_is_refused_by_the_route():
    source = API.read_text(encoding="utf-8")
    assert '"reason": "unknown_min_severity"' in source
    assert "from gds_api.alerts.slack_gate import MIN_SEVERITIES" in source


def test_the_adapter_points_the_entity_at_the_settings():
    assert 'SlackAlertSetting: {\n    path: "/slack-alert-settings",\n  },' in ADAPTER.read_text(encoding="utf-8")
