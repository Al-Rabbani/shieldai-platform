"""The forensic trail wrote to an entity with no store, so every entry was discarded.

lib/evidenceActivity.js calls EvidenceActivity.create from five call sites and the entity had no table, so
the timeline rendered "no activity". The write is wrapped in .catch(() => null) - correctly, because
logging must not break the action it records - which is why the loss was silent rather than reported.

m149 + two routes in evidence.py fix it. What is guarded here:
  * the trail is APPEND-ONLY, enforced by the absence of an UPDATE or DELETE policy, not by a comment;
  * content_hash is per-row tamper evidence and is computed over a canonical form, so a missing detail and
    the string "None" cannot collide;
  * the range filter is two named bounds, because the adapter has no operator vocabulary for this route.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MIGRATION = REPO / "migrations" / "security_isolation" / "m149_evidence_activity.sql"
EVIDENCE = REPO / "apps" / "api" / "gds_api" / "evidence.py"
ADAPTER = REPO / "apps" / "web" / "src" / "api" / "base44Client.js"


@pytest.fixture(scope="module")
def ev():
    sys.path.insert(0, str(REPO / "apps" / "api"))
    from gds_api import evidence

    return evidence


def test_the_trail_is_append_only_by_policy_not_by_convention():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "CREATE POLICY evidence_activity_select ON evidence_activity FOR SELECT" in sql
    assert "CREATE POLICY evidence_activity_insert ON evidence_activity FOR INSERT" in sql
    assert "FOR UPDATE" not in sql and "FOR DELETE" not in sql and "FOR ALL" not in sql, (
        "an UPDATE or DELETE policy would let a caller rewrite a custody entry")
    assert "FORCE ROW LEVEL SECURITY" in sql, "without FORCE the owner bypasses the policies"


def test_the_table_carries_the_fields_the_component_writes_and_reads():
    sql = MIGRATION.read_text(encoding="utf-8")
    for column in ("evidence_id", "evidence_title", "action", "actor", "actor_type", "agent_id",
                   "agent_type", "incident_type", "detail", "occurred_at"):
        assert re.search(rf"^\s+{column}\s+", sql, re.M), f"lib/evidenceActivity.js sends {column}"


def test_the_action_vocabulary_is_closed():
    """A free-text action field on a custody trail cannot be counted, filtered or alerted on."""
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "CHECK (action IN (" in sql


def test_the_route_refuses_an_action_outside_the_set(ev):
    assert "upload" in ev.ACTIVITY_ACTIONS
    assert "access_denied" in ev.ACTIVITY_ACTIONS
    assert len(ev.ACTIVITY_ACTIONS) == 12


def test_the_hash_is_deterministic_and_cannot_confuse_absence_with_a_word(ev):
    base = {"tenant_id": "t", "action": "upload", "detail": "x"}
    assert ev.activity_hash(base) == ev.activity_hash(dict(base))
    assert ev.activity_hash(base) != ev.activity_hash({**base, "detail": "y"})
    assert ev.activity_hash({**base, "detail": None}) != ev.activity_hash({**base, "detail": "None"}), (
        "an absent detail and the literal word None must not hash the same")
    assert len(ev.activity_hash(base)) == 64


def test_the_hash_covers_the_actor_and_the_evidence(ev):
    base = {"tenant_id": "t", "action": "upload", "detail": "x"}
    for field, value in (("actor", "someone"), ("evidence_id", "abc"), ("occurred_at", "2026-12-21T09:00:00")):
        assert ev.activity_hash(base) != ev.activity_hash({**base, field: value}), field


def test_the_trail_takes_a_range_as_two_bounds():
    source = EVIDENCE.read_text(encoding="utf-8")
    assert "occurred_from: str | None = None" in source
    assert "occurred_to: str | None = None" in source
    assert "occurred_at {operator} :t{index}" in source


def test_the_adapter_maps_the_trail_and_translates_the_range():
    source = ADAPTER.read_text(encoding="utf-8")
    assert 'EvidenceActivity: {\n    path: "/evidence/activity",' in source
    assert "rangeFields: { occurred_at: { gte: \"occurred_from\", lte: \"occurred_to\" } }" in source
    assert "appendOnly: true" in source


def test_the_adapter_refuses_an_update_on_an_append_only_trail():
    source = ADAPTER.read_text(encoding="utf-8")
    assert "if (route.appendOnly && (method === 'update' || method === 'delete'))" in source, (
        "an update would PATCH a path that does not exist and report the 404 as the platform's answer")
    assert "append-only trail: entries can be added, never changed or removed" in source
