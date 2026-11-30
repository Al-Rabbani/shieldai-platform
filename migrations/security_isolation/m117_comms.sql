-- m117: three things about communication that a policy cannot evidence.
--
-- NIS2 j.3 asks whether the channels the entity communicates over are secured. A document saying "we use TLS" is not
-- evidence; a handshake is. j.4 asks for an emergency channel, and an untested emergency channel is a hope. Art.23.4
-- asks that affected users are informed of significant threats, which needs a record of WHO was told, WHEN, and proof
-- the message actually left.
--
-- So: one history of TLS verifications per configured channel, one table of real end-to-end emergency tests carrying the
-- provider's own message id, and one register of notification decisions per significant threat.

CREATE TABLE IF NOT EXISTS comms_channel_checks (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL,
    channel_type        text NOT NULL,           -- email | chat | webhook
    channel_name        text NOT NULL,
    endpoint_host       text NOT NULL,
    scheme              text NOT NULL,
    tls_version         text,
    cert_days_remaining integer,
    cert_issuer         text,
    ok                  boolean NOT NULL,
    error               text,
    checked_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS emergency_channel_tests (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL,
    channel_type        text NOT NULL,
    recipient           text NOT NULL,
    provider            text NOT NULL,
    provider_message_id text,                    -- the provider's own id, which is the proof it left
    success             boolean NOT NULL,
    latency_ms          integer,
    error               text,
    notes               text,
    sent_at             timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS threat_notifications (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL,
    threat_ref          text NOT NULL,           -- the incident this decision is about
    threat_title        text NOT NULL,
    severity            text NOT NULL,
    affected_recipients jsonb NOT NULL DEFAULT '[]'::jsonb,
    decision            text NOT NULL,           -- notify | not_notify
    decision_reason     text NOT NULL,           -- a decision with no reason is not a decision
    decided_by          text NOT NULL,
    decided_at          timestamptz NOT NULL DEFAULT now(),
    channel             text,
    provider_message_id text,
    delivery_success    boolean,
    delivered_at        timestamptz,
    UNIQUE (tenant_id, threat_ref)
);

ALTER TABLE comms_channel_checks    ENABLE ROW LEVEL SECURITY;
ALTER TABLE comms_channel_checks    FORCE ROW LEVEL SECURITY;
ALTER TABLE emergency_channel_tests ENABLE ROW LEVEL SECURITY;
ALTER TABLE emergency_channel_tests FORCE ROW LEVEL SECURITY;
ALTER TABLE threat_notifications    ENABLE ROW LEVEL SECURITY;
ALTER TABLE threat_notifications    FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS comms_channel_checks_tenant_isolation ON comms_channel_checks;
CREATE POLICY comms_channel_checks_tenant_isolation ON comms_channel_checks
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS emergency_channel_tests_tenant_isolation ON emergency_channel_tests;
CREATE POLICY emergency_channel_tests_tenant_isolation ON emergency_channel_tests
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS threat_notifications_tenant_isolation ON threat_notifications;
CREATE POLICY threat_notifications_tenant_isolation ON threat_notifications
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON comms_channel_checks    TO gds;
GRANT SELECT, INSERT, UPDATE, DELETE ON emergency_channel_tests TO gds;
GRANT SELECT, INSERT, UPDATE, DELETE ON threat_notifications    TO gds;

CREATE INDEX IF NOT EXISTS idx_comms_channel_checks_recent
    ON comms_channel_checks (tenant_id, channel_name, checked_at DESC);
CREATE INDEX IF NOT EXISTS idx_emergency_tests_recent
    ON emergency_channel_tests (tenant_id, sent_at DESC);
CREATE INDEX IF NOT EXISTS idx_threat_notifications_recent
    ON threat_notifications (tenant_id, decided_at DESC);
