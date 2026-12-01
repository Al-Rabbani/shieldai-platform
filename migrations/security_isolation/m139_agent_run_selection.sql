-- m139: record WHY a run's target was chosen, so the choice is auditable after the fact.
--
-- Until now a run's target was named by the operator, and the run row carried the name and nothing
-- about the reasoning. An engagement that picks its own target on evidence would leave a row saying
-- "api.globaldigitalsecurity.io" with no way to tell whether that was the worst host in the estate
-- or the first one alphabetically. The selection - score and the reasons that produced it - is part
-- of the record, not a log line.

ALTER TABLE pentest_agent_runs
    ADD COLUMN IF NOT EXISTS selection jsonb;

COMMENT ON COLUMN pentest_agent_runs.selection IS
    'When the platform chose the target instead of the operator: the score, the reasons and what was excluded. NULL means the operator named the target.';
