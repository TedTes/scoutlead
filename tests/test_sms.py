from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main
from app.config import Settings
from app.dependencies import create_app_services
from db.models import AdminAuditEventModel, LeadModel
from db.session import create_database
from products.repository import DEFAULT_WORKSPACE_ID, ProductRepository
from products.schemas import ProductCreate, QualificationCriterion
from shared.utils import new_id, utcnow
from sms.adapter import IncomingSms, InvalidSmsWebhook, SmsDelivery, SmsSubmissionUncertain


class TestSmsAdapter:
    __test__ = False
    provider = "example"
    sender = "+14165550100"

    def __init__(self):
        self.submissions = []
        self.event = None
        self.uncertain = False

    def send(self, message):
        self.submissions.append(message)
        if self.uncertain:
            raise SmsSubmissionUncertain()
        return SmsDelivery(f"provider-{len(self.submissions)}", "queued")

    def verify_webhook(self, *, url, headers, body):
        assert url.startswith("https://api.example.test/sms/webhooks/")
        if headers.get("x-test-signature") != "valid":
            raise InvalidSmsWebhook()
        return self.event


@pytest.fixture
def sms_api(monkeypatch):
    settings = Settings(
        _env_file=None, database_url="postgresql://test:test@localhost/test", api_auth_token="test-token",
        environment="test", public_api_base="https://api.example.test", auto_create_tables=False,
    )
    services = create_app_services(settings)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    create_database(engine)
    services.db.session_factory = sessionmaker(engine, expire_on_commit=False)
    with services.db.session_factory() as session:
        product = ProductRepository(session).create(ProductCreate(
            product_name="Web design", target_customer="Contractors", target_geography="Toronto",
            qualification_criteria=[QualificationCriterion(label="Web presence")],
        ))
        lead = LeadModel(
            id=new_id("lead"), product_id=product.id, company_name="Example HVAC",
            status="new", shortlisted_at=utcnow(), source="test", raw_sources=[],
        )
        session.add(lead)
        session.commit()

    monkeypatch.setattr(app.main, "get_settings", lambda: settings)
    monkeypatch.setattr(app.main, "create_app_services", lambda _: services)
    with TestClient(app.main.create_app(), headers={"Authorization": "Bearer test-token"}) as client:
        yield client, services, lead.id
    engine.dispose()


def sms_request():
    return {
        "request_id": str(uuid4()), "recipient": "(416) 555-0101", "body": "Your home page draft is ready.",
        "consent_confirmed": True,
    }


def test_default_disables_sending_and_requires_authenticated_approve(sms_api):
    client, services, lead_id = sms_api
    assert client.get("/sms/status").json() == {"enabled": False, "sender": None}
    assert client.post(f"/leads/{lead_id}/sms", json=sms_request()).status_code == 503
    adapter = TestSmsAdapter()
    services.sms_adapters[DEFAULT_WORKSPACE_ID] = adapter
    data = {**sms_request(), "consent_confirmed": False}
    assert client.post(f"/leads/{lead_id}/sms", json=data).status_code == 422
    assert client.post(f"/leads/{lead_id}/sms", json=sms_request(), headers={"Authorization": ""}).status_code == 401
    assert adapter.submissions == []


def test_sms_delivery_and_replies_share_the_lead_timeline(sms_api):
    client, services, lead_id = sms_api
    adapter = TestSmsAdapter()
    services.sms_adapters[DEFAULT_WORKSPACE_ID] = adapter
    path = f"/leads/{lead_id}/sms"
    outreach_path = f"/leads/{lead_id}/outreach-status"
    request = sms_request()
    message = client.post(path, json=request).json()
    assert message["status"] == "queued"
    assert client.post(path, json=request).json() == message
    assert client.post(path, json={**request, "body": "Changed"}).status_code == 409
    assert len(adapter.submissions) == 1
    webhook = adapter.submissions[0].callback_url.removeprefix("https://api.example.test")

    adapter.event = SmsDelivery("provider-1", "delivered")
    assert client.post(webhook).status_code == 403
    assert client.get(f"{path}/{message['id']}").json()["status"] == "queued"
    assert client.get(outreach_path).json()["last_contacted_at"] is None
    signed = {"x-test-signature": "valid", "Authorization": ""}
    assert client.post(webhook, headers=signed).status_code == 204
    assert client.get(outreach_path).json()["reminder"] is not None
    adapter.event = SmsDelivery("provider-1", "sent")
    client.post(webhook, headers=signed)
    assert client.get(f"{path}/{message['id']}").json()["status"] == "delivered"

    adapter.event = IncomingSms("reply-1", "+14165550101", adapter.sender, "Looks good!")
    assert client.post(webhook, headers=signed).status_code == 204
    assert client.post(webhook, headers=signed).status_code == 204
    history = client.get(outreach_path).json()
    assert history["reminder"] is None
    assert history["stage"] == "replied"
    text = [event for event in history["timeline"] if event["channel"] == "text" and event["outcome"] != "reminder"]
    assert [event["outcome"] for event in text] == ["replied", "message_sent"]
    assert text[-1]["details"]["sms_status"] == "delivered"

    adapter.event = IncomingSms("stop-1", "+14165550101", adapter.sender, "STOP")
    assert client.post(webhook, headers=signed).status_code == 204
    assert client.post(path, json=sms_request()).status_code == 409
    assert len(adapter.submissions) == 1
    with services.db.session_factory() as session:
        assert session.get(LeadModel, lead_id).contact_policy_status == "allowed"


