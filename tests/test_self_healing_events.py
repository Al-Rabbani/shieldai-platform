"""Self-healing events: the repairs the platform actually performed, and whether anyone re-checked them.

MEASURED 23 Dec 2026. BlueTeamCommandPage listed SelfHealingEvent for its "auto-remediated" tile. No
self_healing_events table has ever existed, so the tile read "not recorded here" while remediation_plans (m045)
held every repair that ran: the fix, its risk, whether an approval gate applied, who executed it, and the result
of re-running the check that raised the finding.

WHAT THESE TESTS HOLD:
  - a drafted plan is not a self-healing event: only executed_at set counts;
  - success is true only for 'verified', false only for 'failed', null when the plan ran but was never
    re-checked - the third state that makes the tile honest;
  - was_automated reflects requires_approval === false, which is what the plan declared, not a guess about who
    approved;
  - healing_seconds exists only where a verification did;
  - an unreadable list is not "nothing was ever repaired";
  - sort is a closed map.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

from fastapi import HTTPException  # noqa: E402

from gds_api import self_healing_api as api  # noqa: E402

PAGE = ROOT / "apps" / "web" / "src" / "pages" / "BlueTeamCommandPage.jsx"
EXECUTED = dt.datetime(2026, 12, 22, 8, 0, tzinfo=dt.timezone.utc)
VERIFIED = dt.datetime(2026, 12, 22, 8, 4, 30, tzinfo=dt.timezone.utc)


def _row(**overrides):
    row = {
        "id": "44444444-4444-4444-4444-444444444444",
        "finding_id": "55555555-5555-5555-5555-555555555555",
        "remediation_type": "config_change",
        "fix_description": "Add HSTS header to api.globaldigitalsecurity.io",
        "status": "verified",
        "risk_level": "low",
        "requires_approval": False,
        "approved_by": None,
        "executed_by": "automated:fix_scheduler",
        "executed_at": EXECUTED,
        "verified_at": VERIFIED,
        "verification_result": {"type": "header_recheck", "missing": []},
    }
    row.update(overrides)
    return api.self_healing_row(row)


def test_a_verified_repair_is_a_success_with_real_elapsed_time():
    row = _row()
    assert row["success"] is True
    assert row["healing_seconds"] == 270
    assert row["healing_action"].startswith("Add HSTS")
    assert row["triggered_at"].startswith("2026-12-22T08:00")


def test_a_failed_recheck_is_a_failure_not_a_success():
    assert _row(status="failed")["success"] is False


def test_an_executed_plan_never_rechecked_states_null():
    """The third state: it ran, nobody re-ran the check, so neither success nor failure is known."""
    row = _row(status="executed", verified_at=None)
    assert row["success"] is None
    assert row["healing_seconds"] is None


def test_an_unrecognised_status_is_not_guessed():
    assert _row(status="pending")["success"] is None
    assert _row(status=None)["success"] is None


def test_automated_means_no_approval_gate_was_declared():
    assert _row(requires_approval=False)["was_automated"] is True
    assert _row(requires_approval=True, approved_by="president@globaldigitalstreams.com")["was_automated"] is False


def test_unrecorded_fields_are_null_not_zero():
    row = _row()
    for field in ("asset", "before_state", "after_state", "risk_before", "risk_after"):
        assert row[field] is None, field


def test_an_empty_verification_object_is_reported_as_absent():
    assert _row(verification_result={})["verification"] is None
    assert _row(verification_result={"type": "tls_recheck"})["verification"] == {"type": "tls_recheck"}


def test_sort_is_a_closed_map():
    assert api.order_by("-triggered_at") == "executed_at DESC"
    assert api.order_by(None) == api.DEFAULT_ORDER
    with pytest.raises(HTTPException) as caught:
        api.order_by("; DROP TABLE remediation_plans")
    assert caught.value.status_code == 400


def test_only_executed_plans_are_events_and_the_tenant_is_bound():
    body = (ROOT / "apps" / "api" / "gds_api" / "self_healing_api.py").read_text(encoding="utf-8").split('"""', 2)[2]
    assert "FROM remediation_plans" in body
    assert "AND executed_at IS NOT NULL" in body
    assert "WHERE tenant_id = CAST(:tenant AS uuid)" in body
    assert "ORDER BY {ordering}" in body


def test_the_page_cannot_render_an_unreadable_list_as_zero():
    page = PAGE.read_text(encoding="utf-8")
    assert 'base44.entities.SelfHealingEvent.list("-triggered_at", 50).catch(() => null)' in page
    assert "healingRead ? healingRows.filter((h) => h.success === true).length : null" in page
    assert "h.success === null" in page
    assert "h.was_automated === true" in page
    # the old unconditional count treated any truthy success as an auto-remediation
    assert "healingEvents.filter((h) => h.success).length" not in page
