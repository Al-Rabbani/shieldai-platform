-- m129: lifecycle records for every component the platform runs (CSF ID.AM-08).
--
-- The control asks for lifecycle records including end-of-life tracking. Nothing recorded any: no component had a
-- version, a support end or an end-of-life date, so a platform running past-EOL software looked identical to one
-- running supported software.
--
-- The dates are not typed in by hand. scripts/ops/lifecycle_register.py reads each component's detected version from
-- the host, asks endoflife.date for that release cycle, and stores the answer with the URL it came from and the time
-- it was fetched, so every date in this table can be re-derived and checked. A hand-entered EOL date is a memory; a
-- sourced one is evidence.
--
-- Components whose lifecycle CANNOT be sourced are recorded honestly rather than omitted: a floating `latest` tag is
-- not a version and has no end-of-life date, so those rows carry status='unknown' and a note saying why. Omitting them
-- would make the inventory look complete while hiding the five components whose lifecycle nobody can state.

CREATE TABLE IF NOT EXISTS component_lifecycle (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             uuid NOT NULL,
    component             text NOT NULL,
    component_kind        text NOT NULL,
    detected_version      text NOT NULL,
    release_cycle         text,
    support_end           date,
    eol_date              date,
    days_to_eol           integer,
    lifecycle_status      text NOT NULL DEFAULT 'unknown',
    source_url            text,
    fetched_at            timestamptz,
    migration_plan        text,
    migration_target_date date,
    owner                 text,
    notes                 text,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT component_lifecycle_unique UNIQUE (tenant_id, component),
    CONSTRAINT component_lifecycle_status_check
        CHECK (lifecycle_status IN ('in_support', 'approaching_eol', 'past_eol', 'unknown'))
);

COMMENT ON COLUMN component_lifecycle.lifecycle_status IS
    'in_support: past support_end. approaching_eol: inside 180 days of eol_date. past_eol: eol_date has passed. '
    'unknown: no lifecycle could be sourced for this version, and notes says why.';

CREATE INDEX IF NOT EXISTS idx_component_lifecycle_status ON component_lifecycle (tenant_id, lifecycle_status);

ALTER TABLE component_lifecycle ENABLE ROW LEVEL SECURITY;
ALTER TABLE component_lifecycle FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS component_lifecycle_tenant ON component_lifecycle;
CREATE POLICY component_lifecycle_tenant ON component_lifecycle
    USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON component_lifecycle TO gds;
