"""The recorded subscription amount must be what Stripe is charging, not the catalog constant.

mssp_api.py computes MRR as SUM(monthly_amount_gbp) WHERE status='active'. Before this, that column was
written from a hardcoded per-tier constant, so any price differing from the catalog recorded the wrong
money - a GBP 1 verification subscription would have been written as GBP 399 and overstated recurring
revenue by GBP 398 on the dashboard. These tests pin the conversion and the fallback.
"""
from gds_api.billing import service


def _fake_sub(unit_amount, interval="month", interval_count=1):
    return {"items": {"data": [{"price": {"unit_amount": unit_amount,
                                          "recurring": {"interval": interval,
                                                        "interval_count": interval_count}}}]}}


def test_a_one_pound_monthly_price_records_one_pound(monkeypatch):
    monkeypatch.setattr(service.stripe.Subscription, "retrieve", lambda _id: _fake_sub(100))
    assert service._stripe_monthly_gbp("sub_test") == 1.0


def test_an_annual_price_is_normalised_to_monthly(monkeypatch):
    monkeypatch.setattr(service.stripe.Subscription, "retrieve",
                        lambda _id: _fake_sub(12000, interval="year"))
    assert service._stripe_monthly_gbp("sub_test") == 10.0


def test_a_quarterly_price_is_normalised_to_monthly(monkeypatch):
    monkeypatch.setattr(service.stripe.Subscription, "retrieve",
                        lambda _id: _fake_sub(3000, interval="month", interval_count=3))
    assert service._stripe_monthly_gbp("sub_test") == 10.0


def test_stripe_failure_returns_none_so_the_caller_falls_back(monkeypatch):
    def boom(_id):
        raise RuntimeError("stripe down")
    monkeypatch.setattr(service.stripe.Subscription, "retrieve", boom)
    assert service._stripe_monthly_gbp("sub_test") is None


def test_missing_subscription_id_is_not_an_error():
    assert service._stripe_monthly_gbp(None) is None


def test_activation_no_longer_writes_the_catalog_constant_directly():
    import inspect
    src = inspect.getsource(service._handle_checkout_completed)
    assert "_stripe_monthly_gbp" in src, "activation must ask Stripe what is charged"
    assert "monthly_amount_gbp=PLAN_PRICES.get(plan_tier" not in src, (
        "the catalog constant must not be the primary source for a recorded amount"
    )


class _StripeObjectLike:
    """Mimics stripe.StripeObject: supports [] but RAISES AttributeError on .get().

    The first version of _stripe_monthly_gbp used a .get() chain and these tests passed because they fed
    plain dicts. In production every call raised AttributeError, was swallowed by the except, and fell back
    to the catalog constant - writing GBP 399 for a GBP 1 subscription. This fake is the shape the code
    actually meets.
    """

    def __init__(self, data):
        self._data = data

    def __getitem__(self, key):
        return self._data[key]

    def __getattr__(self, name):
        raise AttributeError(name)


def test_it_works_on_stripe_objects_that_have_no_get(monkeypatch):
    real_shape = _StripeObjectLike({
        "items": _StripeObjectLike({"data": [_StripeObjectLike({
            "price": _StripeObjectLike({
                "unit_amount": 100,
                "recurring": _StripeObjectLike({"interval": "month", "interval_count": 1}),
            })
        })]})
    })
    monkeypatch.setattr(service.stripe.Subscription, "retrieve", lambda _id: real_shape)
    assert service._stripe_monthly_gbp("sub_test") == 1.0, (
        "a real StripeObject must not fall back to the catalog constant"
    )
