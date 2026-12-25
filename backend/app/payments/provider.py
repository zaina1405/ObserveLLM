"""Gifts catalog and payment providers.

PLACEHOLDER: no real money moves yet. The interface mirrors how Stripe
Checkout (or Buy Me a Coffee / Ko-fi webhooks) work, so plugging one in means
writing one class:

  1. create_checkout(order) -> URL the browser is sent to
  2. the provider calls POST /api/payments/webhook when payment succeeds
  3. verify_webhook() checks the signature; the order is fulfilled once

Never fulfil a gift from the browser's word alone: only the verified webhook
(or the dev provider in local development) marks an order as paid.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Gift:
    id: str
    name: str
    blurb: str
    amount_cents: int
    items: dict[str, int]
    book_slug: str | None = None
    available: bool = True


CATALOG: dict[str, Gift] = {
    g.id: g
    for g in [
        Gift("berry_basket", "Basket of berries", "Drop a snack through the glass.", 100, {"berries": 8}),
        Gift("wood_bundle", "Bundle of wood", "Five logs it can't cut yet. What will it do with them?", 200, {"log": 5}),
        Gift("shiny_ring", "A shiny ring", "Useless. Mesmerizing. Calms it down.", 300, {"ring": 1}),
        Gift("strange_blade", "A strange blade", "A tool from our world it has never seen.", 500, {"iron_knife": 1}),
        Gift("giants_book", "Book: The Giants Beyond the Glass", "Tell it about us. It may not like what it reads.", 300, {"book": 1}, book_slug="gift_giants_beyond_the_glass"),
        Gift("friend", "A friend (coming soon)", "A second creature that lives on a prepaid token budget.", 1000, {}, available=False),
    ]
}


@dataclass
class CheckoutResult:
    checkout_url: str | None
    completed: bool  # True when the provider confirmed payment synchronously (dev only)


@dataclass
class WebhookEvent:
    id: str
    type: str
    order_id: str
    provider_ref: str | None


class PaymentError(Exception):
    pass


class PaymentProvider:
    name = "base"

    async def create_checkout(self, order_id: str, gift: Gift, base_url: str) -> CheckoutResult:
        raise NotImplementedError

    def verify_webhook(self, headers: dict[str, str], body: bytes) -> WebhookEvent:
        raise NotImplementedError


class DisabledProvider(PaymentProvider):
    name = "disabled"

    async def create_checkout(self, order_id: str, gift: Gift, base_url: str) -> CheckoutResult:
        raise PaymentError("Donations are not live yet.")

    def verify_webhook(self, headers: dict[str, str], body: bytes) -> WebhookEvent:
        raise PaymentError("Donations are not live yet.")


class HmacWebhookMixin:
    """Stripe-style signature: header `X-Signature: t=<unix>,v1=<hex>` where
    v1 = HMAC-SHA256(secret, f"{t}.{body}"). Rejects stale timestamps so a
    captured request can't be replayed later."""

    secret: str
    tolerance_s = 300

    def sign(self, body: bytes, ts: int | None = None) -> str:
        ts = ts or int(time.time())
        mac = hmac.new(self.secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
        return f"t={ts},v1={mac}"

    def verify_webhook(self, headers: dict[str, str], body: bytes) -> WebhookEvent:
        sig = headers.get("x-signature", "")
        parts = dict(p.split("=", 1) for p in sig.split(",") if "=" in p)
        try:
            ts = int(parts.get("t", "0"))
        except ValueError:
            raise PaymentError("bad signature") from None
        if abs(time.time() - ts) > self.tolerance_s:
            raise PaymentError("stale signature")
        expected = hmac.new(self.secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, parts.get("v1", "")):
            raise PaymentError("bad signature")
        try:
            data = json.loads(body)
            return WebhookEvent(str(data["id"]), str(data["type"]), str(data["order_id"]), data.get("provider_ref"))
        except (ValueError, KeyError, TypeError):
            raise PaymentError("bad payload") from None


class DevProvider(HmacWebhookMixin, PaymentProvider):
    """Local development only: every checkout succeeds instantly. Production
    config validation refuses to start with this provider."""

    name = "dev"

    def __init__(self, secret: str):
        self.secret = secret

    async def create_checkout(self, order_id: str, gift: Gift, base_url: str) -> CheckoutResult:
        return CheckoutResult(checkout_url=None, completed=True)


def make_provider(settings) -> PaymentProvider:
    if settings.payment_provider == "dev":
        return DevProvider(settings.payments_webhook_secret)
    return DisabledProvider()
