"""Guards the paid-subscription activation path, which failed on a real GBP 1 payment.

Measured 29 Nov 2026: Stripe reported the session complete and paid, but nothing was recorded. Three
separate defects, each of which alone was enough to lose the payment:

1. _handle_checkout_completed built the Subscription row without tenant_id. billing_subscriptions carries
   FORCE row-level security, so a NULL tenant_id fails the policy and the whole activation is rejected -
   the same class of trap that broke the webhook recorder.
2. customer.subscription.created was "Unhandled event type", so a subscription born any other way than a
   checkout was never recorded, and its invoices resolved to no tenant and were dropped.
3. The webhook treated a stored event as a duplicate and answered 200 without reprocessing, so a delivery
   that FAILED could never be retried - Stripe's three days of retries were all swallowed.

These assertions are source-level on purpose: they fail the build if any of the three is quietly undone.
"""
import inspect
from pathlib import Path

from gds_api.billing import service

REPO = Path(__file__).resolve().parents[1]
ROUTER = REPO / "apps" / "api" / "gds_api" / "billing" / "router.py"
MIGRATION = REPO / "migrations" / "security_isolation" / "m095_billing_event_retry.sql"


def test_checkout_row_carries_a_tenant_because_rls_is_forced():
    src = inspect.getsource(service._handle_checkout_completed)
    assert "tenant_id=tenant_id" in src, (
        "billing_subscriptions has FORCE RLS; a NULL tenant_id makes the activation insert fail"
    )
    assert "sub.tenant_id = sub.tenant_id or tenant_id" in src, "an existing row must gain the tenant too"


def test_subscription_created_is_handled():
    dispatch = inspect.getsource(service.handle_webhook_event)
    assert "customer.subscription.created" in dispatch, (
        "a subscription created outside checkout must be recorded, or its invoices are unattributable"
    )


def test_subscription_update_self_heals_a_missing_row():
    src = inspect.getsource(service._handle_subscription_updated)
    assert "_handle_subscription_created" in src, (
        "Stripe does not guarantee ordering; an update arriving first must create the row"
    )
    assert 'reason": "Subscription not found"' not in src, "giving up loses the subscription"


def test_a_failed_delivery_can_be_retried():
    router = ROUTER.read_text()
    assert "billing_event_processed" in router, (
        "duplicate must mean already processed, or a failed event is never reprocessed"
    )
    sql = MIGRATION.read_text()
    assert "SECURITY DEFINER" in sql and "gds_billing_definer" in sql, (
        "billing_events is FORCE RLS; the flag must be read through the scoped definer role"
    )


def test_a_subscription_update_refreshes_plan_and_amount():
    src = inspect.getsource(service._handle_subscription_updated)
    assert "_stripe_monthly_gbp" in src, (
        "an upgrade or downgrade must update the recorded amount, or MRR reports the original price forever"
    )
    assert "monthly_amount_gbp" in src
    assert 'meta.get("plan_tier")' in src, "a plan change must move the recorded tier"
