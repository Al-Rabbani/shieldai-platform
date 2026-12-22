"""The Co-Pilot's history and saved answers: two surfaces that reported success over nothing.

MEASURED 22 Dec 2026. components/copilot/SessionHistorySidebar.jsx read CopilotSession, an entity with no
table, so it rendered "No sessions yet." for every tenant while the missions existed in `missions` - every
Co-Pilot mission, and every chat turn, is a mission row. components/shared/AIResponseModal.jsx offered "Save
Report", swallowed the rejection from CopilotReport.create() and set the button to "Saved", which is the one
confirmation a person relies on before deciding not to keep their own copy.

WHAT THESE TESTS HOLD:
  - the session list is built from the mission row, and a channel the platform does not record is reported as
    absent rather than defaulted to web_ui;
  - a mission that ran no tasks stays visible, because a mission that failed before planning is a session
    that happened;
  - a saved report with no title or no body is refused, because an empty saved report is a row claiming a
    document exists;
  - the author is the caller, never a field the browser sends;
  - the modal only says "Saved" when the platform returned a row, and shows the failure otherwise.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import pathlib
import re
import sys

import pytest
from fastapi import HTTPException

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

from gds_api import copilot_history_api as history  # noqa: E402

MIGRATION = ROOT / "migrations" / "security_isolation" / "m155_copilot_reports.sql"
MODAL = ROOT / "apps" / "web" / "src" / "components" / "shared" / "AIResponseModal.jsx"
SIDEBAR = ROOT / "apps" / "web" / "src" / "components" / "copilot" / "SessionHistorySidebar.jsx"
ADAPTER = ROOT / "apps" / "web" / "src" / "api" / "base44Client.js"


def _code_only(source: str) -> str:
    """Comments are not code. A guard anchored on a phrase that also appears in an explanatory comment
    matches the COMMENT, which has caught this repository before.

    Only the LEADING docstring is removed. An earlier version stripped every triple-quoted block, which
    deleted the SQL strings these tests assert on - the assertion then failed against code that was correct.
    """
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    source = re.sub(r"^\s*//.*$", "", source, flags=re.M)
    source = re.sub(r"^\s*#.*$", "", source, flags=re.M)
    if source.lstrip().startswith('"""'):
        head, _, rest = source.lstrip().partition('"""')
        _, _, body = rest.partition('"""')
        source = body
    return source


class _User:
    def __init__(self, tenant="11111111-1111-1111-1111-111111111111", uid="22222222-2222-2222-2222-222222222222"):
        self.tenant_id = tenant
        self.id = uid


# --- the session list is the mission register ------------------------------------------------------------


def test_a_session_is_built_from_the_mission_row():
    created = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.timezone.utc)
    row = history.session_row(
        {
            "id": "aaaaaaaa-0000-0000-0000-000000000001",
            "objective": "why did the risk score drop",
            "status": "completed",
            "report": "because ...",
            "mission_type": "platform_posture_check",
            "created_at": created,
            "completed_at": created,
            "conversation_thread_id": None,
            "task_count": 3,
        }
    )
    assert row["session_id"] == "aaaaaaaa-0000-0000-0000-000000000001"
    assert row["status"] == "completed"
    assert row["total_commands"] == 3
    assert row["objective"] == "why did the risk score drop"
    assert row["has_report"] is True
    assert row["created_date"].startswith("2026-12-22T09:00")


def test_a_chat_turn_is_identified_by_its_thread():
    """A person recognises the thread across turns, not the mission id of one turn."""
    row = history.session_row(
        {"id": "mission-1", "conversation_thread_id": "thread-9", "status": "completed", "created_at": None}
    )
    assert row["session_id"] == "thread-9"


def test_the_channel_is_reported_absent_because_nothing_records_it():
    row = history.session_row({"id": "m", "status": "completed", "created_at": None})
    assert row["channel"] is None, (
        "defaulting to web_ui would claim a channel no code writes; the sidebar drew a globe for every row"
    )


def test_a_mission_with_no_tasks_is_still_a_session():
    row = history.session_row({"id": "m", "status": "failed", "created_at": None, "task_count": None})
    assert row["total_commands"] == 0
    assert row["status"] == "failed"


