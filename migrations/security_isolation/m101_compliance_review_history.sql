-- m101: retain compliance review history.
--
-- WHY: compliance_assessments holds only the CURRENT verdict per control, so each run overwrites the last and
-- a reviewer cannot tell whether the framework was ever reviewed, let alone on a cadence. nis2 Art.21.1.d asks
-- for periodic review; a single row per control proves only that a review happened once. A trigger appends the
-- history rather than relying on every caller to remember, so the audit trail cannot be bypassed by a code path
-- that forgets to write it.
CREATE TABLE IF NOT EXISTS compliance_assessment_history (
    id bigserial PRIMARY KEY,
    tenant_id uuid,
    framework text NOT NULL,
    control_id text NOT NULL,
    control_name text,
    status text,
    severity text,
    collector text,
    observed jsonb,
    evidence_sha text,
    assessed_at timestamptz,
    run_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_cah_run_at ON compliance_assessment_history (run_at);
CREATE INDEX IF NOT EXISTS idx_cah_control ON compliance_assessment_history (framework, control_id);

CREATE OR REPLACE FUNCTION gds_record_compliance_history() RETURNS trigger AS $$
BEGIN
    INSERT INTO compliance_assessment_history
        (tenant_id, framework, control_id, control_name, status, severity, collector, observed, evidence_sha, assessed_at)
    VALUES (NEW.tenant_id, NEW.framework, NEW.control_id, NEW.control_name, NEW.status, NEW.severity,
            NEW.collector, NEW.observed, NEW.evidence_sha, NEW.assessed_at);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_compliance_history ON compliance_assessments;
CREATE TRIGGER trg_compliance_history AFTER INSERT ON compliance_assessments
    FOR EACH ROW EXECUTE FUNCTION gds_record_compliance_history();

GRANT SELECT, INSERT ON compliance_assessment_history TO gds;
GRANT USAGE, SELECT ON SEQUENCE compliance_assessment_history_id_seq TO gds;
