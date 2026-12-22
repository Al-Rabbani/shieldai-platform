-- m154: the per-asset-type auto-remediation policy, defaulting to OFF.
--
-- WHY. pages/settings/AutoRemediationPage.jsx offered eleven switches and saved them to AutoRemediationPolicy,
-- which had no table. Worse than an unsaved switch: it rendered each type as ENABLED through
-- `policyFor(type)?.is_enabled !== false`, so the page showed auto-remediation switched on for all eleven
-- types while no policy existed anywhere. For an automatic change to the estate, absence must read OFF.
--
-- THE DEFAULT IS IN THE SCHEMA, NOT THE CALLER: is_enabled has no default of true and no row means disabled.
-- The gate in apps/api/gds_api/remediation_policy.py fails closed, and the only path in the platform that acts
-- without a person asking (remediation.auto_remediate_finding) consults it before it does anything.
--
-- asset_type is CHECKed against the eleven the settings page offers. A row for 'database ' with a trailing
-- space, or for a type no page offers, would never match a finding and would look like an enabled policy.
CREATE TABLE IF NOT EXISTS auto_remediation_policies (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants(id),
    asset_type   text NOT NULL CHECK (asset_type IN (
                    'compute', 'container', 'serverless', 'database', 'storage', 'ai_model',
                    'api', 'repository', 'vm', 'cloud', 'domain')),
    is_enabled   boolean NOT NULL DEFAULT false,
    -- Why this type is switched on or off. An automation decision with no stated reason cannot be reviewed.
    reason       text,
    created_by   text,
    updated_by   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT auto_remediation_policies_tenant_type_key UNIQUE (tenant_id, asset_type)
);

CREATE INDEX IF NOT EXISTS idx_auto_remediation_policies_tenant
    ON auto_remediation_policies (tenant_id, is_enabled);

ALTER TABLE auto_remediation_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE auto_remediation_policies FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS auto_remediation_policies_tenant_isolation ON auto_remediation_policies;
CREATE POLICY auto_remediation_policies_tenant_isolation ON auto_remediation_policies
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

COMMENT ON TABLE auto_remediation_policies IS
    'One row per tenant per asset type. No row means auto-remediation is DISABLED for that type; only an explicit is_enabled=true allows the pipeline to act without a person asking.';
COMMENT ON COLUMN auto_remediation_policies.reason IS
    'Why the type is on or off. An automation switch with no recorded reason cannot be reviewed or defended.';
