-- m149: evidence_activity, the chain-of-custody trail the forensic pages write and nothing stored.
--
-- WHY. lib/evidenceActivity.js calls EvidenceActivity.create for every evidence action (upload, view,
-- export, share, delete) from five call sites, and the entity had no table, so every entry was discarded
-- and the timeline rendered "no activity". The write is wrapped in .catch(() => null) - deliberately,
-- because logging must not break the action it records - which is exactly why the loss was invisible: the
-- forensic trail said nothing and nobody saw an error.
--
-- APPEND-ONLY, ENFORCED BY POLICY. There is a SELECT policy and an INSERT policy and no UPDATE or DELETE
-- policy. Under FORCE ROW LEVEL SECURITY an UPDATE or DELETE therefore matches no row for anyone,
-- including the table owner. A custody trail that a caller can rewrite is not a custody trail, so the
-- property is in the schema rather than in a code review.
--
-- content_hash makes each entry tamper-evident: the API computes sha256 over the canonical fields at
-- insert time, so an entry edited by any route that ever gains write access no longer matches its own
-- hash. It is not a hash CHAIN - a chain needs a single writer and a gap-free sequence, and claiming one
-- here would be a stronger statement than the code makes.
CREATE TABLE IF NOT EXISTS evidence_activity (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL,
    evidence_id     uuid,
    evidence_title  text,
    action          text NOT NULL,
    actor           text,
    actor_type      text,
    agent_id        text,
    agent_type      text,
    incident_type   text,
    detail          text,
    occurred_at     timestamptz NOT NULL DEFAULT now(),
    recorded_at     timestamptz NOT NULL DEFAULT now(),
    content_hash    text NOT NULL,
    CONSTRAINT evidence_activity_action_check
        CHECK (action IN ('upload', 'view', 'download', 'export', 'share', 'verify', 'delete',
                          'collect', 'seal', 'transfer', 'access_denied', 'other'))
);

CREATE INDEX IF NOT EXISTS idx_evidence_activity_time
    ON evidence_activity (tenant_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_evidence_activity_evidence
    ON evidence_activity (tenant_id, evidence_id);

ALTER TABLE evidence_activity ENABLE ROW LEVEL SECURITY;
ALTER TABLE evidence_activity FORCE ROW LEVEL SECURITY;

-- NULLIF, not a bare cast: after a session reset current_setting yields an empty string and the cast
-- raises where every other tenant table returns no rows (m108).
DROP POLICY IF EXISTS evidence_activity_select ON evidence_activity;
CREATE POLICY evidence_activity_select ON evidence_activity FOR SELECT
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS evidence_activity_insert ON evidence_activity;
CREATE POLICY evidence_activity_insert ON evidence_activity FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

COMMENT ON TABLE evidence_activity IS
    'Append-only chain-of-custody trail. No UPDATE or DELETE policy exists, so under FORCE RLS neither '
    'can match a row. content_hash is per-row tamper evidence, not a hash chain.';
