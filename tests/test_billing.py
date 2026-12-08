import importlib
from urllib.parse import parse_qs

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from auth.context import AuthContext
from billing.service import StripeBilling, WorkspaceBilling
from db.models import UserModel, WorkspaceBillingModel, WorkspaceModel
from shared.errors import ConfigurationError, ConflictError, NotFoundError


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        UserModel.__table__.create(connection)
        WorkspaceModel.__table__.create(connection)
        migration = importlib.import_module("db.migrations.versions.20261208_0105_workspace_billing")
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
    with Session(engine) as session:
        session.add(UserModel(id="owner", clerk_user_id="owner"))
        session.add(WorkspaceModel(id="user:owner", owner_user_id="owner", name="Workspace"))
        session.commit()
        yield session
    engine.dispose()


def settings(**overrides):
    return Settings(_env_file=None, **{
        "stripe_secret_key": "sk_test_example", "stripe_price_id": "price_early_access",
        "billing_app_origin": "https://app.example.test", **overrides,
    })


class StripeStub:
    def __init__(self):
        self.price = {
            "active": True, "currency": "cad", "unit_amount": 100,
            "recurring": {"interval": "month", "interval_count": 1, "usage_type": "licensed"},
        }
        self.subscription = None
        self.sessions = {}
        self.calls = []

    def request(self, request):
        path = request.url.path
        self.calls.append((request.method, path))
        assert request.url.host == "api.stripe.com"
        assert request.headers["authorization"].startswith("Basic ")
        if path == "/v1/prices/price_early_access":
            return httpx.Response(200, json=self.price)
        if path == "/v1/customers":
            assert request.headers["idempotency-key"]
            assert parse_qs(request.content.decode()) == {"metadata[workspace_id]": ["user:owner"]}
            return httpx.Response(200, json={"id": "cus_owner"})
        if path == "/v1/subscriptions":
            assert request.url.params["customer"] == "cus_owner"
            return httpx.Response(200, json={"data": [self.subscription] if self.subscription else []})
        if path == "/v1/subscriptions/sub_first":
            return httpx.Response(200, json={"status": "canceled"})
        if path == "/v1/checkout/sessions":
            fields = parse_qs(request.content.decode())
            assert request.headers["idempotency-key"]
            assert fields["mode"] == ["subscription"]
            assert fields["currency"] == ["cad"]
            assert fields["customer"] == ["cus_owner"]
            assert fields["line_items[0][price]"] == ["price_early_access"]
            assert fields["line_items[0][quantity]"] == ["1"]
            assert fields["success_url"] == ["https://app.example.test/app/billing?checkout=success"]
            assert fields["cancel_url"] == ["https://app.example.test/app/billing?checkout=canceled"]
            session_id = f"cs_{len(self.sessions) + 1}"
            checkout = {"id": session_id, "status": "open", "url": f"https://checkout.stripe.com/{session_id}"}
            self.sessions[session_id] = checkout
            return httpx.Response(200, json=checkout)
        if path.startswith("/v1/checkout/sessions/"):
            return httpx.Response(200, json=self.sessions[path.rsplit("/", 1)[-1]])
        if path == "/v1/billing_portal/sessions":
            assert parse_qs(request.content.decode()) == {
                "customer": ["cus_owner"], "return_url": ["https://app.example.test/app/billing"],
            }
            return httpx.Response(200, json={"url": "https://billing.stripe.com/session/test"})
        raise AssertionError(f"Unexpected Stripe request: {path}")


def test_billing_subscription_lifecycle(session):
    stripe = StripeStub()
    with httpx.Client(transport=httpx.MockTransport(stripe.request)) as client:
        billing = WorkspaceBilling(session, AuthContext("owner", "user:owner"), StripeBilling(settings(), client))
        status = billing.status()
        assert status.configured and status.test_mode and status.subscription_status is None
        assert not stripe.calls
        assert billing.checkout() == "https://checkout.stripe.com/cs_1"
        assert billing.checkout() == "https://checkout.stripe.com/cs_1"
        assert stripe.calls.count(("POST", "/v1/customers")) == 1
        assert stripe.calls.count(("POST", "/v1/checkout/sessions")) == 1

        stripe.sessions["cs_1"].update(status="complete", subscription="sub_first")
        stripe.subscription = {"status": "active", "cancel_at_period_end": True}
        assert billing.status().subscription_status == "active"
        assert billing.status().cancel_at_period_end
        with pytest.raises(ConflictError, match="already has a subscription"):
            billing.checkout()
        assert billing.portal() == "https://billing.stripe.com/session/test"

        stripe.subscription = None
        assert billing.checkout() == "https://checkout.stripe.com/cs_2"
        assert session.get(WorkspaceBillingModel, ("user:owner", True)).stripe_checkout_session_id == "cs_2"
        assert WorkspaceBilling(session, AuthContext("owner", "user:owner"), StripeBilling(
            settings(stripe_secret_key="sk_live_example"), client,
        )).status().subscription_status is None


def test_billing_disallows_nonowners_and_invalid_prices(session):
    stripe = StripeStub()
    with httpx.Client(transport=httpx.MockTransport(stripe.request)) as client:
        provider = StripeBilling(settings(), client)
        for auth in (AuthContext("member", "user:owner"), AuthContext("owner", "user:owner", service_account=True)):
            billing = WorkspaceBilling(session, auth, provider)
            with pytest.raises(NotFoundError):
                billing.status()
            with pytest.raises(NotFoundError):
                billing.checkout()
            with pytest.raises(NotFoundError):
                billing.portal()
        assert not stripe.calls

        auth = AuthContext("owner", "user:owner")
        disabled = WorkspaceBilling(session, auth, StripeBilling(settings(stripe_secret_key=""), client))
        assert not disabled.status().configured
        with pytest.raises(ConfigurationError, match="unavailable"):
            disabled.checkout()
        assert not stripe.calls

        stripe.price["unit_amount"] = 1000
        with pytest.raises(ConfigurationError, match=r"CA\$1"):
            WorkspaceBilling(session, auth, provider).checkout()
        assert stripe.calls == [("GET", "/v1/prices/price_early_access")]
