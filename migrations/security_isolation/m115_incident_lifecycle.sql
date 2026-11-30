-- m115: the incident lifecycle a responder can actually be held to.
--
-- WHY: the incidents table carried a title, a severity and a status. Nothing recorded what happened, why, how bad it
-- was, who was told, or whether it was eradicated - so the register could not evidence root-cause analysis, impact
-- estimation, escalation, eradication, or any post-incident learning. Six controls across NIST CSF and NIS2 sat
-- unevidenced because the columns they ask about did not exist.
--
-- The evidence columns make the timeline tamper-evident: each entry carries a sha256 of its own canonical content, so
-- an entry edited after the fact no longer verifies. A review is a separate row because a review is a document with an
-- author, not a text field someone can overwrite.

ALTER TABLE incidents
    ADD COLUMN IF NOT EXISTS root_cause             text,
    ADD COLUMN IF NOT EXISTS impact_summary         text,
    ADD COLUMN IF NOT EXISTS magnitude_score        integer,
    ADD COLUMN IF NOT EXISTS eradicated_at          timestamptz,
    ADD COLUMN IF NOT EXISTS eradication_notes      text,
    ADD COLUMN IF NOT EXISTS escalated_at           timestamptz,
    ADD COLUMN IF NOT EXISTS escalation_target      text,
    ADD COLUMN IF NOT EXISTS post_incident_baseline jsonb,
    ADD COLUMN IF NOT EXISTS analysis_source      text;   -- 'platform: incident_lifecycle' when derived

ALTER TABLE incident_timeline
    ADD COLUMN IF NOT EXISTS content_hash text,
    ADD COLUMN IF NOT EXISTS hashed_at    timestamptz;

ALTER TABLE incident_containment_actions
    ADD COLUMN IF NOT EXISTS content_hash text,
    ADD COLUMN IF NOT EXISTS hashed_at    timestamptz;

CREATE TABLE IF NOT EXISTS incident_reviews (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         uuid NOT NULL,
    incident_id       uuid NOT NULL REFERENCES incidents(id),
    review_type       text NOT NULL,              -- post_incident | exercise
    what_happened     text NOT NULL,
    root_cause        text NOT NULL,
    impact            text NOT NULL,
    magnitude_score   integer,
    lessons           jsonb NOT NULL DEFAULT '[]'::jsonb,
    actions           jsonb NOT NULL DEFAULT '[]'::jsonb,
    reviewed_by       text NOT NULL,              -- who wrote it, in words; the platform names itself when it derives
    reviewed_at       timestamptz NOT NULL DEFAULT now(),
    countersigned_by  text,                       -- the management body; NULL means the review is not yet adopted
    countersigned_at  timestamptz,
    content_hash      text NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, incident_id, review_type)
);

ALTER TABLE incident_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE incident_reviews FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS incident_reviews_tenant_isolation ON incident_reviews;
CREATE POLICY incident_reviews_tenant_isolation ON incident_reviews
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON incident_reviews TO gds;

CREATE INDEX IF NOT EXISTS idx_incident_reviews_incident ON incident_reviews (tenant_id, incident_id);
CREATE INDEX IF NOT EXISTS idx_incidents_open_severity ON incidents (tenant_id, severity) WHERE resolved_at IS NULL;
