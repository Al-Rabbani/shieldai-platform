-- m134: keep the egress proxy's decisions with the task run.
--
-- The proxy's log is the only record of WHY a request was refused, and the proxy is removed with
-- the task, so without this a denial is unexplainable after the fact: the run shows a task that
-- produced nothing, and nothing says whether the allowlist, the blocked ranges or a DNS failure
-- stopped it. Refusals are evidence about the control working and belong beside the run.

ALTER TABLE pentest_task_runs
    ADD COLUMN IF NOT EXISTS egress_decisions jsonb NOT NULL DEFAULT '[]'::jsonb;

COMMENT ON COLUMN pentest_task_runs.egress_decisions IS
    'The egress proxy decision log for this task: allow/deny per host with the reason. Read before the proxy is removed.';
