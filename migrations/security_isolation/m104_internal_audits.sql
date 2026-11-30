-- m104: an internal audit has to be a record, not a claim.
--
-- WHY: nis2 Art.21.2.f.2 asks whether an independent review or internal audit is performed. Nothing in the
-- platform recorded one, so the control could only be guessed at. This table holds the audit itself: scope,
-- method, what it found, what it could NOT conclude, and who performed it. The limitations column is the
-- important one - an audit written by the operator about the operator is not independent, and saying so in the
-- record is what stops the entry overstating its own weight.
CREATE TABLE IF NOT EXISTS internal_audits (
    id bigserial PRIMARY KEY,
    tenant_id uuid NOT NULL,
    audit_ref text NOT NULL,
    title text NOT NULL,
    scope text NOT NULL,
    method text NOT NULL,
    frameworks text,
    controls_assessed integer,
    findings_count integer DEFAULT 0,
    critical_findings integer DEFAULT 0,
    high_findings integer DEFAULT 0,
    opinion text NOT NULL,
    limitations text NOT NULL,
    performed_by text NOT NULL,
    performed_at timestamptz NOT NULL DEFAULT now(),
    next_due timestamptz,
    evidence_sha text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_internal_audits_performed ON internal_audits (performed_at DESC);

ALTER TABLE internal_audits ENABLE ROW LEVEL SECURITY;
ALTER TABLE internal_audits FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS internal_audits_tenant ON internal_audits;
CREATE POLICY internal_audits_tenant ON internal_audits
    USING (tenant_id = (NULLIF(current_setting('gds.tenant_id', true), ''))::uuid)
    WITH CHECK (tenant_id = (NULLIF(current_setting('gds.tenant_id', true), ''))::uuid);

GRANT SELECT, INSERT, UPDATE ON internal_audits TO gds;
GRANT USAGE, SELECT ON SEQUENCE internal_audits_id_seq TO gds;
