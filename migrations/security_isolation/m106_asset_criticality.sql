-- m106: assets carry a criticality tier and the rule that produced it.
--
-- WHY: nist_csf ID.AM-05 asks whether assets are prioritised by classification and criticality. The platform held
-- 145 cloud assets and no criticality at all, so every finding was equally urgent and the register could only
-- guess at the control. A tier alone would not be auditable, so the rationale (which rule fired) is stored beside
-- it and the scoring job is deterministic, so re-running it reproduces the same answer.
ALTER TABLE cloud_assets ADD COLUMN IF NOT EXISTS criticality_tier text;
ALTER TABLE cloud_assets ADD COLUMN IF NOT EXISTS criticality_rationale text;
ALTER TABLE cloud_assets ADD COLUMN IF NOT EXISTS criticality_scored_at timestamptz;
CREATE INDEX IF NOT EXISTS idx_cloud_assets_criticality ON cloud_assets (criticality_tier);
