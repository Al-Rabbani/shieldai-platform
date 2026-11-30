-- m107: an incident can now record what was investigated, what happened when, and what was contained.
--
-- WHY: nist_csf RS.AN-06, RS.AN-07 and RS.MI-01/02 ask whether investigation actions, incident metadata and
-- containment are recorded. The platform had an incidents table carrying a severity and nothing else - no
-- investigation, no timeline, no containment - so an incident could be opened and closed with no record of what
-- was done. Three tables, all tenant-forced, because incident records are the most sensitive rows the platform
-- holds.
CREATE TABLE IF NOT EXISTS incident_investigations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    investigator text NOT NULL,
    hypothesis text,
    findings text,
    actions_recorded integer NOT NULL DEFAULT 0,
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    is_exercise boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS incident_timeline (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    entry_type text NOT NULL,
    actor text NOT NULL,
    description text NOT NULL,
    evidence_ref text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS incident_containment_actions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    action_type text NOT NULL,
    target text NOT NULL,
    rationale text NOT NULL,
    executed boolean NOT NULL DEFAULT false,
    executed_at timestamptz,
    verified boolean NOT NULL DEFAULT false,
    verified_at timestamptz,
    rollback_plan text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_incident_inv_incident ON incident_investigations (incident_id);
CREATE INDEX IF NOT EXISTS idx_incident_tl_incident ON incident_timeline (incident_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_incident_cont_incident ON incident_containment_actions (incident_id);

ALTER TABLE incident_investigations ENABLE ROW LEVEL SECURITY;
ALTER TABLE incident_investigations FORCE ROW LEVEL SECURITY;
ALTER TABLE incident_timeline ENABLE ROW LEVEL SECURITY;
ALTER TABLE incident_timeline FORCE ROW LEVEL SECURITY;
ALTER TABLE incident_containment_actions ENABLE ROW LEVEL SECURITY;
ALTER TABLE incident_containment_actions FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS incident_inv_tenant ON incident_investigations;
CREATE POLICY incident_inv_tenant ON incident_investigations
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);
DROP POLICY IF EXISTS incident_tl_tenant ON incident_timeline;
CREATE POLICY incident_tl_tenant ON incident_timeline
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);
DROP POLICY IF EXISTS incident_cont_tenant ON incident_containment_actions;
CREATE POLICY incident_cont_tenant ON incident_containment_actions
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON incident_investigations TO gds;
GRANT SELECT, INSERT, UPDATE, DELETE ON incident_timeline TO gds;
GRANT SELECT, INSERT, UPDATE, DELETE ON incident_containment_actions TO gds;
