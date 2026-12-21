"""The posture-drop alert: a threshold the settings card promises, and the history it needs.

components/settings/PostureDropAlertCard.jsx read and wrote PostureAlertConfig, an entity with no table, so
it showed defaults and saved nothing. The larger gap was behind it: the posture score was computed per
request by executive_risk_api.score_from_counts() and never stored, so "the score dropped" was not a fact
any query could establish.

The rule is a pure function (posture_alerts.evaluate_posture_alert) so the decision can be tested without a
database. What is guarded here:
  * a first reading is 'insufficient_history', never 'quiet' - 'quiet' claims a comparison nobody made;
  * no configuration is 'not_configured', not 'disabled';
  * readings from different scorers are never compared;
  * the snapshot uses the SAME scorer as the dashboard, because two scorers would let the tile and the alert
    disagree about the same estate;
  * the capture is scheduled, and a dry run writes nothing.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MIGRATION = REPO / "migrations" / "security_isolation" / "m151_posture_alerts.sql"
RULE = REPO / "apps" / "api" / "gds_api" / "posture_alerts.py"
API = REPO / "apps" / "api" / "gds_api" / "posture_alert_api.py"
SCRIPT = REPO / "scripts" / "ops" / "capture_posture_snapshot.py"
CRONTAB = REPO / "config" / "cron" / "root.crontab"
ADAPTER = REPO / "apps" / "web" / "src" / "api" / "base44Client.js"

CONFIG = {"is_enabled": True, "threshold_score": 75, "max_drop_points": 5}


@pytest.fixture(scope="module")
def rule():
    sys.path.insert(0, str(REPO / "apps" / "api"))
    from gds_api import posture_alerts

    return posture_alerts


def _snap(score, scorer="s1"):
    return {"overall_score": score, "scorer": scorer}


def test_a_first_reading_is_not_reported_as_calm(rule):
    decision = rule.evaluate_posture_alert(CONFIG, _snap(99), None)
    assert decision.verdict == "insufficient_history"
    assert decision.should_alert is False
    assert "needs a previous reading" in decision.reason


def test_no_configuration_is_not_the_same_as_disabled(rule):
    decision = rule.evaluate_posture_alert(None, _snap(40), _snap(90))
    assert decision.verdict == "not_configured"
    assert "no threshold has been set" in decision.reason


def test_a_disabled_alert_says_so(rule):
    decision = rule.evaluate_posture_alert({**CONFIG, "is_enabled": False}, _snap(10), _snap(90))
    assert decision.verdict == "disabled"
    assert decision.should_alert is False


def test_below_threshold_fires_with_the_numbers_in_the_reason(rule):
    decision = rule.evaluate_posture_alert(CONFIG, _snap(70), _snap(72))
    assert decision.verdict == "below_threshold"
    assert decision.should_alert is True
    assert "70" in decision.reason and "75" in decision.reason


def test_a_drop_of_exactly_the_limit_fires(rule):
    decision = rule.evaluate_posture_alert(CONFIG, _snap(85), _snap(90))
    assert decision.verdict == "dropped"
    assert decision.drop == 5


def test_a_drop_under_the_limit_is_quiet(rule):
    decision = rule.evaluate_posture_alert(CONFIG, _snap(86), _snap(90))
    assert decision.verdict == "quiet"
    assert decision.drop == 4


def test_an_improvement_is_quiet(rule):
    assert rule.evaluate_posture_alert(CONFIG, _snap(95), _snap(80)).verdict == "quiet"


def test_two_scorers_are_never_compared(rule):
    """A score under a different policy is a different quantity; the difference is the ruler, not the estate."""
    decision = rule.evaluate_posture_alert(CONFIG, _snap(60, "v2"), _snap(95, "v1"))
    assert decision.verdict == "scorer_changed"
    assert decision.should_alert is False


def test_every_verdict_is_in_the_closed_set(rule):
    verdicts = {
        rule.evaluate_posture_alert(None, _snap(50), _snap(50)).verdict,
        rule.evaluate_posture_alert({**CONFIG, "is_enabled": False}, _snap(50), _snap(50)).verdict,
        rule.evaluate_posture_alert(CONFIG, _snap(50), None).verdict,
        rule.evaluate_posture_alert(CONFIG, _snap(50, "a"), _snap(50, "b")).verdict,
        rule.evaluate_posture_alert(CONFIG, _snap(50), _snap(50)).verdict,
        rule.evaluate_posture_alert(CONFIG, _snap(90), _snap(99)).verdict,
        rule.evaluate_posture_alert(CONFIG, _snap(90), _snap(90)).verdict,
    }
    assert verdicts <= set(rule.VERDICTS)


def test_the_history_the_alert_needs_is_in_the_same_migration():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS posture_score_snapshots" in sql
    assert "posture_score_snapshots_one_per_day UNIQUE (tenant_id, captured_on)" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql


def test_one_configuration_per_tenant_is_a_constraint_not_a_convention():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "posture_alert_config_one_per_tenant UNIQUE (tenant_id)" in sql


def test_a_threshold_outside_the_scale_is_refused_by_the_schema_and_the_route():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "threshold_score >= 0 AND threshold_score <= 100" in sql
    assert '"reason": f"{field}_out_of_range"' in API.read_text(encoding="utf-8")


def test_the_snapshot_is_taken_with_the_dashboards_own_scorer():
    """Two scoring implementations would let the tile and the alert disagree about the same estate."""
    source = SCRIPT.read_text(encoding="utf-8")
    assert "from gds_api.executive_risk_api import _COUNT_SQL, HIGH_EPSS, STALE_DAYS, score_from_counts" in source
    assert "score_from_counts(counts)" in source
    assert "def score_from_counts" not in source


def test_a_dry_run_writes_nothing():
    source = SCRIPT.read_text(encoding="utf-8")
    body = source.split("async def run(", 1)[1].split("def _deliver", 1)[0]
    dry = body.index("if not apply:")
    assert body.index("INSERT INTO posture_score_snapshots") > dry, "the insert must be after the dry-run return"
    assert "DRY_RUN: no snapshot and no notification written" in body


def test_the_capture_refuses_to_run_without_a_tenant():
    source = SCRIPT.read_text(encoding="utf-8")
    assert "NO_TENANT: GDS_TENANT_ID is not set" in source
    assert "return 2" in source


def test_the_capture_is_scheduled():
    crontab = CRONTAB.read_text(encoding="utf-8")
    lines = [l for l in crontab.splitlines() if "capture_posture_snapshot.py" in l and not l.strip().startswith("#")]
    assert len(lines) == 1
    line = lines[0]
    assert "flock -n" in line
    assert ". /opt/.env" in line
    assert "--apply" in line
    assert line.startswith("40 6 * * *"), "it must run after the 06:00 estate scan it measures"


def test_delivery_skips_loudly_when_no_channel_is_configured():
    source = SCRIPT.read_text(encoding="utf-8")
    assert "DELIVERY_SKIPPED: no channel configured" in source


def test_the_adapter_points_the_entity_at_the_config():
    source = ADAPTER.read_text(encoding="utf-8")
    assert 'PostureAlertConfig: {\n    path: "/posture-alert-config",\n  },' in source


def test_a_create_is_an_upsert_so_two_browsers_cannot_make_two_thresholds():
    source = API.read_text(encoding="utf-8")
    assert "ON CONFLICT ON CONSTRAINT posture_alert_config_one_per_tenant DO UPDATE" in source


def test_another_tenants_configuration_reads_as_not_found():
    source = API.read_text(encoding="utf-8")
    assert '"reason": "config_not_found"' in source
    assert "WHERE id = :id AND tenant_id = :tenant" in source
