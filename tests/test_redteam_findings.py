"""Attack findings: what an offensive run produced, and what nobody validated.

MEASURED 22 Dec 2026. RedTeamCommandPage listed AttackFinding, which had no store, so the page could not show a
single offensive finding. They exist: tool_executor.py writes each hit into `findings` (status 'observed') and
pentest_finding_provenance (m140) records the task run, tool, technique and target behind it.

WHAT THESE TESTS HOLD:
  - exploited is null on every row, because nothing on this platform validates exploitation. The page counted
    `exploited === true` as "exploits validated", which could only ever read 0 over unmeasured data;
  - pending_validation comes from EDP-007 Part 9's real lifecycle, not from the status "in_review", which
    appears in no lifecycle here and so was a permanent zero;
  - an unreadable list is not a list of zero findings;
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

from gds_api import redteam_findings_api as api  # noqa: E402
from gds_api.finding_lifecycle import FINDING_STATUSES, FindingStatus  # noqa: E402

PAGE = ROOT / "apps" / "web" / "src" / "pages" / "RedTeamCommandPage.jsx"
TILES = ROOT / "apps" / "web" / "src" / "components" / "redteam" / "HermesCapabilityTiles.jsx"


def _row(**overrides):
    row = {
        "id": "33333333-3333-3333-3333-333333333333",
        "title": "Apache path traversal",
        "severity": "high",
        "status": "observed",
        "cve": "CVE-2021-41773",
        "source": "nuclei_pentest",
        "external_id": "nuclei:cve-2021-41773:https://api.example/x",
        "confidence": "confirmed",
        "kev_listed": True,
        "recommended_remediation": "Upgrade to 2.4.51",
        "tool": "nuclei",
        "technique": "cve_scan",
        "target": "api.globaldigitalsecurity.io",
        "produced_at": dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.timezone.utc),
    }
    row.update(overrides)
    return api.attack_finding_row(row)


def test_a_finding_carries_the_tool_and_target_that_produced_it():
    row = _row()
    assert (row["tool"], row["technique"], row["target"]) == ("nuclei", "cve_scan", "api.globaldigitalsecurity.io")
    assert row["detected_at"].startswith("2026-12-22T09:00")
    assert row["kev_listed"] is True


def test_exploited_is_never_true_because_nothing_validates_exploitation():
    assert _row()["exploited"] is None
    assert _row(status="validated")["exploited"] is None


def test_pending_validation_uses_the_real_lifecycle():
    pending = api.PENDING_VALIDATION_STATES
    assert pending <= FINDING_STATUSES, "every pending state must be a real FindingStatus"
    assert FindingStatus.AWAITING_VALIDATION.value in pending
    assert FindingStatus.VALIDATED.value not in pending
    assert FindingStatus.REJECTED.value not in pending
    assert _row(status="observed")["pending_validation"] is True
    assert _row(status="awaiting_validation")["pending_validation"] is True
    assert _row(status="validated")["pending_validation"] is False
    assert _row(status="closed")["pending_validation"] is False


def test_the_word_in_review_is_not_a_lifecycle_state():
    """The page filtered on it, so the tile could only ever read 0."""
    assert "in_review" not in FINDING_STATUSES


def test_an_unknown_status_is_not_counted_as_pending():
    assert _row(status="something_else")["pending_validation"] is False
    assert _row(status=None)["pending_validation"] is False


def test_sort_is_a_closed_map():
    assert api.order_by("-detected_at") == "produced_at DESC"
    assert api.order_by(None) == api.DEFAULT_ORDER
    with pytest.raises(HTTPException) as caught:
        api.order_by("-exploited")
    assert caught.value.status_code == 400


def test_the_route_joins_provenance_and_scopes_the_tenant():
    body = (ROOT / "apps" / "api" / "gds_api" / "redteam_findings_api.py").read_text(encoding="utf-8").split('"""', 2)[2]
    assert "FROM findings f" in body
    assert "JOIN LATERAL" in body and "pentest_finding_provenance pv" in body
    assert "pv.finding_id = f.id" in body and "pv.tenant_id = f.tenant_id" in body
    assert "WHERE f.tenant_id = CAST(:tenant AS uuid)" in body
    assert "ORDER BY {ordering}" in body


def test_the_page_cannot_render_an_unreadable_list_as_zero():
    page = PAGE.read_text(encoding="utf-8")
    assert 'base44.entities.AttackFinding.list("-detected_at", 200).catch(() => null)' in page
    assert "attackFindings === null ? null : findingRows" in page
    assert 'f.exploited === true' not in page
    assert 'f.status === "in_review"' not in page


def test_the_tile_reports_findings_without_claiming_validation():
    tiles = TILES.read_text(encoding="utf-8")
    assert "findingsProduced" in tiles
    # the stat itself must never claim a validation; the tile TITLE ("Exploit Validation") is the feature name
    stat_line = next(line for line in tiles.splitlines() if "pending review of" in line)
    assert "validated" not in stat_line.lower()
    assert "pending review of" in stat_line
