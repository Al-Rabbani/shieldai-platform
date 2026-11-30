-- m109: threat intelligence that was actually received, with the fetch that received it.
--
-- WHY: nist_csf ID.RA-02 asks whether threat intelligence is received from information sharing sources, and
-- ID.RA-04 asks whether likelihood and impact are identified. The platform had no intel table of any kind, while
-- 473 findings already carried a CVE id and 2,339 findings existed - so likelihood could have been measured and
-- was not. Two tables: the advisories themselves, and a record of every fetch, because "we ingest KEV" is a claim
-- and a fetch row with a timestamp and a count is evidence.
CREATE TABLE IF NOT EXISTS threat_intel_advisories (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    cve_id text NOT NULL,
    source text NOT NULL,
    title text,
    kev_listed boolean NOT NULL DEFAULT false,
    kev_date_added date,
    kev_due_date date,
    ransomware_use boolean NOT NULL DEFAULT false,
    epss_score numeric(6,5),
    epss_percentile numeric(6,5),
    affects_our_estate boolean NOT NULL DEFAULT false,
    affected_finding_count integer NOT NULL DEFAULT 0,
    fetched_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, cve_id)
);

CREATE TABLE IF NOT EXISTS intel_sync_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    source text NOT NULL,
    succeeded boolean NOT NULL,
    entries_received integer NOT NULL DEFAULT 0,
    entries_stored integer NOT NULL DEFAULT 0,
    estate_matches integer NOT NULL DEFAULT 0,
    error_message text,
    ran_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_intel_affects ON threat_intel_advisories (tenant_id, affects_our_estate);
CREATE INDEX IF NOT EXISTS idx_intel_runs ON intel_sync_runs (source, ran_at DESC);

ALTER TABLE threat_intel_advisories ENABLE ROW LEVEL SECURITY;
ALTER TABLE threat_intel_advisories FORCE ROW LEVEL SECURITY;
ALTER TABLE intel_sync_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE intel_sync_runs FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS intel_adv_tenant ON threat_intel_advisories;
CREATE POLICY intel_adv_tenant ON threat_intel_advisories
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);
DROP POLICY IF EXISTS intel_runs_tenant ON intel_sync_runs;
CREATE POLICY intel_runs_tenant ON intel_sync_runs
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON threat_intel_advisories TO gds;
GRANT SELECT, INSERT, UPDATE, DELETE ON intel_sync_runs TO gds;
