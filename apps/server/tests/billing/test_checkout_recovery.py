"""Checkout ownership, idempotency and webhook recovery without network access."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from streamarr.modules.billing.models.subscription import (
    BillingCustomer,
    BillingReceipt,
    PaymentHistory,
    SubscriptionStatus,
    UserSubscription,
)
from streamarr.modules.billing.services.payment import (
    PaymentService,
    SubscriptionNotReady,
)
from streamarr.modules.billing.services.subscription import (
    CheckoutConflict,
    SubscriptionService,
)
from tests.api.test_subscriptions_api import _create_package


@pytest.fixture
def payments(db_session):
    provider = SimpleNamespace(
        get_name=lambda: "Stripe",
        live_mode=False,
        create_customer=AsyncMock(return_value="cus_own"),
        create_subscription=AsyncMock(
            return_value=SimpleNamespace(customer="cus_own", id="sub_test")
        ),
        get_payment_methods=AsyncMock(return_value=[{"id": "pm_own"}]),
    )
    return PaymentService(db_session, provider)


async def test_contact_address_never_selects_a_customer(
    db_session, test_user, payments
):
    test_user.email_verified = False
    await db_session.commit()
    assert await payments.customer_for_user(test_user) is None
    payments.provider.create_customer.assert_not_awaited()
    assert await payments.customer_for_user(test_user, create=True) == "cus_own"
    call = payments.provider.create_customer.await_args.kwargs
    assert call["metadata"] == {"user_id": str(test_user.guid)}
    assert call["email"] is None
    test_user.email = "changed@example.invalid"
    await db_session.commit()
    assert await payments.customer_for_user(test_user) == "cus_own"
    payments.provider.create_customer.assert_awaited_once()
    payments.provider.live_mode = True
    assert await payments.customer_for_user(test_user) is None


async def test_legacy_or_foreign_customer_does_not_authorize_methods(
    db_session, test_user, payments
):
    package = await _create_package(db_session, stripe_price_id="price_a")
    service = SubscriptionService(db_session)
    legacy = await service.create_subscription(
        test_user.guid, package.guid, "sub_old", "cus_old"
    )
    legacy.status = SubscriptionStatus.CANCELLED
    await db_session.commit()
    assert await payments.customer_for_user(test_user) is None
    await payments.customer_for_user(test_user, create=True)
    with pytest.raises(CheckoutConflict):
        await service.checkout(payments, test_user, package, "pm_foreign")
    payments.provider.create_subscription.assert_not_awaited()
    assert (
        await db_session.scalars(select(BillingCustomer))
    ).one().customer_id == "cus_own"


async def test_double_click_or_lost_reply_uses_the_same_checkout(
    db_session, test_user, payments
):
    package = await _create_package(db_session, stripe_price_id="price_a")
    service = SubscriptionService(db_session)
    await payments.customer_for_user(test_user, create=True)
    create = payments.provider.create_subscription
    create.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await service.checkout(payments, test_user, package, "pm_own")
    pending = (await db_session.scalars(select(UserSubscription))).one()
    expected = create.await_args
    assert expected.kwargs["reference"] == str(pending.guid)
    with pytest.raises(CheckoutConflict):
        await service.checkout(payments, test_user, package, None)
    create.side_effect = None
    assert await service.checkout(payments, test_user, package, "pm_own") is pending
    assert await service.checkout(payments, test_user, package, "pm_own") is pending
    assert create.await_args_list == [expected, expected]
    assert pending.stripe_subscription_id == "sub_test"


async def test_unknown_checkout_older_than_retry_window_requires_review(
    db_session, test_user, payments
):
    package = await _create_package(db_session, stripe_price_id="price_a")
    service = SubscriptionService(db_session)
    create = payments.provider.create_subscription
    create.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await service.checkout(payments, test_user, package, None)
    pending = (await db_session.scalars(select(UserSubscription))).one()
    pending.created_at = datetime.now(UTC) - timedelta(days=2)
    await db_session.commit()
    with pytest.raises(CheckoutConflict):
        await service.checkout(payments, test_user, package, None)
    create.assert_awaited_once()


async def test_early_payment_remains_retryable_and_late_failure_cannot_undo_it(
    db_session, test_user, payments
):
    package = await _create_package(db_session, stripe_price_id="price_a")
    service = SubscriptionService(db_session)
    invoice = {
        "id": "in_one",
        "customer": "cus_own",
        "amount_paid": 100,
        "parent": {"subscription_details": {"subscription": "sub_test"}},
        "payment_intent": "pi_one",
        "period_end": int((datetime.now(UTC) + timedelta(days=30)).timestamp()),
    }
    with pytest.raises(SubscriptionNotReady):
        await payments.handle_payment_succeeded(invoice, event_id="evt_paid")
    assert await db_session.get(BillingReceipt, "evt_paid") is None
    sub = await service.checkout(payments, test_user, package, None)
    await payments.handle_payment_failed(invoice, event_id="evt_failed")
    assert sub.status == SubscriptionStatus.FAILED
    await payments.handle_payment_succeeded(invoice, event_id="evt_paid")
    await payments.handle_payment_succeeded(invoice, event_id="evt_paid")
    await payments.handle_payment_failed(invoice, event_id="evt_late")
    assert sub.status == SubscriptionStatus.ACTIVE
    history = (await db_session.scalars(select(PaymentHistory))).one()
    assert history.amount_cents == 100
    assert history.status == "succeeded"
    assert await db_session.get(BillingReceipt, "evt_paid") is not None
    await payments.handle_subscription_deleted(
        {"id": "sub_test"}, changed_at=40, event_id="evt_40"
    )
    await payments.handle_subscription_updated(
        {"id": "sub_test", "status": "active"}, changed_at=30, event_id="evt_30"
    )
    assert sub.status == SubscriptionStatus.CANCELLED


async def test_stripe_uses_explicit_customer_and_idempotency_key(monkeypatch):
    from streamarr.modules.billing.providers import stripe as provider

    fake = AsyncMock(return_value=SimpleNamespace(id="cus_own"))
    monkeypatch.setattr(provider, "_stripe_call", fake)
    monkeypatch.setattr(provider.stripe, "api_key", None)
    stripe = provider.Stripe(
        secret_key="sk_test_example", publishable_key="test", webhook_secret="test"
    )
    await stripe.create_customer(email=None, metadata={}, idempotency_key="stable")
    assert fake.await_args.args[0] == provider.stripe.Customer.create
    assert fake.await_args.kwargs["idempotency_key"] == "stable"
    await stripe.create_subscription(
        customer_id="cus_own",
        price_id="price_fixed",
        reference="op",
        payment_method_id="pm_own",
    )
    assert fake.await_count == 2
    assert fake.await_args.args[0] == provider.stripe.Subscription.create
    assert fake.await_args.kwargs["idempotency_key"] == "streamarr-subscription-op"
    assert fake.await_args.kwargs["default_payment_method"] == "pm_own"
