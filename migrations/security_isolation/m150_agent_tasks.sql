-- m150: agent_tasks, the manual work queue an operator assigns an agent.
--
-- WHY. components/settings/AgentTaskAssignModal.jsx writes a task through entities.CopilotTask.create and
-- three more components read the same entity (the agent logs drawer, the fleet performance tab, the fleet
-- page). CopilotTask had no table, so every assignment was discarded and every log panel said "No tasks
-- recorded for this agent yet" over an operator who had just assigned one.
--
-- WHY NOT mission_tasks. mission_tasks exists and already carries (tenant_id, agent_name, description,
-- status), but mission_id is NOT NULL and a manual assignment has no mission. Filling that column with a
-- synthetic mission would make every mission report show work no mission planned. The queue is a different
-- thing and gets its own table.
--
-- A QUEUE WITH NO CONSUMER IS THEATRE, so this ships with one: apps/api/run_agent_task.py claims a pending
-- row, runs the real AgenticLoop with the task as the goal, and writes the outcome back. Claiming uses
-- FOR UPDATE SKIP LOCKED so two workers cannot take the same task.
--
-- allow_writes defaults FALSE. A task typed into a modal by a human is not a mandate to change the estate,
-- and the loop is offered no mutating tool at all when this is false. Making a task able to write is a
-- deliberate second action, not the default.
--
-- No DELETE policy: a task record is a record of what someone asked an agent to do. Cancelling is a status,
-- not a deletion.
CREATE TABLE IF NOT EXISTS agent_tasks (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         uuid NOT NULL,
    agent_id          text NOT NULL,
    task_name         text NOT NULL,
    detail            text,
    explainability    text,
    -- Who asked for it. The governed execution path opens a real mission, and capability_requests.mission_id
    -- is an FK to missions(id) with a user_id, so a task with no creator can only ever run ungoverned. The
    -- worker passes this through rather than inventing a user.
    created_by        text,
    execution_id      text,
    step_number       integer NOT NULL DEFAULT 1,
    priority          integer NOT NULL DEFAULT 0,
    status            text NOT NULL DEFAULT 'pending',
    allow_writes      boolean NOT NULL DEFAULT false,
    claimed_by        text,
    claimed_at        timestamptz,
    started_at        timestamptz,
    completed_at      timestamptz,
    outcome_summary   text,
    error             text,
    duration_ms       integer,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT agent_tasks_status_check
        CHECK (status IN ('pending', 'claimed', 'running', 'completed', 'failed', 'cancelled')),
    CONSTRAINT agent_tasks_task_name_check CHECK (length(btrim(task_name)) > 0)
);

-- The claim query orders by priority then age, so the index matches it.
CREATE INDEX IF NOT EXISTS idx_agent_tasks_queue
    ON agent_tasks (tenant_id, status, priority DESC, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_agent
    ON agent_tasks (tenant_id, agent_id, created_at DESC);

ALTER TABLE agent_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_tasks FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS agent_tasks_select ON agent_tasks;
CREATE POLICY agent_tasks_select ON agent_tasks FOR SELECT
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS agent_tasks_insert ON agent_tasks;
CREATE POLICY agent_tasks_insert ON agent_tasks FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

-- UPDATE is needed for the lifecycle (pending -> claimed -> running -> completed/failed) and for nothing
-- else; a caller can still only touch rows their tenant can see, because USING and WITH CHECK both apply.
DROP POLICY IF EXISTS agent_tasks_update ON agent_tasks;
CREATE POLICY agent_tasks_update ON agent_tasks FOR UPDATE
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

COMMENT ON TABLE agent_tasks IS
    'Manual agent work queue. Claimed with FOR UPDATE SKIP LOCKED and executed by '
    'apps/api/run_agent_task.py through the real AgenticLoop. allow_writes defaults false: a typed task is '
    'not a mandate to change the estate. No DELETE policy - cancelling is a status.';
