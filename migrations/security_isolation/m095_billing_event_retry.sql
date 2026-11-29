-- m095: let a failed Stripe delivery be retried.
--
-- The webhook treats a stored event as a duplicate and answers 200 without reprocessing. Combined with
-- at-least-once delivery that turns a TRANSIENT failure into permanent loss: a delivery that threw was
-- stored with processed=false, and every subsequent retry of that same event id was answered
-- "duplicate" and skipped. Stripe retries for three days and none of it could ever succeed.
--
-- Measured 29 Nov 2026 on a real GBP 1 payment: checkout.session.completed failed with
-- "new row violates row-level security policy for table billing_subscriptions" because the handler never
-- set tenant_id, and no later retry could recover the event.
--
-- "Duplicate" must mean already PROCESSED, not merely already seen. This reads the flag through the same
-- scoped bypassing definer role as the two recording helpers, because billing_events carries FORCE RLS
-- and an unbound read would return nothing - which would look like "not processed" and re-run everything.

CREATE OR REPLACE FUNCTION billing_event_processed(p_record uuid) RETURNS boolean
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT COALESCE((SELECT processed FROM billing_events WHERE id = p_record), false);
$$;

ALTER FUNCTION billing_event_processed(uuid) OWNER TO gds_billing_definer;
GRANT EXECUTE ON FUNCTION billing_event_processed(uuid) TO gds;

INSERT INTO schema_migrations (version, name, applied_at, applied_by)
VALUES ('m095.sql', 'm095', now(), current_user) ON CONFLICT DO NOTHING;
