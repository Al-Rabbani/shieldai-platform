-- m094: record Stripe events whose tenant cannot be resolved.
--
-- billing_events carries FORCE row-level security, which binds even the table OWNER. Both helper
-- functions are SECURITY DEFINER owned by gds, so they run with gds's RLS still applied - and
-- billing_event_record itself uses INSERT ... RETURNING, which applies the SELECT policy to the
-- returned row. An event with no resolvable tenant (a deleted customer, an unknown buyer) is
-- deliberately invisible under that SELECT policy, so the insert was rejected with "new row violates
-- row-level security policy"; Stripe saw 500 and retried, and the event was never stored - precisely
-- the case the function was written to handle. Measured 29 Nov 2026 with a correctly signed event:
-- HTTP 500, no row. A bad signature was still correctly rejected with 400, so only the recording
-- path was broken.
--
-- The fix is a dedicated NOLOGIN role with BYPASSRLS that owns ONLY these two functions. Nothing else
-- changes role: gds stays NOSUPERUSER and every tenant table keeps its policy, so isolation is
-- unchanged for all normal reads and writes. The bypass is scoped to two functions whose entire job
-- is to record an event and mark it processed.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gds_billing_definer') THEN
        CREATE ROLE gds_billing_definer NOLOGIN BYPASSRLS;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO gds_billing_definer;
GRANT SELECT, INSERT, UPDATE ON billing_events TO gds_billing_definer;

ALTER FUNCTION billing_event_record(text, text, boolean, uuid, uuid, boolean, jsonb) OWNER TO gds_billing_definer;
ALTER FUNCTION billing_event_mark(uuid, boolean, jsonb, text) OWNER TO gds_billing_definer;

GRANT EXECUTE ON FUNCTION billing_event_record(text, text, boolean, uuid, uuid, boolean, jsonb) TO gds;
GRANT EXECUTE ON FUNCTION billing_event_mark(uuid, boolean, jsonb, text) TO gds;

INSERT INTO schema_migrations (version, name, applied_at, applied_by)
VALUES ('m094.sql', 'm094', now(), current_user) ON CONFLICT DO NOTHING;
