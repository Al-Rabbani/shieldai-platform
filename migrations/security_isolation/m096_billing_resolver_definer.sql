-- m096: the customer/user -> tenant resolvers could never resolve anything.
--
-- billing_tenant_for_customer and billing_tenant_for_user are SECURITY DEFINER owned by gds, but tenants
-- and users both carry FORCE row-level security, which binds even the owner. Measured 29 Nov 2026 as
-- postgres on a customer that demonstrably exists: both returned NULL. A webhook carries no session, so
-- every invoice event fell through to "unattributed: no tenant or user matches this Stripe customer" and
-- no payment row was written - money taken, revenue never recorded.
--
-- Reassign them to the same scoped NOLOGIN BYPASSRLS role that already owns the event recorder. gds is
-- not altered and no table policy changes; the bypass is limited to functions that answer exactly one
-- question.

-- The bypassing role answers from these tables, so it needs to read the one column it looks at.
GRANT SELECT ON tenants, users, billing_subscriptions TO gds_billing_definer;

DO $$
DECLARE r record;
BEGIN
    FOR r IN
        SELECT p.oid::regprocedure AS sig
        FROM pg_proc p
        WHERE p.proname IN ('billing_tenant_for_customer','billing_tenant_for_user','billing_tenant_for_subscription')
    LOOP
        EXECUTE format('ALTER FUNCTION %s OWNER TO gds_billing_definer', r.sig);
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO gds', r.sig);
    END LOOP;
END
$$;

INSERT INTO schema_migrations (version, name, applied_at, applied_by)
VALUES ('m096.sql', 'm096', now(), current_user) ON CONFLICT DO NOTHING;
