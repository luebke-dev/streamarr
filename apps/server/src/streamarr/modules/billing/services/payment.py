"""
Payment service for handling subscription payments and billing.

This service provides a unified interface for payment operations,
delegating to payment provider plugins (Stripe, PayPal, etc.).
"""

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.modules.billing.models.subscription import (
    BillingCustomer,
    BillingReceipt,
    PaymentHistory,
    SubscriptionStatus,
    UserSubscription,
)
from streamarr.modules.billing.providers.base import PaymentProviderPlugin
from streamarr.modules.users.models.group import UserGroupLink
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


class SubscriptionNotReady(Exception):
    """The provider webhook preceded the local subscription binding."""


class PaymentService:
    """
    Service for handling payment operations.

    This service provides a unified interface for payment operations,
    abstracting away the specific payment provider implementation.
    """

    def __init__(
        self,
        db: AsyncSession,
        payment_provider: PaymentProviderPlugin,
    ):
        """
        Initialize the payment service.

        Args:
            db: Database session
            payment_provider: Payment provider plugin instance
        """
        self.db = db
        self.provider = payment_provider

    async def create_product_and_price(
        self,
        name: str,
        description: str | None,
        price: Decimal,
        currency: str = "usd",
        interval: str = "month",
        metadata: dict[str, str] | None = None,
    ) -> tuple[Any, Any]:
        """
        Create a product and price for a subscription.

        Args:
            name: Product name
            description: Product description
            price: Price in currency units
            currency: Currency code
            interval: Billing interval
            metadata: Additional metadata

        Returns:
            Tuple of (product, price) objects
        """
        return await self.provider.create_product_and_price(
            name=name,
            description=description,
            price=price,
            currency=currency,
            interval=interval,
            metadata=metadata,
        )

    async def create_subscription(
        self, *, customer_id: str, price_id: str, reference: str,
        payment_method_id: str | None = None,
    ) -> Any:
        return await self.provider.create_subscription(
            customer_id=customer_id, price_id=price_id,
            reference=reference, payment_method_id=payment_method_id,
        )

    async def cancel_subscription(
        self,
        subscription_id: str,
        cancel_at_period_end: bool = True,
    ) -> bool:
        """
        Cancel a subscription.

        Args:
            subscription_id: Subscription ID from payment provider
            cancel_at_period_end: Whether to cancel at period end

        Returns:
            bool: True if cancellation was successful
        """
        return await self.provider.cancel_subscription(
            subscription_id=subscription_id,
            cancel_at_period_end=cancel_at_period_end,
        )

    async def get_subscription_status(
        self,
        subscription_id: str,
    ) -> dict[str, Any]:
        """
        Get subscription status from payment provider.

        Args:
            subscription_id: Subscription ID

        Returns:
            dict: Subscription status information
        """
        return await self.provider.get_subscription_status(subscription_id)

    # ------------------------------------------------------------------
    # Stripe.js / Elements support
    # ------------------------------------------------------------------

    async def customer_for_user(self, user: User, *, create: bool = False) -> str | None:
        """A contact address and a legacy subscription are not proof of ownership."""
        provider = self.provider.get_name().casefold()
        live = self.provider.live_mode
        if create:
            await self.db.execute(select(User.guid).where(User.guid == user.guid).with_for_update())
        binding = await self.db.get(BillingCustomer, (user.guid, provider, live))
        if binding:
            return binding.customer_id
        if not create:
            return None
        identifier = await self.provider.create_customer(
            email=user.email if user.email_verified else None,
            metadata={"user_id": str(user.guid)},
            idempotency_key=f"streamarr-customer-{provider}-{int(live)}-{user.guid}",
        )
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("Invalid customer response")
        self.db.add(BillingCustomer(
            user_id=user.guid, provider=provider, live=live, customer_id=identifier
        ))
        await self.db.commit()
        return identifier

    async def owns_method(self, customer_id: str | None, method_id: str) -> bool:
        if not customer_id:
            return False
        methods = await self.list_payment_methods(customer_id)
        return any(method["id"] == method_id for method in methods)

    async def create_setup_intent(
        self,
        customer_id: str,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """
        Create a SetupIntent so the frontend can collect a payment method
        via Stripe Elements without an immediate charge.
        """
        return await self.provider.create_setup_intent(
            customer_id=customer_id, metadata=metadata,
        )

    async def list_payment_methods(
        self, customer_id: str
    ) -> list[dict[str, Any]]:
        """Return saved card payment methods for a customer."""
        return await self.provider.get_payment_methods(customer_id, type="card")

    async def detach_payment_method(self, payment_method_id: str) -> bool:
        """Detach a payment method from its customer."""
        return await self.provider.detach_payment_method(payment_method_id)

    async def set_default_payment_method(
        self,
        customer_id: str,
        payment_method_id: str,
    ) -> bool:
        """Mark ``payment_method_id`` as the default for invoices."""
        return await self.provider.set_default_payment_method(
            customer_id=customer_id, payment_method_id=payment_method_id,
        )

    async def list_invoices(
        self, customer_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Return Stripe invoices for the customer (billing history)."""
        return await self.provider.get_invoices(customer_id, limit=limit)

    @staticmethod
    def _invoice_period_end(event_data: dict[str, Any]) -> int | None:
        """Extract the paid period end (unix ts) from a Stripe invoice payload."""
        lines = event_data.get("lines", {}).get("data", [])
        if lines:
            end = lines[0].get("period", {}).get("end")
            if end is not None:
                return end
        return event_data.get("period_end")

    async def _grant_group_link(
        self,
        user_subscription: UserSubscription,
    ) -> None:
        """Grant the package's linked group to the subscriber (idempotent)."""
        if user_subscription.package is None:
            return
        existing = await self.db.execute(
            select(UserGroupLink).where(
                UserGroupLink.user_id == user_subscription.user_id,
                UserGroupLink.group_id == user_subscription.package.group_id,
            )
        )
        if existing.scalar_one_or_none() is None:
            self.db.add(
                UserGroupLink(
                    user_id=user_subscription.user_id,
                    group_id=user_subscription.package.group_id,
                )
            )

    async def _lock_event(
        self, subscription_id: str | None, data: dict, event_id: str | None,
        changed_at: int | None = None,
    ) -> UserSubscription | None:
        if not subscription_id:
            return None  # An invoice unrelated to a subscription.
        subscription = await self.db.scalar(
            select(UserSubscription)
            .where(UserSubscription.stripe_subscription_id == subscription_id)
            .options(selectinload(UserSubscription.package))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if not subscription:
            raise SubscriptionNotReady
        if data.get("customer") and data["customer"] != subscription.stripe_customer_id:
            raise ValueError("Wrong customer for subscription")
        if event_id:
            if await self.db.get(BillingReceipt, event_id):
                return None
            self.db.add(BillingReceipt(event_id=event_id))
        if changed_at:
            if (subscription.last_provider_change or 0) > changed_at:
                await self.db.commit()
                return None
            subscription.last_provider_change = changed_at
        return subscription

    async def handle_payment_succeeded(
        self, event_data: dict[str, Any], *, event_id: str | None = None
    ) -> None:
        await self._record_invoice(event_data, event_id, succeeded=True)

    async def handle_payment_failed(
        self, event_data: dict[str, Any], *, event_id: str | None = None
    ) -> None:
        await self._record_invoice(event_data, event_id, succeeded=False)

    async def _record_invoice(
        self, data: dict[str, Any], event_id: str | None, *, succeeded: bool
    ) -> None:
        details = (data.get("parent") or {}).get("subscription_details") or {}
        ref = data.get("subscription") or details.get("subscription")
        sub = await self._lock_event(ref, data, event_id)
        if sub is None:
            return
        invoice = data.get("id")
        intent = data.get("payment_intent")
        existing = await self._payment_record(sub, invoice, intent)
        if existing and existing.status == "succeeded":
            await self.db.commit()
            return
        if sub.status not in (SubscriptionStatus.CANCELLED, SubscriptionStatus.EXPIRED):
            await self._apply_invoice_status(sub, data, succeeded)
        if existing is None:
            existing = PaymentHistory(
                user_id=sub.user_id, subscription_id=sub.guid,
                stripe_payment_intent_id=intent, stripe_invoice_id=invoice,
            )
            self.db.add(existing)
        existing.status = "succeeded" if succeeded else "failed"
        existing.amount_cents = data.get("amount_paid" if succeeded else "amount_due", 0)
        existing.currency = data.get("currency", "usd")
        await self.db.commit()

    async def _payment_record(self, sub, invoice, intent):
        if not invoice and not intent:
            return None
        match = (PaymentHistory.stripe_invoice_id == invoice if invoice
                 else PaymentHistory.stripe_payment_intent_id == intent)
        return await self.db.scalar(select(PaymentHistory).where(
            PaymentHistory.subscription_id == sub.guid, match
        ).order_by((PaymentHistory.status == "succeeded").desc()).limit(1))

    async def _apply_invoice_status(self, sub, data, succeeded):
        period = self._invoice_period_end(data)
        if period and sub.expires_at:
            end = sub.expires_at
            if (end if end.tzinfo else end.replace(tzinfo=UTC)).timestamp() > period:
                return
        if not succeeded:
            sub.status = SubscriptionStatus.FAILED
            return
        sub.status = SubscriptionStatus.ACTIVE
        if period is not None:
            sub.expires_at = datetime.fromtimestamp(period, tz=UTC)
        await self._grant_group_link(sub)

    async def handle_subscription_updated(
        self, event_data: dict[str, Any], *, event_id: str | None = None,
        changed_at: int | None = None,
    ) -> None:
        user_subscription = await self._lock_event(event_data.get("id"), event_data, event_id, changed_at)
        if user_subscription is None:
            return
        if user_subscription.status == SubscriptionStatus.CANCELLED:
            await self.db.commit()
            return

        # Update subscription details
        if event_data.get("current_period_start"):
            user_subscription.starts_at = datetime.fromtimestamp(
                event_data["current_period_start"], tz=UTC
            )
        if event_data.get("current_period_end"):
            user_subscription.expires_at = datetime.fromtimestamp(
                event_data["current_period_end"], tz=UTC
            )

        # Update status based on provider status
        provider_status = event_data.get("status")
        cancel_at_period_end = event_data.get("cancel_at_period_end", False)
        if provider_status in ("active", "trialing"):
            user_subscription.status = SubscriptionStatus.ACTIVE
            if cancel_at_period_end:
                # Scheduled to cancel: keep access until period end.
                if user_subscription.cancelled_at is None:
                    user_subscription.cancelled_at = datetime.now(UTC)
            else:
                user_subscription.cancelled_at = None
                await self._grant_group_link(user_subscription)
        elif provider_status in ("incomplete", "paused"):
            user_subscription.status = SubscriptionStatus.PENDING
        elif provider_status == "incomplete_expired":
            user_subscription.status = SubscriptionStatus.EXPIRED
        elif provider_status == "unpaid":
            user_subscription.status = SubscriptionStatus.FAILED
        elif provider_status == "canceled":
            if user_subscription.status != SubscriptionStatus.CANCELLED or user_subscription.cancelled_at is None:
                user_subscription.cancelled_at = datetime.now(UTC)
            user_subscription.status = SubscriptionStatus.CANCELLED
            # Revoke the package's linked group from the user
            if user_subscription.package is not None:
                await self.db.execute(
                    delete(UserGroupLink).where(
                        UserGroupLink.user_id == user_subscription.user_id,
                        UserGroupLink.group_id == user_subscription.package.group_id,
                    )
                )
        # past_due: retain current status/access during the retry grace period.

        await self.db.commit()

        logger.info(
            "Updated subscription %s status to %s",
            user_subscription.guid, user_subscription.status,
        )

    async def handle_subscription_deleted(
        self, event_data: dict[str, Any], *, event_id: str | None = None,
        changed_at: int | None = None,
    ) -> None:
        user_subscription = await self._lock_event(event_data.get("id"), event_data, event_id, changed_at)
        if user_subscription is None:
            return
        # Update subscription status
        user_subscription.status = SubscriptionStatus.CANCELLED
        user_subscription.cancelled_at = datetime.now(UTC)

        # Revoke the package's linked group from the user
        if user_subscription.package is not None:
            await self.db.execute(
                delete(UserGroupLink).where(
                    UserGroupLink.user_id == user_subscription.user_id,
                    UserGroupLink.group_id == user_subscription.package.group_id,
                )
            )

        await self.db.commit()

        logger.info("Subscription %s deleted", user_subscription.guid)
