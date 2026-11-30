-- m120_ai_system_governance: the fields the AI RMF needs, on the registry that already exists.
--
-- ai_models already records five GPT-4.1 call sites in live use, and every one of them carried risk_class='unclassified'
-- and approved=false. Nothing recorded what the system is FOR, who is answerable for it, or which roles are involved,
-- so GOVERN-2.1 (accountable owner), MAP-1.1 (intended purpose) and MAP-2.1 (cross-disciplinary roles) could not be
-- measured at all. These columns are the governance record; the values are seeded from what each call site does.

ALTER TABLE ai_models
    ADD COLUMN IF NOT EXISTS system_key             text,
    ADD COLUMN IF NOT EXISTS intended_purpose       text,
    ADD COLUMN IF NOT EXISTS accountable_owner      text,
    ADD COLUMN IF NOT EXISTS owner_assigned_at      timestamptz,
    ADD COLUMN IF NOT EXISTS cross_disciplinary_roles jsonb,
    ADD COLUMN IF NOT EXISTS eu_ai_act_class        text,
    ADD COLUMN IF NOT EXISTS classification_basis   text,
    ADD COLUMN IF NOT EXISTS data_classes           text[],
    ADD COLUMN IF NOT EXISTS human_oversight        text,
    ADD COLUMN IF NOT EXISTS privacy_assessed_at    timestamptz,
    ADD COLUMN IF NOT EXISTS dpia_ref               text,
    ADD COLUMN IF NOT EXISTS metrics_approach_ref   text,
    ADD COLUMN IF NOT EXISTS governance_reviewed_at timestamptz;

CREATE INDEX IF NOT EXISTS ix_ai_models_system_key ON ai_models (tenant_id, system_key);

COMMENT ON COLUMN ai_models.intended_purpose IS
    'What this call site is for, in the words of what the code does. Not a marketing statement.';
COMMENT ON COLUMN ai_models.cross_disciplinary_roles IS
    'Who holds which role for this system. A one-person company records one person holding several roles, plainly.';
COMMENT ON COLUMN ai_models.eu_ai_act_class IS
    'limited_risk / minimal_risk / high_risk, with classification_basis stating why. Never inferred silently.';
