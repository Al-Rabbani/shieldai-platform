-- m119_corrective_actions: the register that tracks a corrective action to closure.
--
-- NIS2 Art.21.2.f.5 asks that corrective actions be tracked to closure. The platform held risks with a recorded
-- mitigate decision, failing controls and open findings, and NOTHING that carried any of them to a verified end, so
-- "tracked to closure" was unevidenced. An action here is derived from a real source, and closure requires a named
-- verifier with a method and evidence: an action cannot be closed by setting a status.

CREATE TABLE IF NOT EXISTS corrective_actions (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             uuid NOT NULL,
    action_ref            text NOT NULL,
    title                 text NOT NULL,
    description           text,
    source_type           text NOT NULL CHECK (source_type IN
                            ('compliance_gap', 'risk', 'finding', 'incident', 'audit', 'review')),
    source_ref            text NOT NULL,
    severity              text NOT NULL CHECK (severity IN ('critical', 'high', 'medium', 'low')),
    owner_email           text,
    opened_at             timestamptz NOT NULL DEFAULT now(),
    due_at                timestamptz,
    status                text NOT NULL DEFAULT 'open'
                            CHECK (status IN ('open', 'in_progress', 'verified_closed', 'accepted', 'superseded')),
    -- Closure is evidence, not a status: who verified it, how, and what proves it.
    verified_by           text,
    verification_method   text,
    verification_evidence text,
    verified_at           timestamptz,
    escalation_level      integer NOT NULL DEFAULT 0,
    escalated_at          timestamptz,
    escalation_reason     text,
    last_reviewed_at      timestamptz,
    notes                 text,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT corrective_actions_unique UNIQUE (tenant_id, source_type, source_ref)
);

CREATE INDEX IF NOT EXISTS ix_corrective_actions_status ON corrective_actions (status, due_at);
CREATE INDEX IF NOT EXISTS ix_corrective_actions_source ON corrective_actions (source_type, source_ref);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['corrective_actions'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS %I_tenant ON %I', t, t);
        EXECUTE format($f$CREATE POLICY %I_tenant ON %I USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)$f$, t, t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO gds', t);
    END LOOP;
END $$;

-- A closed action that nobody verified is not closed. The database refuses it, so no code path can create one.
DO $$
BEGIN
    ALTER TABLE corrective_actions DROP CONSTRAINT IF EXISTS corrective_actions_closure_needs_evidence;
    ALTER TABLE corrective_actions ADD CONSTRAINT corrective_actions_closure_needs_evidence CHECK (
        status <> 'verified_closed'
        OR (coalesce(verified_by, '') <> '' AND coalesce(verification_method, '') <> ''
            AND coalesce(verification_evidence, '') <> '' AND verified_at IS NOT NULL)
    );
END $$;
