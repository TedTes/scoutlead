from __future__ import annotations

import base64
import json
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from db.models import WorkspaceModel
from db.session import create_database
from email_connections.crypto import TokenCipher
from email_connections.gmail_sync import SYNC_SCOPE
from email_connections.repository import EmailConnectionRepository
from email_connections.schemas import EmailProvider
from email_connections.service import DRAFT_SCOPE, GmailOAuthService
from products.repository import ProductRepository
from products.schemas import DiscoverySource, DiscoverySourceType, ProductCreate, QualificationCriterion
from shared.errors import ValidationError

WORKSPACE_ID = "workspace:gmail"


def test_gmail_authorization_url_requests_only_read_access_and_signed_product_state() -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    with session_factory() as session:
        _create_workspace(session)
        product = ProductRepository(session, workspace_id=WORKSPACE_ID).create(_product_create())
        service = GmailOAuthService(session=session, settings=_settings(), workspace_id=WORKSPACE_ID)

        result = service.authorization_url(product.id)

        parsed = urlparse(result.authorization_url)
        params = parse_qs(parsed.query)
        assert parsed.netloc == "accounts.google.com"
        assert params["client_id"] == ["client-id"]
        assert params["access_type"] == ["offline"]
        assert params["prompt"] == ["consent"]
        scopes = params["scope"][0].split()
        assert scopes == ["openid", "email", SYNC_SCOPE]
        assert params["include_granted_scopes"] == ["false"]
        decoded_state = service._decode_state(params["state"][0])
        assert decoded_state["product_id"] == product.id
        assert decoded_state["workspace_id"] == WORKSPACE_ID


@pytest.mark.parametrize(("grant", "error"), [
    (SYNC_SCOPE, None),
    ("https://www.googleapis.com/auth/gmail.send", "read access was not granted"),
    (f"{SYNC_SCOPE} https://www.googleapis.com/auth/gmail.send", "additional permissions"),
])
@pytest.mark.parametrize("with_product", [True, False])
def test_gmail_oauth_callback_stores_only_read_only_grants(monkeypatch, grant, error, with_product) -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    key = Fernet.generate_key().decode()

    class Response:
        status_code = 200
        text = "{}"

        def __init__(self, payload: dict) -> None:
            self.payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self.payload

    def fake_post(url: str, **kwargs):
        assert url == "https://oauth2.googleapis.com/token"
        assert kwargs["data"]["grant_type"] == "authorization_code"
        return Response(
            {
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "scope": f"openid https://www.googleapis.com/auth/userinfo.email {grant}",
                "id_token": _fake_id_token({"email": "founder@example.com"}),
            }
        )

    monkeypatch.setattr("email_connections.service.httpx.post", fake_post)

    with session_factory() as session:
        _create_workspace(session)
        settings = _settings(key=key)
        product = ProductRepository(session, workspace_id=WORKSPACE_ID).create(_product_create()) if with_product else None
        service = GmailOAuthService(session=session, settings=settings, workspace_id=WORKSPACE_ID)
        state = parse_qs(urlparse(service.authorization_url(product.id if product else None).authorization_url).query)["state"][0]

        callback = GmailOAuthService(session=session, settings=settings)
        if error:
            with pytest.raises(ValidationError, match=error):
                callback.complete_oauth(code="oauth-code", state=state)
            assert EmailConnectionRepository(session).get_active_for_workspace(WORKSPACE_ID) is None
            return

        connection = callback.complete_oauth(code="oauth-code", state=state)

        stored = EmailConnectionRepository(session).get_active_for_workspace(WORKSPACE_ID)
        assert connection.connected is True
        assert connection.workspace_id == WORKSPACE_ID
        assert connection.product_id is None
        assert connection.email_address == "founder@example.com"
        assert stored is not None
        assert stored.product_id is None
        assert SYNC_SCOPE in stored.scopes
        assert stored.encrypted_refresh_token != "refresh-token"
        assert TokenCipher(key).decrypt(stored.encrypted_refresh_token or "") == "refresh-token"
        assert service.status().connected is True


def test_gmail_disconnect_clears_stored_refresh_token() -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    key = Fernet.generate_key().decode()

    with session_factory() as session:
        _create_workspace(session)
        product = ProductRepository(session, workspace_id=WORKSPACE_ID).create(_product_create())
        EmailConnectionRepository(session).upsert(
            workspace_id=WORKSPACE_ID,
            provider="gmail",
            email_address="founder@example.com",
            encrypted_refresh_token=TokenCipher(key).encrypt("refresh-token"),
            scopes=["openid", "email", "https://www.googleapis.com/auth/gmail.send"],
        )

        status = GmailOAuthService(
            session=session,
            settings=_settings(key=key),
            workspace_id=WORKSPACE_ID,
        ).disconnect(product.id)

        stored = EmailConnectionRepository(session).get_for_workspace(WORKSPACE_ID)
        assert status.connected is False
        assert status.workspace_id == WORKSPACE_ID
        assert stored is not None
        assert stored.disconnected_at is not None
        assert stored.encrypted_refresh_token is None


