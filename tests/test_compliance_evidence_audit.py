"""The compliance evidence audit log, read from the custody trail that actually records it.

MEASURED 23 Dec 2026. ComplianceAuditLogPage listed ComplianceEvidenceAudit, an entity with no table, so the page
said "No evidence activity in this range yet" for every tenant. evidence_activity (m149) is an append-only,
FORCE-RLS chain-of-custody trail: every evidence action with its actor, actor type, detail, occurred_at and a
sha256 over the row's own canonical content. GET /evidence/activity serves it.

WHAT THESE TESTS HOLD:
  - the page's event vocabulary is the trail's own action set, because the words it filtered on
    (evidence_created / evidence_synced / bundle_exported) are not actions this platform records;
  - the framework filter is gone: a custody entry names the evidence, the action and the actor, not a framework;
  - the tiles count actions that exist (writes, verifications, denials) rather than portal syncs, which cannot
    happen here because gdsCompliancePortalSync is refused on this host;
  - an unreadable trail is not an empty one;
  - the route it is mapped to is the append-only one, not a writable table.
"""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
PAGE = ROOT / "apps" / "web" / "src" / "pages" / "compliance" / "ComplianceAuditLogPage.jsx"
ADAPTER = ROOT / "apps" / "web" / "src" / "api" / "base44Client.js"
EVIDENCE_API = ROOT / "apps" / "api" / "gds_api" / "evidence.py"
MIGRATION = ROOT / "migrations" / "security_isolation" / "m149_evidence_activity.sql"


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _trail_actions() -> set[str]:
    """The action set, read from the CHECK constraint that enforces it rather than from the page."""
    sql = MIGRATION.read_text(encoding="utf-8")
    match = re.search(r"action IN \((.*?)\)\s*\)\s*;", sql, re.S)
    assert match, "the action CHECK must still be in m149"
    return set(re.findall(r"'([a-z_]+)'", match.group(1)))


def test_the_page_only_offers_actions_the_trail_can_record():
    page = _page()
    styled = set(re.findall(r"^\s{2}([a-z_]+): \{ label:", page, re.M))
    assert styled, "EVENT_STYLE must exist"
    assert styled <= _trail_actions(), f"these are not trail actions: {sorted(styled - _trail_actions())}"


def test_the_words_the_page_used_to_filter_on_are_not_actions():
    actions = _trail_actions()
    for word in ("evidence_created", "evidence_updated", "evidence_synced", "bundle_exported"):
        assert word not in actions


def test_the_page_no_longer_filters_by_framework():
    page = _page()
    assert "setFramework" not in page
    assert "All frameworks" not in page
    assert "Framework is not recorded on a custody entry" in page


def test_the_tiles_count_actions_that_exist():
    page = _page()
    assert "Integrity verifications" in page
    assert 'event.event_type === "verify"' in page
    assert 'event.event_type === "access_denied"' in page
    assert "Portal syncs" not in page
    assert "Last sync by framework" not in page


def test_an_unreadable_trail_is_not_an_empty_one():
    page = _page()
    assert "setUnreadable(true)" in page
    assert "could not be read" in page
    assert "not the same as no activity" in page


def test_the_trail_is_mapped_to_the_append_only_route():
    adapter = re.sub(r"/\*.*?\*/", "", ADAPTER.read_text(encoding="utf-8"), flags=re.S)
    assert "ComplianceEvidenceAudit: { path: '/evidence/activity' }" in adapter
    migration = MIGRATION.read_text(encoding="utf-8")
    assert "FORCE ROW LEVEL SECURITY" in migration
    assert "No UPDATE or DELETE policy exists" in migration


def test_the_route_returns_the_items_the_adapter_reads():
    api = EVIDENCE_API.read_text(encoding="utf-8")
    assert '@router.get("/activity")' in api
    assert '"items": items' in api, "the adapter reads items/results/rows/data/records"
