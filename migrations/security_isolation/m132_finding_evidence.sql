-- m132: bind a pentest finding to the bytes that prove it.
--
-- The platform kept a truncated snippet in raw_data and called that evidence. A snippet is a
-- claim about a response, not the response. This table links a finding in EITHER store to one
-- or more blobs in the shared evidence store, and records the hash on the link as well as on
-- the evidence row, so a link that points at a rewritten blob is detectable instead of trusted.
--
-- finding_id is text because the two stores key differently (findings.id is uuid,
-- security_findings.id is integer). `store` names which table the id belongs to, so a join can
-- never silently match the wrong store - an integer 42 and a uuid are not comparable, but two
-- different findings could both be "42" across stores.
--
-- direction distinguishes the request from the response and, later, the retest pair: a retest
-- that closes a finding has to keep both the original response and the one that disproved it.

CREATE TABLE IF NOT EXISTS finding_evidence (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL,
    store               text NOT NULL,
    finding_id          text NOT NULL,
    evidence_id         uuid NOT NULL REFERENCES evidence(id) ON DELETE RESTRICT,
    direction           text NOT NULL,
    method              text,
    url                 text,
    status_code         integer,
    request_sha256      text,
    response_sha256     text,
    captured_at         timestamptz NOT NULL DEFAULT now(),
    captured_by_user_id uuid,
    CONSTRAINT finding_evidence_store_check
        CHECK (store IN ('findings', 'security_findings')),
    CONSTRAINT finding_evidence_direction_check
        CHECK (direction IN ('request', 'response', 'tool_output', 'retest_before', 'retest_after')),
    -- An HTTP exchange without a URL is not replayable, and the retest engine replays from it.
    CONSTRAINT finding_evidence_url_required
        CHECK (direction = 'tool_output' OR url IS NOT NULL),
    CONSTRAINT finding_evidence_hash_recorded
        CHECK ((direction = 'request' AND request_sha256 IS NOT NULL)
            OR (direction <> 'request' AND response_sha256 IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS ix_finding_evidence_finding
    ON finding_evidence (tenant_id, store, finding_id);
CREATE INDEX IF NOT EXISTS ix_finding_evidence_evidence
    ON finding_evidence (evidence_id);

ALTER TABLE finding_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE finding_evidence FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS finding_evidence_tenant ON finding_evidence;
CREATE POLICY finding_evidence_tenant ON finding_evidence
    USING (tenant_id = (NULLIF(current_setting('gds.tenant_id', true), ''))::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON finding_evidence TO gds;

COMMENT ON TABLE finding_evidence IS
    'Links a pentest finding to the stored request/response or tool output that proves it. The hash is re-computed from the blob on read, never trusted from this row.';
