-- m156: the columns the action-trigger surface needs to enqueue into the queue that is actually consumed.
--
-- WHY. POST /findings/{id}/auto-remediate and its ~50 siblings in agentic/action_triggers.py built a Redis
-- AgentTaskQueue and returned {"status": "queued"}. Nothing consumes that queue: its only reader is
-- AgentExecutionLoop.start() / AgentFleetManager.start_fleet(), and neither is called by the API lifespan,
-- by any cron entry, or by any supervisor or systemd unit in this repository. main.py imports
-- AgentFleetManager and never uses it. So every one of those endpoints reported success and enqueued work
-- into a list nothing reads - the exact "task queue with no consumer is theatre" that m150's own header
-- warns about, one layer above the queue that does have a consumer.
--
-- The consumer that exists is apps/api/run_agent_task.py, on cron every 5 minutes, reading agent_tasks.
-- These columns let the trigger routes write into THAT queue instead of a private one: the task type they
-- already name, the correlation id they already mint, the payload they already build, and the approval flag
-- they already accept.
--
-- requires_approval is READ, not merely stored. run_agent_task.py refuses to claim a row that asks for
-- approval until approved_at is set, and --approve sets it. A flag that is written and never read is how the
-- queue came to be theatre in the first place.
--
-- Additive only, IF NOT EXISTS throughout: this must be safe on the restored database whether or not m150
-- landed before it.
ALTER TABLE agent_tasks ADD COLUMN IF NOT EXISTS task_type text;
ALTER TABLE agent_tasks ADD COLUMN IF NOT EXISTS correlation_id text;
ALTER TABLE agent_tasks ADD COLUMN IF NOT EXISTS payload jsonb;
ALTER TABLE agent_tasks ADD COLUMN IF NOT EXISTS requires_approval boolean NOT NULL DEFAULT false;
ALTER TABLE agent_tasks ADD COLUMN IF NOT EXISTS approved_at timestamptz;
ALTER TABLE agent_tasks ADD COLUMN IF NOT EXISTS approved_by text;

-- The worker's claim query adds this predicate, so the partial index matches the work it actually takes.
CREATE INDEX IF NOT EXISTS idx_agent_tasks_claimable
    ON agent_tasks (tenant_id, priority DESC, created_at ASC)
 WHERE status = 'pending' AND (requires_approval = false OR approved_at IS NOT NULL);

-- What is waiting for a human, in one read. A queue whose held items cannot be listed is a queue whose held
-- items are lost.
CREATE INDEX IF NOT EXISTS idx_agent_tasks_awaiting_approval
    ON agent_tasks (tenant_id, created_at DESC)
 WHERE requires_approval AND approved_at IS NULL;

COMMENT ON COLUMN agent_tasks.requires_approval IS
    'A trigger route asked for this task to wait for a person. run_agent_task.py will not claim it until approved_at is set (--approve).';
COMMENT ON COLUMN agent_tasks.task_type IS
    'The trigger surface''s own verb (auto_remediate, finding_verification, ...). Written by the route so the worker and the log can name what was asked for.';
