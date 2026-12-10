from datetime import datetime, timezone

from cryptography.fernet import Fernet
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db.models import WorkspaceModel
from db.session import create_database
from email_connections.crypto import TokenCipher
from email_connections.repository import EmailConnectionRepository
from leads.schemas import LeadRead
from messages.schemas import MessageRead, MessageStatus
from products.repository import ProductRepository
from products.schemas import DiscoverySource, DiscoverySourceType, ProductRead, QualificationCriterion
from shared.errors import ConfigurationError
from tools.email import EmailTool


def test_resend_email_provider_posts_traceable_payload(monkeypatch) -> None:
    captured: dict = {}

    class Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, str]:
            return {"id": "email_123"}

    def fake_post(url: str, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return Response()

    monkeypatch.setattr("tools.email.httpx.post", fake_post)
    now = datetime.now(timezone.utc)
    product = ProductRead(
        id="product_123",
        product_name="Loop",
        product_description="Async standups",
        target_customer="Remote teams",
        problem_being_solved="Meeting fatigue",
        value_proposition="Async blockers",
        target_geography="North America",
        validation_goal="Book interviews",
        qualification_criteria=[QualificationCriterion(label="Remote engineering team")],
        preferred_discovery_sources=[
            DiscoverySource(type=DiscoverySourceType.WEB_SEARCH, value="remote engineering teams")
        ],
        outreach_objective="Ask for a call",
        constraints=[],
        archived_at=None,
        created_at=now,
        updated_at=now,
    )
    lead = LeadRead(
        id="lead_123",
        campaign_id="campaign_123",
        product_id=product.id,
        company_name="Fernwood Labs",
        website_url="https://fernwood.example",
        contact_email="founder@fernwood.example",
        geography="North America",
        description="Remote engineering team",
        source="search",
        raw_sources=[],
        status="awaiting_approval",
        research=None,
        qualification=None,
        created_at=now,
        updated_at=now,
    )
    message = MessageRead(
        id="message_123",
        campaign_id="campaign_123",
        product_id=product.id,
        lead_id=lead.id,
        channel="email",
        subject="Loop question",
        body="Open to a short discovery call?",
        personalization_notes=[],
        approach_tag="concise_validation_request",
        status=MessageStatus.APPROVED,
        approval={"approved_by": "tedros"},
        sent_at=None,
        provider_message_id=None,
        failure_reason=None,
        created_at=now,
        updated_at=now,
    )

    result = EmailTool(
        provider="resend",
        resend_api_key="re_test",
        from_address="founder@example.com",
        from_name="ScoutLead",
        reply_to="reply@example.com",
    ).send(product=product, lead=lead, message=message)

    assert result.provider_message_id == "resend:email_123"
    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["headers"]["authorization"] == "Bearer re_test"
    assert captured["headers"]["Idempotency-Key"] == message.id
    assert captured["json"]["from"] == "ScoutLead <founder@example.com>"
    assert captured["json"]["to"] == [lead.contact_email]
    assert captured["json"]["reply_to"] == "reply@example.com"
    assert captured["json"]["subject"] == "Loop question"
    assert captured["json"]["text"] == message.body
    assert {"name": "message_id", "value": message.id} in captured["json"]["tags"]


def test_gmail_provider_cannot_send_even_with_a_legacy_send_token(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    key = Fernet.generate_key().decode()

    def fake_post(*args, **kwargs):
        pytest.fail("A disabled Gmail sender must not call Google")

    monkeypatch.setattr("tools.email.httpx.post", fake_post)

    with session_factory() as session:
        workspace_id = "workspace:gmail-tool"
        session.add(WorkspaceModel(id=workspace_id, name="Gmail tool workspace"))
        session.commit()
        product = ProductRepository(session, workspace_id=workspace_id).create(
            _product_create(
                product_name="QuoteVan",
                product_description="Mobile quoting software for painters.",
            )
        )
        EmailConnectionRepository(session).upsert(
            workspace_id=workspace_id,
            provider="gmail",
            email_address="founder@example.com",
            encrypted_refresh_token=TokenCipher(key).encrypt("refresh-token"),
            scopes=["openid", "email", "https://www.googleapis.com/auth/gmail.send"],
        )

        now = datetime.now(timezone.utc)
        lead = LeadRead(
            id="lead_123",
            campaign_id="campaign_123",
            product_id=product.id,
            company_name="Toronto Painters",
            website_url="https://torontopainters.example",
            contact_email="owner@torontopainters.example",
            geography="Toronto",
            description="Painting contractor",
            source="search",
            raw_sources=[],
            status="awaiting_approval",
            created_at=now,
            updated_at=now,
        )
        message = MessageRead(
            id="message_123",
            campaign_id="campaign_123",
            product_id=product.id,
            lead_id=lead.id,
            channel="email",
            subject="QuoteVan question",
            body="Hi there,\n\nOpen to a quick question?",
            personalization_notes=[],
            approach_tag="concise_validation_request",
            status=MessageStatus.APPROVED,
            approval={"approved_by": "operator"},
            sent_at=None,
            provider_message_id=None,
            failure_reason=None,
            created_at=now,
            updated_at=now,
        )

        tool = EmailTool(provider="gmail", compliance_enabled=True).bind_session(session)
        assert not tool.is_configured
        with pytest.raises(ConfigurationError, match="activity sync only"):
            tool.send(product=ProductRead.model_validate(product), lead=lead, message=message)


def _product_create(product_name: str, product_description: str):
    from products.schemas import ProductCreate

    return ProductCreate(
        product_name=product_name,
        product_description=product_description,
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
