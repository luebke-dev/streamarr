"""Base class for payment providers."""

from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Any


class PaymentProviderPlugin(ABC):
    """
    Abstract base class for payment provider plugins.

    Payment provider plugins handle subscription payments and
    billing through services like Stripe, PayPal, etc.
    """

    @abstractmethod
    async def create_product_and_price(
        self,
        name: str,
        description: str | None,
        price: Decimal,
        currency: str,
        interval: str,
        *,
        metadata: dict[str, str] | None = None,
    ) -> tuple[Any, Any]: ...

    @abstractmethod
    async def create_setup_intent(
        self, customer_id: str, *, metadata: dict[str, str] | None = None
    ) -> dict[str, Any]: ...

    @abstractmethod
    async def get_payment_methods(
        self, customer_id: str, type: str = "card"
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def detach_payment_method(self, payment_method_id: str) -> bool: ...

    @abstractmethod
    async def set_default_payment_method(
        self, customer_id: str, payment_method_id: str
    ) -> bool: ...

    @abstractmethod
    async def get_invoices(
        self, customer_id: str, limit: int = 10
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def create_checkout_session(
        self, user_id: str, plan_id: str, **kwargs
    ) -> dict[str, Any]:
        pass

    @abstractmethod
    async def cancel_subscription(self, subscription_id: str, **kwargs) -> bool:
        pass

    @abstractmethod
    async def get_subscription_status(self, subscription_id: str) -> dict[str, Any]:
        pass

    live_mode: bool

    @abstractmethod
    def get_name(self) -> str: ...

    @abstractmethod
    async def create_customer(
        self, *, email: str | None, metadata: dict[str, str], idempotency_key: str
    ) -> str: ...

    @abstractmethod
    async def create_subscription(
        self,
        *,
        customer_id: str,
        price_id: str,
        reference: str,
        payment_method_id: str | None = None,
    ) -> Any: ...

    @abstractmethod
    async def verify_webhook_signature(
        self, payload: bytes, signature: str
    ) -> dict[str, Any]: ...