def test_the_sessions_query_left_joins_so_an_empty_mission_is_not_hidden():
    source = _code_only((ROOT / "apps" / "api" / "gds_api" / "copilot_history_api.py").read_text(encoding="utf-8"))
    assert "LEFT JOIN mission_tasks" in source
    assert "WHERE m.tenant_id = CAST(:tenant AS uuid)" in source, "the read must be tenant-predicated"
    assert "ORDER BY m.created_at DESC" in source


# --- a saved report is a document, not a row -----------------------------------------------------------------


class _FakeResult:
    def __init__(self, row):
        self._row = row

    def mappings(self):
        return self

    def first(self):
        return self._row

    def all(self):
        return [self._row] if self._row else []


class _FakeDB:
    def __init__(self, row=None):
        self.row = row
        self.statements: list[str] = []
        self.committed = False

    async def execute(self, statement, params=None):
        self.statements.append(str(statement))
        return _FakeResult(self.row)

    async def commit(self):
        self.committed = True


def test_a_blank_title_is_refused():
    """The repository has no pytest-asyncio: async work is driven with asyncio.run, as the rest of the suite does."""
    db = _FakeDB()
    with pytest.raises(HTTPException) as caught:
        asyncio.run(history.create_report(body={"title": "   ", "executive_summary": "text"}, current_user=_User(), db=db))
    assert caught.value.status_code == 400
    assert caught.value.detail["reason"] == "title_required"
    assert db.statements == [], "a refused report must not reach the database"


def test_a_blank_body_is_refused():
    db = _FakeDB()
    with pytest.raises(HTTPException) as caught:
        asyncio.run(history.create_report(body={"title": "Risk review", "executive_summary": "  "}, current_user=_User(), db=db))
    assert caught.value.detail["reason"] == "report_body_required"


def test_the_author_comes_from_the_session_not_the_body():
    row = {
        "id": "r1", "report_type": "soc_summary", "title": "T", "audience": "security_team",
        "executive_summary": "body", "status": "ready", "created_at": None,
    }
    db = _FakeDB(row)
    asyncio.run(history.create_report(
        body={"title": "T", "executive_summary": "body", "created_by": "99999999-9999-9999-9999-999999999999"},
        current_user=_User(uid="22222222-2222-2222-2222-222222222222"),
        db=db,
    ))
    assert db.committed is True
    source = _code_only((ROOT / "apps" / "api" / "gds_api" / "copilot_history_api.py").read_text(encoding="utf-8"))
    assert '"created_by": _uid(current_user)' in source, "the body's created_by must never be used"
    assert 'body.get("created_by")' not in source


def test_the_report_table_is_tenant_scoped_and_forced():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in sql and "FORCE ROW LEVEL SECURITY" in sql
    assert "current_setting('gds.tenant_id', true)::uuid" in sql
    assert "REFERENCES tenants(id)" in sql
    assert "CHECK (length(btrim(executive_summary)) > 0)" in sql


# --- the confirmation is earned ------------------------------------------------------------------------------


def test_the_modal_only_says_saved_after_the_platform_confirms():
    source = _code_only(MODAL.read_text(encoding="utf-8"))
    assert "setSaved(true)" in source
    body = source[source.index("async function saveToReport"):source.index("async function saveToReport") + 1200]
    assert "stored.id" in body, "a response without an id is not a stored report"
    assert "catch (error)" in body and "setSaveError" in body
    assert ".catch(() => {})" not in body, "the rejection must not be swallowed again"


def test_the_sidebar_no_longer_claims_a_channel_it_does_not_have():
    source = _code_only(SIDEBAR.read_text(encoding="utf-8"))
    assert 'CHANNEL_ICON[s.channel] || "🌐"' not in source
    assert "Could not read the session history." in source


def test_both_entities_are_mapped_to_the_routes_that_serve_them():
    adapter = _code_only(ADAPTER.read_text(encoding="utf-8"))
    assert 'CopilotSession: { path: "/copilot/sessions" }' in adapter
    assert 'CopilotReport: { path: "/copilot/reports" }' in adapter


