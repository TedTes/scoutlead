import re
from hashlib import sha256
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from auth.context import AuthContext
from db.models import WorkspaceBillingModel, WorkspaceModel
from shared.errors import ConfigurationError, ConflictError, NotFoundError


TERMINAL_SUBSCRIPTIONS = {"canceled", "incomplete_expired"}
STRIPE_API_VERSION = "2026-11-18.endive"


class BillingStatus(BaseModel):
    configured: bool
    test_mode: bool = False
    subscription_status: str | None = None
    cancel_at_period_end: bool = False


class StripeBilling:
    def __init__(self, settings: Settings, client: httpx.Client) -> None:
        self.client = client
        self.secret = (settings.stripe_secret_key or "").strip()
        self.price_id = (settings.stripe_price_id or "").strip()
        self.test_mode = self.secret.startswith(("sk_test_", "rk_test_"))
        self.origin = (settings.billing_app_origin or "").strip().rstrip("/")
        try:
            origin = urlsplit(self.origin)
            valid_origin = bool(
                origin.hostname and not origin.username and not origin.password
                and not any((origin.path, origin.query, origin.fragment))
                and (origin.scheme == "https" or (
                    settings.environment != "production" and origin.scheme == "http"
                    and origin.hostname in {"localhost", "127.0.0.1", "::1"}
                ))
            )
        except ValueError:
            valid_origin = False
        self.configured = bool(
            self.secret.startswith(("sk_test_", "sk_live_", "rk_test_", "rk_live_"))
            and re.fullmatch(r"price_[a-zA-Z0-9_]+", self.price_id) and valid_origin
        )
        self.return_url = f"{self.origin}/app/billing"

    def request(
        self, method: str, path: str, *, data: dict[str, str] | None = None,
        params: dict[str, str] | None = None, idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if not self.configured:
            raise ConfigurationError("Subscriptions are currently unavailable.")
        headers = {"Stripe-Version": STRIPE_API_VERSION}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        try:
            response = self.client.request(
                method, f"https://api.stripe.com/v1{path}", data=data, params=params,
                auth=(self.secret, ""), headers=headers,
            )
            response.raise_for_status()
            result = response.json()
        except (httpx.HTTPError, ValueError):
            raise ConfigurationError("Stripe billing is temporarily unavailable. Try again.") from None
        if not isinstance(result, dict):
            raise ConfigurationError("Stripe returned an invalid billing response.")
        return result

    def current_subscription(self, customer_id: str) -> dict[str, Any] | None:
        result = self.request("GET", "/subscriptions", params={"customer": customer_id, "limit": "100"})
        for subscription in result["data"]:
            if subscription["status"] not in TERMINAL_SUBSCRIPTIONS:
                return subscription
        if result.get("has_more"):
            raise ConfigurationError("Unable to confirm the current subscription.")
        return None

    def validate_price(self) -> None:
        price = self.request("GET", f"/prices/{self.price_id}")
        recurring = price.get("recurring") or {}
        if not (
            price.get("active") and price.get("currency") == "cad" and price.get("unit_amount") == 100
            and recurring.get("interval") == "month" and recurring.get("interval_count") == 1
            and recurring.get("usage_type") == "licensed"
        ):
            raise ConfigurationError("The configured Stripe price must be CA$1 per month.")

    def checkout(self, workspace_id: str, customer_id: str, previous: str | None) -> dict[str, Any]:
        return self.request("POST", "/checkout/sessions", data={
            "mode": "subscription",
            "currency": "cad",
            "customer": customer_id,
            "line_items[0][price]": self.price_id,
            "line_items[0][quantity]": "1",
            "payment_method_types[0]": "card",
            "adaptive_pricing[enabled]": "false",
            "client_reference_id": workspace_id,
            "success_url": f"{self.return_url}?checkout=success",
            "cancel_url": f"{self.return_url}?checkout=canceled",
        }, idempotency_key=_key("checkout", customer_id, self.price_id, previous or "first"))


class WorkspaceBilling:
    def __init__(self, session: Session, auth: AuthContext, stripe: StripeBilling) -> None:
        self.session = session
        self.auth = auth
        self.stripe = stripe

    def _workspace(self, *, lock: bool = False) -> str:
        if not self.auth.user_id or not self.auth.workspace_id or self.auth.service_account:
            raise NotFoundError("Billing is available to the workspace owner.")
        query = select(WorkspaceModel.id).where(
            WorkspaceModel.id == self.auth.workspace_id, WorkspaceModel.owner_user_id == self.auth.user_id,
        )
        workspace_id = self.session.scalar(query.with_for_update() if lock else query)
        if workspace_id is None:
            raise NotFoundError("Billing is available to the workspace owner.")
        return workspace_id

    def _billing(self, workspace_id: str) -> WorkspaceBillingModel | None:
        return self.session.get(WorkspaceBillingModel, (workspace_id, self.stripe.test_mode))

    def _customer(self) -> str | None:
        workspace_id = self._workspace()
        billing = self._billing(workspace_id) if self.stripe.configured else None
        customer_id = billing.stripe_customer_id if billing else None
        self.session.rollback()
        return customer_id

    def status(self) -> BillingStatus:
        customer_id = self._customer()
        subscription = self.stripe.current_subscription(customer_id) if customer_id else None
        return BillingStatus(
            configured=self.stripe.configured,
            test_mode=self.stripe.test_mode,
            subscription_status=subscription["status"] if subscription else None,
            cancel_at_period_end=bool(subscription and subscription.get("cancel_at_period_end")),
        )

    def checkout(self) -> str:
        workspace_id = self._workspace(lock=True)
        self.stripe.validate_price()
        billing = self._billing(workspace_id)
        if billing is None:
            customer = self.stripe.request("POST", "/customers", data={
                "metadata[workspace_id]": workspace_id,
            }, idempotency_key=_key("customer", self.stripe.origin, workspace_id))
            billing = WorkspaceBillingModel(
                workspace_id=workspace_id, test_mode=self.stripe.test_mode, stripe_customer_id=customer["id"],
            )
            self.session.add(billing)
            self.session.commit()
            workspace_id = self._workspace(lock=True)
            billing = self._billing(workspace_id)
            if billing is None:
                raise ConfigurationError("Unable to save the Stripe customer.")

        customer_id = billing.stripe_customer_id
        if self.stripe.current_subscription(customer_id):
            raise ConflictError("This workspace already has a subscription. Open Billing to manage it.")

        previous = billing.stripe_checkout_session_id
        if previous:
            checkout = self.stripe.request("GET", f"/checkout/sessions/{previous}")
            if checkout["status"] == "open":
                self.session.rollback()
                return _stripe_url(checkout, "checkout.stripe.com")
            if checkout["status"] == "complete":
                subscription_id = checkout.get("subscription")
                subscription = self.stripe.request("GET", f"/subscriptions/{subscription_id}") if subscription_id else None
                if not subscription or subscription["status"] not in TERMINAL_SUBSCRIPTIONS:
                    raise ConflictError("Stripe is confirming this checkout. Refresh Billing in a moment.")
            elif checkout["status"] != "expired":
                raise ConfigurationError("Unable to confirm the previous checkout.")

        checkout = self.stripe.checkout(workspace_id, customer_id, previous)
        url = _stripe_url(checkout, "checkout.stripe.com")
        billing.stripe_checkout_session_id = checkout["id"]
        self.session.commit()
        return url

    def portal(self) -> str:
        customer_id = self._customer()
        if not self.stripe.configured:
            raise ConfigurationError("Subscriptions are currently unavailable.")
        if not customer_id:
            raise NotFoundError("There is no Stripe billing account for this workspace yet.")
        result = self.stripe.request("POST", "/billing_portal/sessions", data={
            "customer": customer_id, "return_url": self.stripe.return_url,
        })
        return _stripe_url(result, "billing.stripe.com")


def _key(*parts: str) -> str:
    return "scoutlead-" + sha256("\0".join(parts).encode()).hexdigest()


def _stripe_url(result: dict[str, Any], host: str) -> str:
    url = result.get("url")
    if isinstance(url, str):
        parsed = urlsplit(url)
        if parsed.scheme == "https" and parsed.netloc == host:
            return url
    raise ConfigurationError("Stripe did not return a valid billing link.")
