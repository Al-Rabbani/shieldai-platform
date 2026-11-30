-- m118_retention: a declared retention rule per data class, and a record of every enforcement run.
--
-- ISO 27001 8.10 asks for information deletion. The platform held no retention rule anywhere and nothing measured
-- deletion, so "we delete expired data" was unevidenced. A rule is now a ROW with a window, a data class, a rationale
-- and an approver, and every enforcement run is recorded, so the register can measure deletion instead of trusting it.
--
-- Deliberately conservative: only a table named by an approved, active rule can ever be touched, the enforcing job
-- validates every table and column against information_schema before building a statement, and evidence tables carry
-- a window measured in years rather than being exempt (an exemption is an unmeasured promise).

CREATE TABLE IF NOT EXISTS retention_rules (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL,
    table_name      text NOT NULL,
    time_column     text NOT NULL,
    retention_days  integer NOT NULL CHECK (retention_days > 0),
    data_class      text NOT NULL CHECK (data_class IN ('personal', 'operational', 'evidence', 'intel')),
    rationale       text NOT NULL,
    legal_basis     text,
    is_active       boolean NOT NULL DEFAULT true,
    -- Who authorised this window, and whether that authorisation is the platform's own default schedule or a
    -- management decision. The distinction exists because the platform must not record its own choice as if the
    -- management body had made it: a platform default is enforced and measured, and says so.
    authorised_by   text,
    approval_status text NOT NULL DEFAULT 'platform_default'
                    CHECK (approval_status IN ('platform_default', 'management_approved')),
    approved_at     timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT retention_rules_unique UNIQUE (tenant_id, table_name, time_column)
);

CREATE TABLE IF NOT EXISTS retention_runs (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL,
    ran_at           timestamptz NOT NULL DEFAULT now(),
    rules_evaluated  integer NOT NULL,
    rules_skipped    integer NOT NULL DEFAULT 0,
    rows_deleted     integer NOT NULL DEFAULT 0,
    overdue_before   integer NOT NULL DEFAULT 0,
    per_rule         jsonb NOT NULL DEFAULT '[]'::jsonb,
    errors           jsonb NOT NULL DEFAULT '[]'::jsonb,
    dry_run          boolean NOT NULL DEFAULT false,
    status           text NOT NULL CHECK (status IN ('ok', 'partial', 'error'))
);

CREATE INDEX IF NOT EXISTS ix_retention_runs_ran_at ON retention_runs (ran_at DESC);

-- The platform standard for every forced table: ENABLE + FORCE + a NULLIF predicate, or an unbound session raises
-- "invalid input syntax for type uuid" instead of seeing nothing.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['retention_rules', 'retention_runs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS %I_tenant ON %I', t, t);
        EXECUTE format($f$CREATE POLICY %I_tenant ON %I USING (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(current_setting('gds.tenant_id', true), '')::uuid)$f$, t, t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO gds', t);
    END LOOP;
END $$;