def test_gmail_status_reuses_workspace_connection_across_products() -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    key = Fernet.generate_key().decode()

    with session_factory() as session:
        _create_workspace(session)
        products = ProductRepository(session, workspace_id=WORKSPACE_ID)
        products.create(_product_create())
        second_product = products.create(_product_create(product_name="PaintOps"))
        EmailConnectionRepository(session).upsert(
            workspace_id=WORKSPACE_ID,
            provider="gmail",
            email_address="founder@example.com",
            encrypted_refresh_token=TokenCipher(key).encrypt("refresh-token"),
            scopes=["openid", "email", "https://www.googleapis.com/auth/gmail.send"],
        )

        status = GmailOAuthService(
            session=session,
            settings=_settings(key=key),
            workspace_id=WORKSPACE_ID,
        ).status(second_product.id)

        assert status.connected is True
        assert status.sync_enabled is False
        assert status.product_id == second_product.id
        assert status.workspace_id == WORKSPACE_ID
        assert status.email_address == "founder@example.com"


def test_gmail_draft_grant_is_independent_of_activity_sync(monkeypatch) -> None:
    import httpx

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = _settings().model_copy(update={
        "google_gmail_drafts_client_id": "draft-client",
        "google_gmail_drafts_client_secret": "draft-secret",
        "google_gmail_drafts_redirect_uri": "https://api.example.test/email/gmail/drafts/callback",
    })
    scopes = [DRAFT_SCOPE]

    def exchange(url, *, data, **_):
        assert data["client_id"] == "draft-client"
        assert data["redirect_uri"].endswith("/drafts/callback")
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "scope": " ".join(scopes),
            "refresh_token": "draft-refresh-token",
            "id_token": _fake_id_token({"email": "founder@example.com"}),
        })

    monkeypatch.setattr("email_connections.service.httpx.post", exchange)
    with session_factory() as session:
        _create_workspace(session)
        product = ProductRepository(session, workspace_id=WORKSPACE_ID).create(_product_create())
        connections = EmailConnectionRepository(session)
        sync = connections.upsert(
            workspace_id=WORKSPACE_ID, provider=EmailProvider.GMAIL,
            email_address="founder@example.com", encrypted_refresh_token="existing-token",
            scopes=[SYNC_SCOPE],
        )
        service = GmailOAuthService(
            session=session, settings=settings, workspace_id=WORKSPACE_ID,
            provider=EmailProvider.GMAIL_DRAFTS,
        )
        params = parse_qs(urlparse(service.authorization_url(product.id).authorization_url).query)
        assert params["scope"] == [f"openid email {DRAFT_SCOPE}"]
        assert params["login_hint"] == ["founder@example.com"]
        state = params["state"][0]
        read_service = GmailOAuthService(session=session, settings=settings)
        with pytest.raises(ValidationError, match="invalid for this connection"):
            read_service.complete_oauth(code="code", state=state)
        scopes.append("https://www.googleapis.com/auth/gmail.send")
        with pytest.raises(ValidationError, match="additional permissions"):
            service.complete_oauth(code="code", state=state)
        scopes.pop()
        service.complete_oauth(code="code", state=state)
        assert read_service.status(product.id).drafts.connected
        assert read_service.status(product.id).sync_enabled
        assert connections.get_for_workspace(WORKSPACE_ID).encrypted_refresh_token == sync.encrypted_refresh_token
        status = service.disconnect(product.id)
        assert not status.drafts.connected
        assert status.sync_enabled


def _settings(key: str | None = None) -> Settings:
    return Settings(
        google_oauth_client_id="client-id",
        google_oauth_client_secret="client-secret",
        google_oauth_redirect_uri="http://localhost:8000/email/gmail/callback",
        google_oauth_state_secret="state-secret",
        google_token_encryption_key=key or Fernet.generate_key().decode(),
    )


def _product_create(product_name: str = "QuoteVan") -> ProductCreate:
    return ProductCreate(
        product_name=product_name,
        product_description="Mobile quoting software for painters.",
        target_customer="Residential painters",
        problem_being_solved="Quotes are slow.",
        value_proposition="Create faster quote packages.",
        target_geography="Toronto ON",
        validation_goal="Find painters to validate the product.",
        qualification_criteria=[QualificationCriterion(label="Residential painting business")],
        preferred_discovery_sources=[
            DiscoverySource(type=DiscoverySourceType.WEB_SEARCH, value="painters Toronto")
        ],
        outreach_objective="Ask for a short product conversation.",
        constraints=[],
    )


def _create_workspace(session, workspace_id: str = WORKSPACE_ID) -> None:
    session.add(WorkspaceModel(id=workspace_id, name="Test workspace"))
    session.commit()


def _fake_id_token(payload: dict) -> str:
    header = {"alg": "none"}
    return ".".join(
        [
            _urlsafe(json.dumps(header).encode()),
            _urlsafe(json.dumps(payload).encode()),
            "signature",
        ]
    )


def _urlsafe(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")