def test_timeout_does_not_resend_and_callback_can_reconcile(sms_api):
    client, services, lead_id = sms_api
    adapter = TestSmsAdapter()
    adapter.uncertain = True
    services.sms_adapters[DEFAULT_WORKSPACE_ID] = adapter
    path = f"/leads/{lead_id}/sms"
    request = sms_request()
    message = client.post(path, json=request).json()
    assert message["status"] == "unknown"
    assert client.post(path, json=request).json() == message
    assert len(adapter.submissions) == 1
    adapter.event = SmsDelivery("provider-1", "sent", message_id=message["id"])
    webhook = adapter.submissions[0].callback_url.removeprefix("https://api.example.test")
    assert client.post(webhook, headers={"x-test-signature": "valid"}).status_code == 204
    assert client.get(f"{path}/{message['id']}").json()["status"] == "sent"


def test_shared_phone_does_not_assign_reply_to_the_wrong_lead(sms_api):
    client, services, lead_id = sms_api
    adapter = TestSmsAdapter()
    services.sms_adapters[DEFAULT_WORKSPACE_ID] = adapter
    with services.db.session_factory() as session:
        existing = session.get(LeadModel, lead_id)
        other_lead = LeadModel(
            id=new_id("lead"), product_id=existing.product_id, company_name="Another company",
            source="test", raw_sources=[], status="new", shortlisted_at=utcnow(),
        )
        session.add(other_lead)
        session.commit()
    for target in (lead_id, other_lead.id):
        assert client.post(f"/leads/{target}/sms", json=sms_request()).status_code == 200
    webhook = adapter.submissions[0].callback_url.removeprefix("https://api.example.test")
    adapter.event = IncomingSms("reply-1", "+14165550101", adapter.sender, "Who is this?")
    assert client.post(webhook, headers={"x-test-signature": "valid"}).status_code == 204
    for target in (lead_id, other_lead.id):
        events = client.get(f"/leads/{target}/outreach-status").json()["timeline"]
        assert all(event["outcome"] != "replied" for event in events)


def test_admin_pause_blocks_new_sends_and_keeps_existing_callbacks(sms_api):
    client, services, lead_id = sms_api
    adapter = TestSmsAdapter()
    services.sms_adapters[DEFAULT_WORKSPACE_ID] = adapter
    path = f"/leads/{lead_id}/sms"
    request = sms_request()
    assert client.get("/admin/sms-settings").json() == {"sending_paused": False}
    assert client.post(path, json=request).json()["status"] == "queued"
    response = client.put("/admin/sms-settings", json={"sending_paused": True})
    assert response.json() == {"sending_paused": True}
    assert client.get("/sms/status").json()["enabled"] is False
    assert client.post(path, json=sms_request()).status_code == 409
    assert client.post(path, json=request).json()["status"] == "queued"
    assert len(adapter.submissions) == 1

    webhook = adapter.submissions[0].callback_url.removeprefix("https://api.example.test")
    adapter.event = SmsDelivery("provider-1", "delivered")
    assert client.post(webhook, headers={"x-test-signature": "valid"}).status_code == 204
    assert client.post(path, json=request).json()["status"] == "delivered"
    assert client.put("/admin/sms-settings", json={"sending_paused": False}).status_code == 200
    assert client.get("/sms/status").json()["enabled"] is True
    assert client.post(path, json=sms_request()).json()["status"] == "queued"
    with services.db.session_factory() as session:
        events = list(session.scalars(select(AdminAuditEventModel).where(
            AdminAuditEventModel.entity_type == "sms_settings",
        ).order_by(AdminAuditEventModel.created_at)))
        assert [event.action for event in events] == ["pause", "resume"]
