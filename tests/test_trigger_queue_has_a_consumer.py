"""The action-trigger surface enqueued into a queue nothing drained, and reported success.

agentic/action_triggers.py was built against `AgentTaskQueue`, a Redis queue. Its only reader is
`AgentExecutionLoop.start()` / `AgentFleetManager.start_fleet()`, and NOTHING in this repository calls either:
main.py imports AgentFleetManager and never uses it, and no cron entry, supervisor program or systemd unit
starts the loop. So every trigger endpoint - including POST /findings/{id}/auto-remediate - answered
`{"status": "queued"}` and put the task where nothing would look.

The queue that IS drained is agent_tasks, claimed by apps/api/run_agent_task.py on cron every 5 minutes.
m150's own header calls a queue with no consumer "theatre"; this defect was one layer above the queue that
had a consumer.

`requires_approval` was the second half: the routes accepted it, stored it, and no code read it, so "requires
approval" meant "runs in five minutes anyway".

These guards recompute the wiring rather than trusting it.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MAIN = REPO / "apps" / "api" / "gds_api" / "main.py"
QUEUE = REPO / "apps" / "api" / "gds_api" / "agentic" / "task_queue_pg.py"
WORKER = REPO / "apps" / "api" / "run_agent_task.py"
MIGRATION = REPO / "migrations" / "security_isolation" / "m156_agent_tasks_trigger_columns.sql"


def test_the_trigger_router_is_handed_the_queue_that_is_consumed():
    source = MAIN.read_text(encoding="utf-8")
    match = re.search(r"ActionTriggerRouter\(queue=([A-Za-z_][\w.]*)", source)
    assert match, "the trigger router is no longer constructed in main.py in a form this test can read"
    handed = match.group(1)
    if handed != "PostgresTaskQueue":
        # The router is usually handed a module-level variable, so follow it to what constructs it rather
        # than asserting on the name of the variable. A guard that reads the call site only sees the alias.
        built = re.search(rf"^{re.escape(handed)}\s*=\s*([A-Za-z_][\w.]*)\(", source, re.M)
        assert built, f"{handed} is passed to the router but this test cannot find what constructs it"
        handed = built.group(1)
    assert handed == "PostgresTaskQueue", (
        f"the trigger router writes to {handed}; only agent_tasks is drained by run_agent_task.py"
    )
    assert "from gds_api.agentic.task_queue_pg import PostgresTaskQueue" in source


def test_nothing_consumes_the_redis_queue_so_it_must_not_carry_requests():
    """The premise of the fix, asserted: if a consumer appears, this test should be revisited deliberately."""
    hits = []
    for path in (REPO / "apps" / "api").rglob("*.py"):
        text_ = path.read_text(encoding="utf-8", errors="ignore")
        for name in ("AgentExecutionLoop(", "start_fleet("):
            if name in text_ and path.name not in {"execution.py", "execution_engine.py"}:
                hits.append(f"{path.relative_to(REPO)}:{name}")
    assert not hits, f"a consumer of the Redis queue now exists: {hits}. Revisit the router wiring."


def test_the_queue_writes_the_table_the_worker_claims():
    queue = QUEUE.read_text(encoding="utf-8")
    assert "INSERT INTO agent_tasks" in queue
    for column in ("task_type", "correlation_id", "payload", "requires_approval"):
        assert column in queue, f"the queue does not write {column}, which m156 adds for it"
    assert "pending" in queue, "the returned status must be the status the worker actually selects on"


def test_a_task_with_no_tenant_is_refused_rather_than_written():
    """Every claim is tenant-predicated under FORCE RLS, so a tenantless row could never be taken."""
    queue = QUEUE.read_text(encoding="utf-8")
    assert "raise ValueError" in queue
    assert "tenantless task can never be claimed" in queue


def test_the_worker_will_not_claim_a_task_waiting_for_approval():
    worker = WORKER.read_text(encoding="utf-8")
    claim = worker[worker.index("_CLAIM_SQL"):worker.index("RETURNING t.id")]
    assert re.search(r"requires_approval = false OR approved_at IS NOT NULL", claim), (
        "the claim query ignores requires_approval, so asking for approval changes nothing"
    )


def test_approval_has_a_way_to_be_given():
    """A held task with no release is a stuck row, not a control."""
    worker = WORKER.read_text(encoding="utf-8")
    assert "async def approve(" in worker
    assert '"--approve"' in worker
    assert "approved_at = now()" in worker
    assert 'status = \'pending\' AND requires_approval' in worker


def test_the_migration_adds_exactly_the_columns_the_queue_writes():
    sql = MIGRATION.read_text(encoding="utf-8")
    added = set(re.findall(r"ADD COLUMN IF NOT EXISTS (\w+)", sql))
    assert {"task_type", "correlation_id", "payload", "requires_approval", "approved_at", "approved_by"} <= added
    assert "IF NOT EXISTS" in sql, "the migration must be safe on a database where m150 landed or did not"
