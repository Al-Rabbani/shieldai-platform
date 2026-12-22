-- m155: the report a Co-Pilot answer is saved into.
--
-- WHY. components/shared/AIResponseModal.jsx offers "Save Report" on every AI answer. It called
-- CopilotReport.create(), an entity with no table, swallowed the rejection, and then set the button to
-- "Saved". So an operator could save an answer, see confirmation, and have nothing stored - the worst
-- version of this defect, because the confirmation is what stops them keeping a copy elsewhere.
--
-- WHAT THIS IS NOT. Not board_reports (an approved board pack) and not custom_reports (a saved query
-- definition). A saved answer is a document with an author, a type and the text that was produced.

CREATE TABLE IF NOT EXISTS copilot_reports (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    report_type       text NOT NULL DEFAULT 'soc_summary',
    title             text NOT NULL,
    audience          text NOT NULL DEFAULT 'security_team',
    executive_summary text NOT NULL,
    status            text NOT NULL DEFAULT 'ready',
    created_by        uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT chk_copilot_reports_title CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    CONSTRAINT chk_copilot_reports_body  CHECK (length(btrim(executive_summary)) > 0),
    CONSTRAINT chk_copilot_reports_status CHECK (status IN ('ready', 'archived'))
);

CREATE INDEX IF NOT EXISTS idx_copilot_reports_tenant ON copilot_reports (tenant_id, created_at DESC);

ALTER TABLE copilot_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE copilot_reports FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS copilot_reports_tenant ON copilot_reports;
CREATE POLICY copilot_reports_tenant ON copilot_reports
    USING (tenant_id = current_setting('gds.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('gds.tenant_id', true)::uuid);

COMMENT ON TABLE copilot_reports IS
    'An AI answer the operator chose to keep. Stored as produced; nothing regenerates it.';
