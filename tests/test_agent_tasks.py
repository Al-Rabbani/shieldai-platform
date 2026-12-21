"""The manual agent work queue: an operator assigns a task, and something has to run it.

components/settings/AgentTaskAssignModal.jsx wrote through entities.CopilotTask.create and three more
components read the same entity. CopilotTask had no table, so every assignment was discarded and every log
panel said "No tasks recorded for this agent yet" over an operator who had just assigned one.

A queue with no consumer would repeat the same lie one layer down, so m150 ships with
apps/api/run_agent_task.py. What is guarded here:
  * the claim is FOR UPDATE SKIP LOCKED, so two workers take different tasks;
  * a client cannot create a task already marked completed, or attribute it to another user;
  * allow_writes is false unless it is literally true;
  * a task that never ran is 'failed', never 'completed';
  * the consumer is actually scheduled, because a script in no crontab is the defect this session keeps
    finding.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MIGRATION = REPO / "migrations" / "security_isolation" / "m150_agent_tasks.sql"
API = REPO / "apps" / "api" / "gds_api" / "agent_tasks_api.py"
RUNNER = REPO / "apps" / "api" / "run_agent_task.py"
CRONTAB = REPO / "config" / "cron" / "root.crontab"
ADAPTER = REPO / "apps" / "web" / "src" / "api" / "base44Client.js"


@pytest.fixture(scope="module")
def runner():
    sys.path.insert(0, str(REPO / "apps" / "api"))
    import run_agent_task

    return run_agent_task


def test_the_queue_is_tenant_scoped_with_force_rls():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "tenant_id         uuid NOT NULL" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "NULLIF(current_setting('gds.tenant_id', true), '')::uuid" in sql


def test_a_task_record_is_never_deleted():
    """Cancelling is a status. A deleted task is a record of what an operator asked for, gone."""
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "FOR DELETE" not in sql and "FOR ALL" not in sql
    assert "FOR UPDATE" in sql, "the lifecycle pending -> claimed -> running -> completed needs UPDATE"


def test_writing_is_off_unless_asked_for():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "allow_writes      boolean NOT NULL DEFAULT false" in sql


def test_the_status_vocabulary_is_closed():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "CHECK (status IN ('pending', 'claimed', 'running', 'completed', 'failed', 'cancelled'))" in sql


def test_the_claim_cannot_be_taken_twice(runner):
    assert "FOR UPDATE SKIP LOCKED" in runner._CLAIM_SQL
    assert "status = 'claimed'" in runner._CLAIM_SQL
    assert "ORDER BY priority DESC, created_at ASC" in runner._CLAIM_SQL


def test_the_claim_is_committed_before_the_run(runner):
    """A run takes minutes; holding the row lock for its duration would block every other worker."""
    source = RUNNER.read_text(encoding="utf-8")
    claim = source.split("async def claim_one", 1)[1].split("async def mark_running", 1)[0]
    assert claim.index("await db.commit()") < claim.index("return dict(row)")


def test_the_outcome_write_reads_back_so_a_blind_update_is_an_error(runner):
    source = RUNNER.read_text(encoding="utf-8")
    assert "RETURNING id" in source
    assert "did not update; the session was not bound to the tenant" in source


def test_a_task_that_never_ran_is_failed_not_completed():
    source = RUNNER.read_text(encoding="utf-8")
    missing_key = source.split("if not os.environ.get(\"OPENAI_API_KEY\")", 1)[1].split("from gds_api.reasoning.bridge", 1)[0]
    assert 'status="failed"' in missing_key
    assert '"completed"' not in missing_key


def test_the_runner_refuses_to_run_without_a_tenant():
    source = RUNNER.read_text(encoding="utf-8")
    assert "NO_TENANT: GDS_TENANT_ID is not set" in source
    assert "return 2" in source


def test_the_queue_is_actually_scheduled():
    """A consumer in no crontab is the defect, not the fix."""
    crontab = CRONTAB.read_text(encoding="utf-8")
    lines = [line for line in crontab.splitlines() if "run_agent_task.py" in line and not line.strip().startswith("#")]
    assert len(lines) == 2, "one line to run the queue, one to reap abandoned claims"
    for line in lines:
        assert "flock -n" in line, "two overlapping workers would double-run the queue"
        assert ". /opt/.env" in line, "no env means no GDS_TENANT_ID and no work"
        assert ">> /var/log/gds-" in line, "an unrotated log directory grows without bound"
    assert any("--reap-stale" in line for line in lines)


def test_the_reaper_only_writes_when_applied():
    source = RUNNER.read_text(encoding="utf-8")
    reap = source.split("async def reap_stale", 1)[1].split("def main", 1)[0]
    assert "if not apply:" in reap
    assert reap.index("if not apply:") < reap.index("UPDATE agent_tasks SET status = 'failed'")


def test_a_create_cannot_choose_its_own_status_or_creator():
    source = API.read_text(encoding="utf-8")
    insert = source.split("INSERT INTO agent_tasks", 1)[1].split("RETURNING", 1)[0]
    assert "'pending'" in insert, "a client must not be able to post an already-completed task"
    assert ":status" not in insert
    assert '"created_by": str(getattr(current_user, "user_id", "") or "") or None' in source


def test_an_unknown_agent_is_refused_with_the_registry_as_the_reason():
    source = API.read_text(encoding="utf-8")
    assert "if agent_id not in AGENT_REGISTRY:" in source
    assert '"reason": "unknown_agent"' in source


def test_writing_is_off_unless_the_body_says_true():
    source = API.read_text(encoding="utf-8")
    assert '"allow_writes": body.get("allow_writes") is True' in source, (
        "a truthy string from a form post is not consent for an agent to change the estate")


def test_the_adapter_points_the_entity_at_the_queue():
    source = ADAPTER.read_text(encoding="utf-8")
    assert 'CopilotTask: {\n    path: "/agent-tasks",\n  },' in source


def test_the_prefix_is_not_under_agents_slash_name():
    """agents_router owns GET /agents/{name}; /agents/tasks would be captured and answered as an agent."""
    source = API.read_text(encoding="utf-8")
    assert 'router = APIRouter(prefix="/agent-tasks"' in source
    assert "GET /agents/{name}" in source
