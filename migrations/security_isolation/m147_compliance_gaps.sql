-- m147: compliance_gaps, derived from the automated verdicts that are failing right now.
--
-- WHY. The Audit & Compliance page lists gaps from an entity named ComplianceGap that no table carried,
-- so the panel rendered "No compliance gaps found" while compliance_assessments held failing automated
-- verdicts. An empty list and a clean estate are the same picture on that page, which is the one thing a
-- compliance surface must never do.
--
-- A GAP IS NOT TYPED, IT IS DERIVED. scripts/ops/derive_compliance_gaps.py writes one row per
-- (framework, control) whose LATEST automated verdict is 'fail', carrying the check that decided it and
-- the observed facts behind it. When the check starts passing the row closes itself; when the evidence
-- disappears (the control becomes not_tested) it closes as 'stale' rather than 'resolved', because a
-- verdict that stopped being taken is not a fix.
--
-- COLUMN NAMES FOLLOW THE PAGE, NOT THE CATALOGUE. The panel reads gap.control_id, so the column is
-- control_id even though compliance_controls calls the same thing control_ref. A table whose columns the
-- reader does not name renders nothing.
CREATE TABLE IF NOT EXISTS compliance_gaps (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL,
    framework        text NOT NULL,
    control_id       text NOT NULL,
    title            text NOT NULL,
    description      text,
    severity         text NOT NULL DEFAULT 'medium',
    status           text NOT NULL DEFAULT 'open',
    remediation      text,                  -- NULL when the catalogue records no guidance; see the comment below
    check_key        text,                  -- the automated check whose verdict opened this gap
    observed         jsonb,                 -- the facts the verdict was derived from
    evidence_sha     text,                  -- sha256 of observed, so the gap is reproducible
    assessed_at      timestamptz,           -- when that verdict was taken
    detected_at      timestamptz NOT NULL DEFAULT now(),
    last_seen_at     timestamptz,           -- last run that still found the control failing
    resolved_at      timestamptz,
    resolved_reason  text,
    CONSTRAINT compliance_gaps_status_check
        CHECK (status IN ('open', 'resolved', 'stale')),
    CONSTRAINT compliance_gaps_severity_check
        CHECK (severity IN ('critical', 'high', 'medium', 'low', 'info')),
    -- One row per control, ever. A re-detection updates the open row instead of stacking duplicates, and
    -- a closed row reopens in place so the gap keeps its history rather than pretending to be new.
    CONSTRAINT compliance_gaps_tenant_control_key UNIQUE (tenant_id, framework, control_id)
);

CREATE INDEX IF NOT EXISTS idx_compliance_gaps_open
    ON compliance_gaps (tenant_id, severity, detected_at DESC) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS idx_compliance_gaps_framework
    ON compliance_gaps (tenant_id, framework, status);

ALTER TABLE compliance_gaps ENABLE ROW LEVEL SECURITY;
ALTER TABLE compliance_gaps FORCE ROW LEVEL SECURITY;

-- NULLIF, not a bare cast: after a session reset current_setting yields an empty string and the cast
-- raises where every other tenant table returns no rows (m108).
DROP POLICY IF EXISTS compliance_gaps_tenant ON compliance_gaps;
CREATE POLICY compliance_gaps_tenant ON compliance_gaps
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

COMMENT ON TABLE compliance_gaps IS
    'Derived from failing automated control verdicts by scripts/ops/derive_compliance_gaps.py. '
    'remediation stays NULL when compliance_controls records no guidance for the control: an invented '
    'remediation step is worse than an absent one.';
