-- m113: a record of what each release changed, what the security gate measured, and whether it was actually promoted.
--
-- WHY: the deploy path ran tests and smoke and nothing else. No secret scan, no static analysis, no dependency check,
-- and no record of the change itself, so "security testing is performed before release" (nis2 Art.21.2.e.4) and
-- "changes are assessed for risk impact, recorded and tracked" (nist_csf ID.RA-07) were both unmeasured.
--
-- `promoted` is the column that matters: the gate runs BEFORE anything is installed, so a passing verdict is not a
-- release. Only a deploy that reaches smoke ok sets promoted, and the collector compares the newest promoted sha with
-- the sha the running API reports. A record is evidence of a change, not evidence of a deploy.
CREATE TABLE IF NOT EXISTS release_records (
    id                  bigserial PRIMARY KEY,
    tenant_id           uuid NOT NULL,
    sha                 text NOT NULL,
    branch              text,
    previous_sha        text,
    files_changed       integer,
    insertions          integer,
    deletions           integer,
    areas               jsonb,
    change_risk         text,
    gate_verdict        text NOT NULL DEFAULT 'pending',
    blocked_reason      text,
    secret_findings     integer DEFAULT 0,
    secret_status       text,
    sast_errors         integer DEFAULT 0,
    sast_status         text,
    sast_files_scanned  integer DEFAULT 0,
    sast_files_skipped  integer DEFAULT 0,
    dep_vulns           integer DEFAULT 0,
    dep_critical        integer DEFAULT 0,
    dep_high            integer DEFAULT 0,
    dep_status          text,
    new_criticals       jsonb,
    scanner_versions    jsonb,
    duration_seconds    numeric(8, 2),
    promoted            boolean NOT NULL DEFAULT false,
    promoted_at         timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, sha)
);

ALTER TABLE release_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE release_records FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS release_records_tenant ON release_records;
CREATE POLICY release_records_tenant ON release_records
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE ON release_records TO gds;
GRANT USAGE, SELECT ON SEQUENCE release_records_id_seq TO gds;
CREATE INDEX IF NOT EXISTS idx_release_records_promoted ON release_records (promoted_at DESC) WHERE promoted;