# --- the per-agent audit trail is the task lifecycle, not a second table --------------------------------------


def _task(**overrides):
    base = {
        "id": "t1",
        "agent_id": "ai-vuln-director",
        "task_name": "Re-scan production database cluster",
        "created_by": "user-7",
        "status": "completed",
        "claimed_by": "worker-1",
        "claimed_at": None,
        "started_at": None,
        "completed_at": None,
        "outcome_summary": None,
        "error": None,
        "created_at": dt.datetime(2026, 12, 22, 8, 0, tzinfo=dt.timezone.utc),
    }
    base.update(overrides)
    return base


def test_a_pending_task_produces_exactly_the_assignment_event():
    """The drawer said "no audit events" for an agent whose tasks recorded the assignment. One event, not none."""
    events = history.audit_events([_task(status="pending")])
    assert [event["event_type"] for event in events] == ["agent_assigned"]
    assert "user-7" in events[0]["action_summary"], "the caller who asked is part of the record"
    assert events[0]["pipeline_stage"] == "task_assignment"


def test_a_finished_task_produces_every_recorded_transition():
    started = dt.datetime(2026, 12, 22, 8, 5, tzinfo=dt.timezone.utc)
    done = dt.datetime(2026, 12, 22, 8, 9, tzinfo=dt.timezone.utc)
    events = history.audit_events(
        [_task(claimed_at=started, started_at=started, completed_at=done, outcome_summary="3 findings")]
    )
    kinds = [event["event_type"] for event in events]
    assert kinds == ["agent_task_completed", "agent_task_started", "agent_task_claimed", "agent_assigned"]
    assert "3 findings" in events[0]["action_summary"]


def test_a_task_that_was_assigned_and_never_claimed_shows_only_what_happened():
    """A transition that never occurred must not be emitted: an event list that invents steps is not an audit."""
    events = history.audit_events([_task(status="pending", claimed_at=None, started_at=None, completed_at=None)])
    assert len(events) == 1


def test_a_failed_task_is_a_failure_event_and_carries_the_error():
    done = dt.datetime(2026, 12, 22, 8, 9, tzinfo=dt.timezone.utc)
    events = history.audit_events(
        [_task(status="failed", completed_at=done, error="the agent was not reachable")]
    )
    assert events[0]["event_type"] == "agent_task_failed"
    assert "not reachable" in events[0]["action_summary"]


def test_no_risk_level_is_reported_because_none_was_assessed():
    """The write this replaces invented risk_level "low" and policy_verdict "pass"."""
    for task in (_task(status="pending"), _task(status="completed", completed_at=dt.datetime(2026, 12, 22, tzinfo=dt.timezone.utc))):
        for event in history.audit_events([task]):
            assert event["risk_level"] is None
            assert "policy_verdict" not in event


def test_event_ids_are_unique_per_transition_so_polls_do_not_collide():
    done = dt.datetime(2026, 12, 22, 8, 9, tzinfo=dt.timezone.utc)
    events = history.audit_events([_task(claimed_at=done, started_at=done, completed_at=done)])
    ids = [event["id"] for event in events]
    assert len(ids) == len(set(ids)) == 4


def test_the_audit_read_is_tenant_predicated_and_can_select_one_agent():
    source = _code_only((ROOT / "apps" / "api" / "gds_api" / "copilot_history_api.py").read_text(encoding="utf-8"))
    assert "FROM agent_tasks" in source
    assert "WHERE tenant_id = CAST(:tenant AS uuid)" in source
    assert 'predicate = " AND agent_id = :agent_id"' in source


def test_the_assign_modal_no_longer_writes_an_audit_row_it_cannot_verify():
    modal = _code_only(
        (ROOT / "apps" / "web" / "src" / "components" / "settings" / "AgentTaskAssignModal.jsx").read_text(encoding="utf-8")
    )
    assert "CopilotAuditLog.create" not in modal
    assert 'policy_verdict: "pass"' not in modal


def test_the_audit_entity_is_mapped_to_the_route_that_serves_it():
    adapter = _code_only(ADAPTER.read_text(encoding="utf-8"))
    assert 'CopilotAuditLog: { path: "/copilot/audit-logs" }' in adapter
