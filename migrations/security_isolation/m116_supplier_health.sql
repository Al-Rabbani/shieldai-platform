-- m116: what a supplier register cannot tell you, and the probe that can.
--
-- WHY: nine suppliers were registered with risk tiers, security terms and access reviews, and four controls still could
-- not be evidenced. Two of them ask whether the provider's ACTIVITY is monitored (NIST CSF DE.CM-06) and whether
-- third-party AI risk is MONITORED over time (AI RMF MANAGE-3.1) - and the register has no column that a probe writes,
-- so "monitored" was an assertion. A supplier that has been unreachable for a week and a supplier serving traffic look
-- identical in a table nobody measures.
--
-- So each supplier gains the endpoint the platform actually calls, and every probe is a row: status, latency,
-- reachability. History is kept rather than overwritten, because "monitored" means over time, not once.

ALTER TABLE suppliers
    ADD COLUMN IF NOT EXISTS health_check_url text;

CREATE TABLE IF NOT EXISTS supplier_health_probes (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL,
    supplier_id   uuid NOT NULL,
    supplier_name text NOT NULL,
    checked_at    timestamptz NOT NULL DEFAULT now(),
    url           text NOT NULL,
    http_status   integer,                  -- NULL when no response arrived at all
    latency_ms    integer,
    reachable     boolean NOT NULL,         -- an HTTP response of any kind counts; a 5xx does not
    error         text
);

ALTER TABLE supplier_health_probes ENABLE ROW LEVEL SECURITY;
ALTER TABLE supplier_health_probes FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS supplier_health_probes_tenant_isolation ON supplier_health_probes;
CREATE POLICY supplier_health_probes_tenant_isolation ON supplier_health_probes
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON supplier_health_probes TO gds;

CREATE INDEX IF NOT EXISTS idx_supplier_health_recent
    ON supplier_health_probes (tenant_id, supplier_id, checked_at DESC);

-- The endpoint probed is the provider's own API or status surface. A 401 or a 404 is a HEALTHY answer here: it proves
-- the service answered. Only no-response or a 5xx counts as down.
UPDATE suppliers SET health_check_url = CASE name
    WHEN 'OpenAI'              THEN 'https://api.openai.com/v1/models'
    WHEN 'Base44'              THEN 'https://app.base44.com/'
    WHEN 'Docker Hub'          THEN 'https://registry-1.docker.io/v2/'
    WHEN 'Resend'              THEN 'https://api.resend.com/emails'
    WHEN 'GitHub'              THEN 'https://api.github.com/rate_limit'
    WHEN 'Backblaze B2'        THEN 'https://api.backblazeb2.com/b2api/v2/b2_authorize_account'
    WHEN 'Amazon Web Services' THEN 'https://sts.amazonaws.com/'
    WHEN 'Stripe'              THEN 'https://api.stripe.com/v1/charges'
    WHEN 'Hostinger'           THEN 'https://www.hostinger.com/'
END
WHERE health_check_url IS NULL AND name IN (
    'OpenAI','Base44','Docker Hub','Resend','GitHub','Backblaze B2','Amazon Web Services','Stripe','Hostinger');
