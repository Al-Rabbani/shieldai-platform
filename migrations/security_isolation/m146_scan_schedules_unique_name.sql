-- One row per scanner, enforced where it can actually be enforced.
--
-- scan_schedules has had no unique constraint on (tenant_id, name), so a writer doing INSERT ... ON CONFLICT DO
-- NOTHING with no conflict target could never fire and every run inserted another row. The branch that carried
-- stamp_schedule() recorded 46 rows for 17 scanners, with "Estate sweep: nikto" alone holding eight, and because the
-- "scanner silent" alert reads this table a stale duplicate could make a live scanner look dead.
--
-- Measured on this host before writing this: 25 rows, 25 distinct (tenant_id, name) pairs, so the constraint cannot
-- fail on existing data and no deduplication is needed. The DO block keeps the migration re-runnable.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_scan_schedules_tenant_name'
          AND conrelid = 'scan_schedules'::regclass
    ) THEN
        ALTER TABLE scan_schedules
            ADD CONSTRAINT uq_scan_schedules_tenant_name UNIQUE (tenant_id, name);
    END IF;
END $$;
