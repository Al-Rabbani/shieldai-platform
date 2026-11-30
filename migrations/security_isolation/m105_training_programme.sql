-- m105: a training programme needs a module and completion records, not a claim.
--
-- WHY: six controls across cis_v8 and nis2 ask whether awareness training is established, delivered and
-- recorded. None of that can be evidenced by a sentence in a policy. This holds the module itself (versioned,
-- hashed, with the topics it covers) and, separately, who completed it and when - because "delivered" and
-- "recorded" are different claims and the second one is the one auditors ask to see.
CREATE TABLE IF NOT EXISTS training_modules (
    id bigserial PRIMARY KEY,
    tenant_id uuid NOT NULL,
    module_ref text NOT NULL,
    title text NOT NULL,
    version text NOT NULL,
    content_path text NOT NULL,
    content_sha text NOT NULL,
    audience text,
    duration_minutes integer,
    topics text[],
    owner text,
    approved_at timestamptz,
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_training_modules_ref ON training_modules (module_ref, version);

CREATE TABLE IF NOT EXISTS training_records (
    id bigserial PRIMARY KEY,
    tenant_id uuid NOT NULL,
    module_ref text NOT NULL,
    person_email text NOT NULL,
    completed_at timestamptz NOT NULL DEFAULT now(),
    method text NOT NULL,
    score_pct integer,
    attestation text
);
CREATE INDEX IF NOT EXISTS idx_training_records_person ON training_records (person_email, module_ref);

ALTER TABLE training_modules ENABLE ROW LEVEL SECURITY;
ALTER TABLE training_modules FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS training_modules_tenant ON training_modules;
CREATE POLICY training_modules_tenant ON training_modules
    USING (tenant_id = (NULLIF(current_setting('gds.tenant_id', true), ''))::uuid)
    WITH CHECK (tenant_id = (NULLIF(current_setting('gds.tenant_id', true), ''))::uuid);

ALTER TABLE training_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE training_records FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS training_records_tenant ON training_records;
CREATE POLICY training_records_tenant ON training_records
    USING (tenant_id = (NULLIF(current_setting('gds.tenant_id', true), ''))::uuid)
    WITH CHECK (tenant_id = (NULLIF(current_setting('gds.tenant_id', true), ''))::uuid);

GRANT SELECT, INSERT, UPDATE ON training_modules, training_records TO gds;
GRANT USAGE, SELECT ON SEQUENCE training_modules_id_seq, training_records_id_seq TO gds;
