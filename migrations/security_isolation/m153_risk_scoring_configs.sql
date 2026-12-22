-- m153: the asset risk scoring model the settings page writes and the Assets page reads.
--
-- WHY. pages/settings/RiskScoringPage.jsx saves RiskScoringConfig through entities.RiskScoringConfig, which has
-- no table, so "Scoring model saved" was written over a discarded write and lib/riskScoring.js always fell back
-- to DEFAULT_SCORING_CONFIG. The config is genuinely read: pages/Assets.jsx loads it and weights every asset
-- score for the band distribution, so a saved model changes what an operator sees.
--
-- SCOPE, stated honestly in the schema rather than implied: these weights affect the SCORE THE UI DERIVES from
-- a stored risk_score. They are not the server's criticality model - scripts/ops/score_asset_criticality.py
-- assigns a low/medium/high/critical TIER from asset category and internet exposure, with no numeric weight
-- anywhere. Two models, two purposes, and neither is silently overwriting the other.
CREATE TABLE IF NOT EXISTS risk_scoring_configs (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL REFERENCES tenants(id),
    name                text NOT NULL,
    -- One weight per asset type, multiplying the stored base score. Zero is meaningful (a type that should not
    -- move the number); negative is not, because a negative weight turns a worse asset into a better score.
    database_weight     numeric(4,2) NOT NULL DEFAULT 1.40 CHECK (database_weight >= 0),
    ai_model_weight     numeric(4,2) NOT NULL DEFAULT 1.50 CHECK (ai_model_weight >= 0),
    api_weight          numeric(4,2) NOT NULL DEFAULT 1.10 CHECK (api_weight >= 0),
    storage_weight      numeric(4,2) NOT NULL DEFAULT 1.00 CHECK (storage_weight >= 0),
    container_weight    numeric(4,2) NOT NULL DEFAULT 0.90 CHECK (container_weight >= 0),
    serverless_weight   numeric(4,2) NOT NULL DEFAULT 0.90 CHECK (serverless_weight >= 0),
    compute_weight      numeric(4,2) NOT NULL DEFAULT 0.80 CHECK (compute_weight >= 0),
    -- Band boundaries on a 0..100 scale, ordered so every band is reachable. An inverted pair (critical below
    -- high) makes a whole band unreachable while the page still shows four legend entries.
    critical_threshold  integer NOT NULL DEFAULT 85 CHECK (critical_threshold BETWEEN 0 AND 100),
    high_threshold      integer NOT NULL DEFAULT 70 CHECK (high_threshold BETWEEN 0 AND 100),
    medium_threshold    integer NOT NULL DEFAULT 40 CHECK (medium_threshold BETWEEN 0 AND 100),
    is_active           boolean NOT NULL DEFAULT true,
    updated_by          text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT risk_scoring_thresholds_ordered
        CHECK (critical_threshold > high_threshold AND high_threshold > medium_threshold)
);

-- At most one active model per tenant, enforced by the database: lib/riskScoring.js picks the first active row
-- it is given, so two active models would make the score depend on row order.
CREATE UNIQUE INDEX IF NOT EXISTS uq_risk_scoring_configs_active
    ON risk_scoring_configs (tenant_id) WHERE is_active;

CREATE INDEX IF NOT EXISTS idx_risk_scoring_configs_recent
    ON risk_scoring_configs (tenant_id, updated_at DESC);

ALTER TABLE risk_scoring_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE risk_scoring_configs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS risk_scoring_configs_tenant_isolation ON risk_scoring_configs;
CREATE POLICY risk_scoring_configs_tenant_isolation ON risk_scoring_configs
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

COMMENT ON TABLE risk_scoring_configs IS
    'The asset weighting model the Assets page applies for display. Not the server criticality tier model.';
