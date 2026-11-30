-- m112: a treatment decision is only a decision if it names who made it, when, and on what basis.
--
-- WHY: risk_register.treatment could be set to 'mitigate' by anything with an UPDATE grant, and a register that says
-- "mitigated" without saying who decided is the same class of claim this platform keeps having to delete. The
-- framework (docs/security/risk-management-framework.md section 3) says the platform scores risk and the owner
-- decides what to do about it, so the owner's act has to be recorded as an act: an author, a timestamp and the
-- words that authorised it. The collector now fails a decided row that carries no author.
--
-- These three columns are deliberately NOT in the builder's INSERT or its ON CONFLICT clause: a daily re-score must
-- never be able to write, rewrite or clear a decision record.
ALTER TABLE risk_register ADD COLUMN IF NOT EXISTS treatment_decided_by text;
ALTER TABLE risk_register ADD COLUMN IF NOT EXISTS treatment_decided_at timestamptz;
ALTER TABLE risk_register ADD COLUMN IF NOT EXISTS treatment_basis text;
