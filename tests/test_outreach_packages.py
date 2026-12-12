from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from db.models import (
    AnthropicConnectionModel,
    AudienceResultModel,
    BusinessModel,
    LeadModel,
    LeadOutcomeModel,
    MessageModel,
    NicheModel,
    OutreachTemplateModel,
    ProductModel,
    TerritoryModel,
    UserModel,
    WorkspaceModel,
)
from db.session import create_database
from app.config import Settings
from demo_sites.connection import AnthropicConnection, AnthropicConnectionInput
from demo_sites.service import DemoAttachment, DemoGenerationError, LeadDemoService, generate_demo_draft
from demo_sites.vetting import enqueue_nightly_vetting, recent_reviews, vet_business
from job_queue.repository import QueueRepository
from job_queue.schemas import JobType
from db.models import QueueJobModel
from outreach_packages.schemas import (
    OutreachEventCreate,
    OutreachGenerateRequest,
    OutreachGenerationInput,
    OutreachMarkSentRequest,
    OutreachPackageUpdate,
    OutreachResponseClassifyRequest,
    OutreachTemplateCreate,
    OutreachTemplateUpdate,
)
from outreach_packages.service import (
    OutreachPackageService,
    OutreachTemplateService,
    _evidence,
)
from leads.workspace import WorkspaceLeadService
from shared.errors import ConfigurationError, NotFoundError, ValidationError, WorkflowBoundaryError
from shared.utils import new_id, utcnow


class _StructuredLLM:
    provider = "test-provider"
    model = "test-model"

    def __init__(self, *, invalid_call_first: bool = False) -> None:
        self.last_usage = {"input_tokens": 42, "output_tokens": 17}
        self.calls: list[dict] = []
        self.invalid_call_first = invalid_call_first

    def generate_object(self, **kwargs):
        self.calls.append(kwargs)
        payload = {
                "proposal": {
                    "positive_detail": "A verified 5-star rating across 30 public reviews.",
                    "observed_opportunity": "No quote or booking flow was found in the latest website check.",
                    "proposal_angle": "A simpler quote-request path using the supplied concept.",
                    "proof_url": "https://concept.example/demo",
                },
                "channels": {
                    "instagram": {
                        "initial": "Hi Lakeside Painting — I made a concept for a simpler quote-request path: https://concept.example/demo",
                        "follow_up": "Following up in case the concept link got buried. Happy to walk through it.",
                    },
                    "sms": {
                        "initial": "Hi Lakeside Painting — I made a concept for a simpler quote path. Open to a quick look?",
                        "follow_up": "Following up in case this got buried. Happy to send the link again.",
                    },
                    "email": {
                        "subject": "Website concept for Lakeside Painting",
                        "body": "Hi Lakeside Painting, I made a concept for a simpler quote-request path: https://concept.example/demo",
                        "follow_up_subject": "Following up — Lakeside Painting",
                        "follow_up_body": "Following up in case the website concept got buried. Happy to walk through it.",
                    },
                    "call": {
                        "opener": "Hi, I made a website concept for Lakeside Painting.",
                        "talking_points": ["The current quote path was the opportunity I focused on."],
                        "close": "Would it be useful if I sent the concept link?",
                    },
                },
                "prompt_version": 1,
            }
        if self.invalid_call_first and len(self.calls) == 1:
            payload["channels"]["call"]["opener"] = "x" * 241
        return kwargs["response_model"].model_validate(payload)


def test_boolean_evidence_labels_reflect_the_value() -> None:
    missing = _evidence({"signal_key": "primary_cta_present", "value": False})
    present = _evidence({"signal_key": "primary_cta_present", "value": True})

    assert missing.label == "Primary CTA missing"
    assert present.label == "Primary CTA present"


def test_outreach_package_uses_verified_signal_and_persists_edits() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        service = OutreachPackageService(
            session,
            workspace_id="workspace:first",
        )

        package = service.generate(result.id)

        assert package.channels == ["message", "call", "form", "email"]
        assert package.content.observation == "The latest website quality score was 42."
        assert package.phone == "416-555-0101"
        assert package.contact_url == "https://example.com/contact"
        assert package.provider == "template"
        assert package.model is None
        assert package.usage == {}
        assert "Lakeside Painting" in package.content.message.body
        assert "website" in package.content.message.body.lower()
        assert len(package.content.message.body) <= 160
        assert "example" not in package.content.message.body.lower()
        assert len(package.content.evidence_fingerprint) == 64
        assert package.content.reply_paths
        assert package.content.message.body.endswith("?")
        assert package.content.form.body.count("\n\n") >= 5
        assert package.content.call.ask.endswith("?")
        assert package.content.call.discovery_question == (
            "Is the current website mainly informational, or is it expected to generate inquiries?"
        )
        assert len(package.content.call.branches) == 6
        assert package.content.strategy.service_key == "website_modernization"
        assert package.content.strategy.phrasing_provider == "deterministic"
        assert package.content.message_template is not None
        assert package.content.message_template.lead_reason == package.content.observation
        assert package.content.message_template.opportunity
        assert package.content.message_template.opportunity
        assert service.generate(result.id).id == package.id
        assert session.scalar(
            select(func.count())
            .select_from(MessageModel)
            .where(MessageModel.channel == "outreach_package")
        ) == 1

        content = package.content.model_copy(deep=True)
        content.message.body = "Updated message grounded in the same verified opportunity evidence?"
        content.message_template.proof_url = "https://example.com/concept"
        updated = service.update(package.id, OutreachPackageUpdate(content=content))

        assert updated.content.message.body.startswith("Updated message")
        assert updated.content.message_template.proof_url == "https://example.com/concept"
        assert service.find_for_result(result.id).content.message.body == updated.content.message.body

        content = updated.content.model_copy(deep=True)
        content.call.selected_branch = "considered_expensive"
        branched = service.update(package.id, OutreachPackageUpdate(content=content))

        assert branched.content.call.selected_branch == "considered_expensive"

        invalid = branched.content.model_copy(deep=True)
        invalid.call.selected_branch = "invented-response"
        with pytest.raises(ValidationError, match="not part of this outreach playbook"):
            service.update(package.id, OutreachPackageUpdate(content=invalid))

        classification = service.classify_response(
            package.id,
            OutreachResponseClassifyRequest(
                channel="message",
                response_text="We already received an expensive quote for this.",
            ),
        )
        assert classification.category == "considered_expensive"
        assert classification.suggested_reply
        service.record_event(
            package.id,
            OutreachEventCreate(
                channel="message",
                event_type="draft_copied",
                variant_id=package.content.strategy.selected_variant,
            ),
        )
        analytics = service.analytics()
        assert analytics.total_events == 2
        assert analytics.by_event == {"response_classified": 1, "draft_copied": 1}


def test_explicit_generation_uses_provider_neutral_llm_and_persists_handoff() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        llm = _StructuredLLM()
        service = OutreachPackageService(
            session,
            workspace_id="workspace:first",
            llm=llm,
        )

        package = service.generate(
            result.id,
            OutreachGenerateRequest(
                outreach_input=OutreachGenerationInput(
                    channels=["instagram", "email"],
                    review_notes="The contact page is difficult to find from the main navigation.",
                    personal_detail="The business has 30 public reviews.",
                    concept_url="https://concept.example/demo",
                    concept_features=["Guided quote request", "Project gallery"],
                    persuasion_style="direct_specialist",
                )
            ),
        )

        assert len(llm.calls) == 1
        assert llm.calls[0]["task"] == "outreach_channel_generation"
        assert llm.calls[0]["context"]["sender"]["identity"] == "Conversion Studio"
        assert llm.calls[0]["context"]["outreach_input"]["persuasion_style"] == "direct_specialist"
        assert llm.calls[0]["context"]["outreach_input"]["review_notes"] == (
            "The contact page is difficult to find from the main navigation."
        )
        assert "Direct specialist" in llm.calls[0]["system"]
        assert package.provider == "test-provider"
        assert package.model == "test-model"
        assert package.usage == {"input_tokens": 42, "output_tokens": 17}
        assert package.content.outreach_input.concept_features == [
            "Guided quote request",
            "Project gallery",
        ]
        assert package.content.outreach_input.channels == ["instagram", "email"]
        assert package.content.generated_outreach is not None
        assert package.content.generated_outreach.channels.email.subject == (
            "Website concept for Lakeside Painting"
        )
        assert package.content.generated_outreach.proposal.proof_url == (
            "https://concept.example/demo"
        )
        assert service.find_for_result(result.id) is not None
        assert len(llm.calls) == 1

        edited_content = package.content.model_copy(deep=True)
        edited_message = "Hi Lakeside Painting — this is my edited Instagram message."
        edited_content.generated_outreach.channels.instagram.initial = edited_message
        edited = service.update(
            package.id,
            OutreachPackageUpdate(content=edited_content),
        )

        assert edited.content.generated_outreach.channels.instagram.initial == edited_message
        assert (
            service.find_for_result(result.id)
            .content.generated_outreach.channels.instagram.initial
            == edited_message
        )
        assert len(llm.calls) == 1

        expanded = service.generate(
            result.id,
            OutreachGenerateRequest(
                outreach_input=OutreachGenerationInput(channels=["call"])
            ),
        )

        assert len(llm.calls) == 2
        assert expanded.content.generated_outreach.channels.instagram is not None
        assert expanded.content.generated_outreach.channels.email is not None
        assert expanded.content.generated_outreach.channels.call is not None
        assert expanded.content.generated_outreach.channels.sms is None
        assert expanded.content.outreach_input.channels == ["instagram", "email", "call"]


@pytest.mark.parametrize("stream_response", [False, True])
def test_save_generated_email_to_gmail_then_sync_sent_message(monkeypatch, stream_response) -> None:
    import json
    from types import SimpleNamespace

    import httpx
    from cryptography.fernet import Fernet

    from email_connections import gmail_sync
    from email_connections.crypto import TokenCipher
    from email_connections.gmail_drafts import GMAIL_MCP_URL
    from email_connections.repository import EmailConnectionRepository
    from email_connections.schemas import EmailProvider
    from email_connections.service import DRAFT_SCOPE
    from outreach_packages.routes import save_gmail_draft

    key = Fernet.generate_key().decode()
    settings = Settings(
        google_token_encryption_key=key,
        google_gmail_drafts_client_id="draft-client",
        google_gmail_drafts_client_secret="draft-secret",
        google_gmail_drafts_redirect_uri="https://example.com/email/gmail/drafts/callback",
    )
    link = "https://mail.google.com/mail/u/0/#drafts?compose=draft-1"
    calls = []

    def post(url, **kwargs):
        request = httpx.Request("POST", url)
        if url == settings.google_oauth_token_url:
            assert kwargs["data"]["client_id"] == "draft-client"
            assert kwargs["data"]["refresh_token"] == "draft-refresh-token"
            return httpx.Response(200, request=request, json={
                "access_token": "draft-token", "scope": DRAFT_SCOPE,
            })
        assert url == GMAIL_MCP_URL
        assert kwargs["headers"]["Authorization"] == "Bearer draft-token"
        assert kwargs["json"]["method"] == "tools/call"
        assert kwargs["json"]["params"]["name"] == "create_draft"
        calls.append(kwargs["json"]["params"]["arguments"])
        draft = {"id": "draft-1", "threadId": "thread-1", "viewUrl": link}
        if stream_response:
            payload = {"id": 1, "result": {"content": [{"type": "text", "text": json.dumps(draft)}]}}
            return httpx.Response(200, request=request, headers={"content-type": "text/event-stream"},
                                  text=f"event: message\ndata: {json.dumps(payload)}\n\n")
        return httpx.Response(200, request=request, json={"id": 1, "result": {"structuredContent": draft}})

    monkeypatch.setattr("email_connections.gmail_drafts.httpx.post", post)
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        workspace = "workspace:first"
        lead = session.get(LeadModel, result.outreach_lead_id)
        mailbox = "founder@example.com"
        EmailConnectionRepository(session).upsert(
            workspace_id=workspace, provider=EmailProvider.GMAIL_DRAFTS, email_address=mailbox,
            encrypted_refresh_token=TokenCipher(key).encrypt("draft-refresh-token"), scopes=[DRAFT_SCOPE],
        )
        llm = _StructuredLLM()
        service = OutreachPackageService(session, workspace_id=workspace, llm=llm)
        package = service.generate(result.id, OutreachGenerateRequest(
            outreach_input=OutreachGenerationInput(channels=["email"], concept_url="https://concept.example/demo"),
        ))
        edited = package.content.model_copy(deep=True)
        edited.generated_outreach.channels.email.body = "My edited message with https://concept.example/demo"
        service.update(package.id, OutreachPackageUpdate(content=edited))
        services = SimpleNamespace(settings=settings, llm=llm)
        saved = save_gmail_draft(package.id, session, workspace, services)
        assert save_gmail_draft(package.id, session, workspace, services) == saved
        assert saved.view_url == link
        assert len(llm.calls) == 1
        assert calls == [{
            "to": [lead.contact_email], "subject": edited.generated_outreach.channels.email.subject,
            "body": edited.generated_outreach.channels.email.body,
        }]
        assert lead.last_contacted_at is None
        assert session.scalar(select(func.count()).select_from(LeadOutcomeModel)) == 0

        message = {
            "id": "sent-1", "thread_id": "thread-1", "occurred_at": utcnow(),
            "sender": mailbox, "recipients": [lead.contact_email],
            "subject": calls[0]["subject"], "body": calls[0]["body"],
            "demo_url": None, "touch_token": None, "sent": True, "automatic": False, "bounce": False,
        }
        snapshot = {"workspace": workspace, "email": mailbox}
        lead.contact_email = None
        assert not gmail_sync._apply(session, snapshot, {**message, "draft": True}, {})
        assert gmail_sync._apply(session, snapshot, message, {})
        assert gmail_sync._apply(session, snapshot, message, {})
        session.commit()
        events = session.scalars(select(LeadOutcomeModel).where(LeadOutcomeModel.outcome == "message_sent")).all()
        assert len(events) == 1
        assert events[0].details["body"] == edited.generated_outreach.channels.email.body
        assert lead.last_contacted_at is not None


def test_follow_up_is_requested_separately_and_preserved_when_regenerating_initial_draft() -> None:
    from outcomes.schemas import LeadOutcome, LeadOutcomeCreate, OutcomeChannel
    from outcomes.service import OutcomeService

    class FollowUpLLM(_StructuredLLM):
        def generate_object(self, **kwargs):
            if kwargs["task"] == "outreach_follow_up_generation":
                self.calls.append(kwargs)
                return kwargs["response_model"].model_validate({
                    "subject": "Following up",
                    "body": "Would it be helpful if I sent over a short example?",
                })
            return super().generate_object(**kwargs)

    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        llm = FollowUpLLM()
        workspace = "workspace:first"
        service = OutreachPackageService(session, workspace_id=workspace, llm=llm)
        request = OutreachGenerateRequest(outreach_input=OutreachGenerationInput(channels=["email", "sms"]))
        package = service.generate(result.id, request)
        initial = package.content.generated_outreach.channels
        assert initial.email.follow_up_body is None
        assert initial.sms.follow_up is None
        assert "follow_up" not in str(llm.calls[0]["response_model"].model_json_schema())

        OutcomeService(session, workspace_id=workspace).record(
            result.outreach_lead_id,
            LeadOutcomeCreate(
                channel=OutcomeChannel.EMAIL, outcome=LeadOutcome.MESSAGE_SENT,
                details={"subject": "Actual sent subject", "body": "This is the message we sent."},
            ),
        )
        followed_up = service.generate_follow_up(package.id, "email")
        channels = followed_up.content.generated_outreach.channels
        assert channels.email.body == initial.email.body
        assert channels.email.follow_up_subject == "Following up"
        assert channels.sms.follow_up is None
        assert llm.calls[-1]["context"]["previous_message"]["body"] == "This is the message we sent."
        assert llm.calls[-1]["context"]["was_sent"] is True
        assert service.generate_follow_up(package.id, "email").content.generated_outreach.channels == channels
        assert len(llm.calls) == 2
        regenerated = service.generate(result.id, request)
        assert regenerated.content.generated_outreach.channels.email.follow_up_body == channels.email.follow_up_body
        assert [call["task"] for call in llm.calls] == [
            "outreach_channel_generation", "outreach_follow_up_generation", "outreach_channel_generation",
        ]


def test_saving_context_does_not_generate_or_replace_existing_drafts() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        llm = _StructuredLLM()
        service = OutreachPackageService(
            session,
            workspace_id="workspace:first",
            llm=llm,
        )

        generated = service.generate(
            result.id,
            OutreachGenerateRequest(
                outreach_input=OutreachGenerationInput(channels=["instagram"])
            ),
        )
        original_message = generated.content.generated_outreach.channels.instagram.initial

        saved = service.save_context(
            result.id,
            OutreachGenerateRequest(
                outreach_input=OutreachGenerationInput(
                    channels=["email"],
                    review_notes="The website navigation hides the quote request page.",
                    personal_detail="Their project gallery shows careful preparation.",
                    concept_url="https://concept.example/new",
                    concept_features=["Project gallery", "Quote request"],
                )
            ),
        )

        assert len(llm.calls) == 1
        assert saved.content.outreach_input.personal_detail == (
            "Their project gallery shows careful preparation."
        )
        assert saved.content.outreach_input.review_notes == (
            "The website navigation hides the quote request page."
        )
        assert saved.content.outreach_input.concept_url == "https://concept.example/new"
        assert saved.content.generated_outreach.channels.instagram.initial == original_message


def test_workspace_shortlist_uses_the_shortlisted_result_id_for_duplicate_business() -> None:
    with _session_factory()() as session:
        unshortlisted = _seed_result(session, confirmed=True)
        unshortlisted_lead = session.get(LeadModel, unshortlisted.outreach_lead_id)
        unshortlisted_lead.shortlisted_at = None
        first_audience = session.get(TerritoryModel, unshortlisted.audience_id)
        now = utcnow()
        shortlisted_audience = TerritoryModel(
            id=new_id("territory"),
            workspace_id="workspace:first",
            product_id=first_audience.product_id,
            niche_id=first_audience.niche_id,
            market_key="north-york",
            city="North York",
            signal_keys=["website_quality_score"],
            label="Painters · North York",
            criteria_hash="duplicate-business-test",
        )
        session.add(shortlisted_audience)
        session.flush()
        shortlisted_audience.match_state = "ready"
        shortlisted_audience.match_result_count = 1
        shortlisted_audience.match_new_result_count = 1
        shortlisted_audience.match_deadline_at = now + timedelta(minutes=5)
        shortlisted_audience.match_completed_at = now
        shortlisted_lead = _lead_for_result(
            session,
            product_id=first_audience.product_id,
            territory_id=shortlisted_audience.id,
            business_id=unshortlisted.business_id,
            company_name="Lakeside Painting",
            shortlisted_at=now,
        )
        session.flush()
        shortlisted = AudienceResultModel(
            id=new_id("audience_result"),
            audience_id=shortlisted_audience.id,
            business_id=unshortlisted.business_id,
            rank_position=1,
            is_new=False,
            outreach_lead_id=shortlisted_lead.id,
            match_snapshot=unshortlisted.match_snapshot,
        )
        session.add(shortlisted)
        session.commit()

        page = WorkspaceLeadService(
            session,
            workspace_id="workspace:first",
        ).page(view="shortlisted")

        assert page.total == 1
        assert page.items[0].audience_result_id == shortlisted.id


def test_saved_structure_is_workspace_scoped_and_snapshotted_for_generation() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        templates = OutreachTemplateService(
            session,
            workspace_id="workspace:first",
        )
        saved = templates.create(
            OutreachTemplateCreate(
                name="Proof then question",
                structure="Greeting, verified proof, opportunity, then one question.",
                example="Hi Example Co — your 20 reviews stood out. I made this for you. Open to a look?",
            )
        )
        llm = _StructuredLLM()

        package = OutreachPackageService(
            session,
            workspace_id="workspace:first",
            llm=llm,
        ).generate(
            result.id,
            OutreachGenerateRequest(
                outreach_input=OutreachGenerationInput(
                    channels=["instagram"],
                    structure_template_id=saved.id,
                )
            ),
        )

        assert package.content.outreach_input.structure_template_id == saved.id
        assert package.content.outreach_input.message_structure == saved.structure
        assert package.content.outreach_input.example_message == saved.example
        assert llm.calls[0]["context"]["selected_message_structure"] == saved.structure
        assert llm.calls[0]["context"]["example_message"] == saved.example
        assert "Reproduce only its order, pacing, and rhetorical shape" in llm.calls[0]["system"]
        assert OutreachTemplateService(
            session,
            workspace_id="workspace:other",
        ).list() == []


def test_outreach_template_can_be_updated_cleared_and_deleted() -> None:
    with _session_factory()() as session:
        service = OutreachTemplateService(session, workspace_id="workspace:first")
        saved = service.create(
            OutreachTemplateCreate(
                name="Original",
                structure="Greeting, proof, opportunity, question.",
                example="An example message.",
            )
        )

        updated = service.update(
            saved.id,
            OutreachTemplateUpdate(name="Updated", example=None),
        )

        assert updated.name == "Updated"
        assert updated.example is None
        assert len(service.list()) == 1
        service.delete(saved.id)
        assert service.list() == []
        assert session.get(OutreachTemplateModel, saved.id) is None


def test_mark_sent_moves_shortlisted_result_to_contacted_once() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        service = OutreachPackageService(
            session,
            workspace_id="workspace:first",
            llm=_StructuredLLM(),
        )
        package = service.generate(
            result.id,
            OutreachGenerateRequest(
                outreach_input=OutreachGenerationInput(channels=["instagram"])
            ),
        )

        contacted = service.mark_sent(
            package.id,
            OutreachMarkSentRequest(channel="instagram"),
        )
        repeated = service.mark_sent(
            package.id,
            OutreachMarkSentRequest(channel="instagram"),
        )

        lead = session.get(LeadModel, result.outreach_lead_id)
        assert lead is not None
        assert lead.last_contacted_at is not None
        assert contacted.sent_channels["instagram"] == repeated.sent_channels["instagram"]
        events = session.scalars(select(LeadOutcomeModel)).all()
        assert sorted(event.outcome for event in events) == ["message_sent", "reminder"]
        sent = next(event for event in events if event.outcome == "message_sent")
        assert sent.channel == "instagram"
        assert sent.details["body"] == package.content.generated_outreach.channels.instagram.initial
        package_row = session.get(MessageModel, package.id)
        assert len((package_row.generation_context or {}).get("events") or []) == 1
        event = package_row.generation_context["events"][0]
        assert event["metadata"]["draft"]["initial"] == package.content.generated_outreach.channels.instagram.initial
        contacted_page = WorkspaceLeadService(
            session,
            workspace_id="workspace:first",
        ).page(view="contacted")
        assert contacted_page.total == 1
        assert contacted_page.items[0].audience_result_id == result.id


def test_demo_draft_uses_requesting_users_key_and_saves_private_preview(monkeypatch) -> None:
    calls = []

    def post(url, *, headers, timeout, json):
        calls.append((headers["x-api-key"], json["model"]))
        assert "Lakeside Painting" in json["messages"][0]["content"]
        assert "416-555-0101" in json["messages"][0]["content"]
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "content": [{
                "type": "tool_use",
                "name": "return_structured_output",
                "input": {
                    "body_html": '<header onload="bad()"><h1>Lakeside Painting</h1>'
                                 '<a href="https://example.test">Book</a><script>bad()</script></header>',
                    "styles_css": '.concept { padding: 2rem }',
                    "improvements": ["Clearer booking call to action"],
                },
            }],
        })

    monkeypatch.setattr("agents.llm.httpx.post", post)
    monkeypatch.setattr("demo_sites.connection.httpx.get", lambda *args, **kwargs: httpx.Response(200))
    settings = Settings(
        _env_file=None, anthropic_api_key="platform-key",
        anthropic_key_encryption_key=Fernet.generate_key().decode(),
    )
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        lead_id = result.outreach_lead_id
        session.add_all([
            UserModel(id="first", clerk_user_id="first"),
            UserModel(id="second", clerk_user_id="second"),
        ])
        session.commit()
        demos = LeadDemoService(session, settings, "workspace:first")

        assert demos.get(lead_id).generation_status == "idle"
        with pytest.raises(WorkflowBoundaryError, match="Connect your Anthropic API key"):
            demos.request_draft(lead_id, user_id="first")
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0

        first = AnthropicConnection(session, settings, "first")
        assert first.save(AnthropicConnectionInput(api_key="first-user-key")).connected
        assert AnthropicConnection(session, settings, "second").save(
            AnthropicConnectionInput(api_key="second-user-key"),
        ).connected
        credential = session.get(AnthropicConnectionModel, "first")
        assert credential.encrypted_api_key != "first-user-key"
        assert "first-user-key" not in first.read().model_dump_json()
        assert not calls

        assert demos.request_draft(lead_id, user_id="first").generation_status == "queued"
        assert demos.request_draft(lead_id, user_id="second").generation_status == "queued"
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 1
        queue = QueueRepository(session)
        job = queue.claim_next()
        assert job.type == JobType.DEMO_GENERATE.value
        assert "first-user-key" not in str(job.payload)
        generate_demo_draft(session, settings, job)
        generate_demo_draft(session, settings, job)
        queue.complete(job.id)

        draft = demos.get(lead_id)
        assert draft.generation_status == "idle"
        assert draft.status == "empty"
        assert draft.url is None and draft.slug is None
        assert draft.draft.improvements == ["Clearer booking call to action"]
        assert "<h1>Lakeside Painting</h1>" in draft.draft.html
        assert "bad()" not in draft.draft.html and "https://example.test" not in draft.draft.html
        assert "Content-Security-Policy" in draft.draft.html
        assert calls == [("first-user-key", "claude-sonnet-4-6")]
        with pytest.raises(NotFoundError):
            LeadDemoService(session, settings, "workspace:other").get(lead_id)
        with pytest.raises(WorkflowBoundaryError, match="Attach a hosted demo"):
            demos.approve(lead_id)

        # Approval of a separately hosted demo preserves the private draft.
        assert demos.attach(lead_id, DemoAttachment(url="https://example.com/demo")).status == "ready"
        assert demos.approve(lead_id).draft == draft.draft

        # Disconnecting invalidates the queued credential and prevents any fallback charge.
        assert demos.request_draft(lead_id, user_id="first").generation_status == "queued"
        first.disconnect()
        job = queue.claim_next()
        with pytest.raises(DemoGenerationError, match="connection changed"):
            generate_demo_draft(session, settings, job)
        assert len(calls) == 1


def test_anthropic_connection_rejects_invalid_key_without_replacing_previous_key(monkeypatch) -> None:
    settings = Settings(_env_file=None, anthropic_key_encryption_key=Fernet.generate_key().decode())
    with _session_factory()() as session:
        session.add(UserModel(id="first", clerk_user_id="first"))
        session.commit()
        connection = AnthropicConnection(session, settings, "first")
        monkeypatch.setattr("demo_sites.connection.httpx.get", lambda *args, **kwargs: httpx.Response(200))
        connection.save(AnthropicConnectionInput(api_key="valid-key"))
        previous = session.get(AnthropicConnectionModel, "first").revision
        monkeypatch.setattr("demo_sites.connection.httpx.get", lambda *args, **kwargs: httpx.Response(401))
        with pytest.raises(ValidationError, match="Anthropic rejected this API key"):
            connection.save(AnthropicConnectionInput(api_key="invalid-key"))
        assert session.get(AnthropicConnectionModel, "first").revision == previous
        assert connection.read().connected


def test_demo_drafts_are_tagged_after_generation_and_keep_other_channels() -> None:
    from demo_sites.attribution import TOUCH_TAG
    import re

    class DemoOutreachLLM(_StructuredLLM):
        def generate_object(self, **kwargs):
            original = super().generate_object(**kwargs).model_dump()
            for channel, field in (("instagram", "initial"), ("email", "body"), ("sms", "initial")):
                original["channels"][channel][field] = "Hi Lakeside Painting, I built a website concept: [DEMO_LINK]. Interested?"
            return kwargs["response_model"].model_validate(original)

    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        settings = Settings(_env_file=None, demo_workspace_id="workspace:first")
        demo = LeadDemoService(session, settings, "workspace:first")
        proof = "https://preview.tedtes.com/lakeside/"
        demo.attach(result.outreach_lead_id, DemoAttachment(url=f"{proof}?r=e", features=["Photo gallery"]))
        llm = DemoOutreachLLM()
        service = OutreachPackageService(session, workspace_id="workspace:first", llm=llm)

        # An attached URL and supplied features stay out of the prompt until approved.
        service.generate(result.id, OutreachGenerateRequest(outreach_input=OutreachGenerationInput(
            channels=["call"], concept_url=proof, concept_features=["Photo gallery"],
        )))
        assert llm.calls[-1]["context"]["outreach_input"]["concept_url"] is None
        assert llm.calls[-1]["context"]["outreach_input"]["concept_features"] == []

        demo.approve(result.outreach_lead_id)
        package = service.generate(result.id, OutreachGenerateRequest(outreach_input=OutreachGenerationInput(
            channels=["email", "sms"],
        )))
        drafts = package.content.generated_outreach.channels
        assert llm.calls[-1]["context"]["outreach_input"]["concept_url"] == "[DEMO_LINK]"
        assert llm.calls[-1]["context"]["outreach_input"]["concept_features"] == ["Photo gallery"]
        assert re.search(r"\?r=e_[A-Za-z0-9_-]{16}(?=\.|\s|$)", drafts.email.body)
        assert re.search(TOUCH_TAG, drafts.sms.initial)
        assert len(drafts.sms.initial) <= 160
        assert drafts.call is not None

        regenerated = service.generate(result.id, OutreachGenerateRequest(outreach_input=OutreachGenerationInput(
            channels=["instagram"],
        ))).content.generated_outreach.channels
        assert re.search(r"\?r=i_[A-Za-z0-9_-]{16}(?=\.|\s|$)", regenerated.instagram.initial)
        assert regenerated.sms == drafts.sms
        assert regenerated.email == drafts.email


def test_nightly_vetting_is_deduplicated_and_does_not_shortlist(monkeypatch) -> None:
    now = datetime(2026, 11, 30, 8, tzinfo=timezone.utc)
    monkeypatch.setattr("demo_sites.vetting.utcnow", lambda: now)
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        lead = session.get(LeadModel, result.outreach_lead_id)
        lead.shortlisted_at = None
        result.outreach_lead_id = None
        session.commit()
        settings = Settings(
            _env_file=None, demo_workspace_id="workspace:first",
            demo_vetting_audience_id=result.audience_id, demo_vetting_daily_limit=1,
        )
        enqueue_nightly_vetting(session, settings, now)
        enqueue_nightly_vetting(session, settings, now)
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 1
        queue = QueueRepository(session)
        job = queue.claim_next()
        vet_business(session, settings, _StructuredLLM(), job)
        queue.complete(job.id)
        review, = recent_reviews(session, result.audience_id)
        assert review.business_id == result.business_id
        assert review.recommendation == "insufficient_evidence"
        assert not result.outreach_lead_id
        assert not lead.shortlisted_at


def test_explicit_generation_requires_configured_llm_provider() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        service = OutreachPackageService(
            session,
            workspace_id="workspace:first",
        )

        with pytest.raises(ConfigurationError, match="real LLM provider is required"):
            service.generate(
                result.id,
                OutreachGenerateRequest(
                    outreach_input=OutreachGenerationInput(channels=["instagram"])
                ),
            )


def test_outreach_generation_retries_invalid_structured_response_once() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        llm = _StructuredLLM(invalid_call_first=True)
        service = OutreachPackageService(
            session,
            workspace_id="workspace:first",
            llm=llm,
        )

        package = service.generate(
            result.id,
            OutreachGenerateRequest(
                outreach_input=OutreachGenerationInput(channels=["call"])
            ),
        )

        assert len(llm.calls) == 2
        assert "previous structured response failed validation" in llm.calls[1]["system"]
        assert package.content.generated_outreach.channels.call is not None
        assert len(package.content.generated_outreach.channels.call.opener) <= 240


def test_outreach_package_handoff_snapshots_one_message() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        service = OutreachPackageService(session, workspace_id="workspace:first")
        package = service.generate(result.id)

        message = service.prepare_message(package.id)
        repeated = service.prepare_message(package.id)

        assert repeated.id == message.id
        assert message.audience_result_id == result.id
        assert message.subject == package.content.email.subject
        assert message.body == package.content.email.body
        assert message.status.value == "pending_approval"
        assert session.scalar(
            select(func.count()).select_from(MessageModel).where(
                MessageModel.channel == "outreach_package"
            )
        ) == 1
        assert session.scalar(
            select(func.count()).select_from(MessageModel).where(
                MessageModel.channel == "email"
            )
        ) == 1


def test_outreach_package_refreshes_when_evidence_snapshot_changes() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        service = OutreachPackageService(session, workspace_id="workspace:first")
        package = service.generate(result.id)
        original_fingerprint = package.content.evidence_fingerprint
        snapshot = dict(result.match_snapshot)
        raw = dict(snapshot["raw"])
        profile_match = dict(raw["profile_match"])
        matched = [dict(item) for item in profile_match["matched_signals"]]
        matched[0]["source_evidence_id"] = "business_evidence:new"
        profile_match["matched_signals"] = matched
        raw["profile_match"] = profile_match
        snapshot["raw"] = raw
        result.match_snapshot = snapshot
        session.commit()

        refreshed = service.find_for_result(result.id)

        assert refreshed is not None
        assert refreshed.content.evidence_fingerprint != original_fingerprint


def test_outreach_package_refreshes_older_template_copy() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        service = OutreachPackageService(session, workspace_id="workspace:first")
        package = service.generate(result.id)
        row = session.get(MessageModel, package.id)
        stale_content = dict(row.content)
        stale_content["message"] = {
            "body": (
                "Hi Lakeside Painting, I help residential painting contractors in "
                "scarborough on businesses in Toronto with websites."
            )
        }
        row.content = stale_content
        row.prompt_version = 1
        session.commit()

        refreshed = service.find_for_result(result.id)

        assert refreshed is not None
        assert "on businesses in" not in refreshed.content.message.body
        assert "website" in refreshed.content.message.body.lower()
        assert len(refreshed.content.message.body) <= 160
        assert row.prompt_version == 12


def test_outreach_package_preserves_edited_older_template_copy() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        service = OutreachPackageService(session, workspace_id="workspace:first")
        package = service.generate(result.id)
        row = session.get(MessageModel, package.id)
        custom_body = "Hi Lakeside Painting, I wrote this custom message and want to keep it."
        custom_content = dict(row.content)
        custom_content["message"] = {"body": custom_body}
        custom_content.pop("strategy", None)
        row.content = custom_content
        row.prompt_version = 1
        session.commit()

        preserved = service.find_for_result(result.id)

        assert preserved is not None
        assert preserved.content.message.body == custom_body
        assert preserved.content.strategy is not None
        assert preserved.content.call.branches
        assert session.get(MessageModel, package.id).prompt_version == 12


def test_outreach_package_uses_safe_fallback_for_shortlisted_business_without_verified_opportunity() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=False)
        service = OutreachPackageService(
            session,
            workspace_id="workspace:first",
        )

        package = service.generate(result.id)

        assert package.content.strategy.primary_signal_key == "shortlisted_interest"
        assert "website is outdated" not in package.content.message.body.lower()
        assert "losing customers" not in package.content.message.body.lower()


def test_outreach_package_uses_safe_fallback_when_claim_lacks_pitch_scope() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        snapshot = dict(result.match_snapshot)
        raw = dict(snapshot["raw"])
        profile_match = dict(raw["profile_match"])
        matched = [dict(item) for item in profile_match["matched_signals"]]
        matched[0]["pitch_eligible"] = False
        profile_match["matched_signals"] = matched
        raw["profile_match"] = profile_match
        snapshot["raw"] = raw
        result.match_snapshot = snapshot
        session.commit()

        package = OutreachPackageService(
            session,
            workspace_id="workspace:first",
        ).generate(result.id)

        assert package.content.strategy.primary_signal_key == "shortlisted_interest"


def test_outreach_package_uses_safe_fallback_for_unsupported_service_signal_pair() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        audience = session.get(TerritoryModel, result.audience_id)
        audience.service_keys = ["website_modernization"]
        snapshot = dict(result.match_snapshot)
        raw = dict(snapshot["raw"])
        raw["profile_match"] = {
            "confirmed_signal_count": 1,
            "matched_signals": [
                {
                    "signal_key": "google_review_count",
                    "value": 5,
                    "confidence": "confirmed",
                    "pitch_eligible": True,
                }
            ],
        }
        snapshot["raw"] = raw
        result.match_snapshot = snapshot
        session.commit()

        package = OutreachPackageService(
            session,
            workspace_id="workspace:first",
        ).generate(result.id)

        assert package.content.strategy.primary_signal_key == "shortlisted_interest"


def test_outreach_package_ignores_possible_evidence_when_confirmed_exists() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=True)
        snapshot = dict(result.match_snapshot)
        raw = dict(snapshot["raw"])
        profile_match = dict(raw["profile_match"])
        profile_match["matched_signals"] = [
            {
                "signal_key": "website_status",
                "fact_key": "website_status",
                "value": "not_listed",
                "confidence": "possible",
            },
            {
                "signal_key": "website_quality_score",
                "fact_key": "website_quality_score",
                "value": 42,
                "confidence": "confirmed",
                "pitch_eligible": True,
            },
        ]
        raw["profile_match"] = profile_match
        snapshot["raw"] = raw
        result.match_snapshot = snapshot
        session.commit()
        service = OutreachPackageService(
            session,
            workspace_id="workspace:first",
        )

        package = service.generate(result.id)

        assert package.content.observation == "The latest website quality score was 42."


def test_outreach_package_uses_safe_fallback_for_unconfirmed_website_observation() -> None:
    with _session_factory()() as session:
        result = _seed_result(session, confirmed=False)
        snapshot = dict(result.match_snapshot)
        raw = dict(snapshot["raw"])
        raw["profile_match"] = {
            "confirmed_signal_count": 0,
            "matched_signals": [
                {
                    "signal_key": "website_status",
                    "fact_key": "website_status",
                    "value": "not_listed",
                    "confidence": "possible",
                }
            ],
        }
        snapshot["raw"] = raw
        result.match_snapshot = snapshot
        session.commit()
        service = OutreachPackageService(
            session,
            workspace_id="workspace:first",
        )

        package = service.generate(result.id)

        assert package.content.strategy.primary_signal_key == "shortlisted_interest"


def _session_factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed_result(session, *, confirmed: bool) -> AudienceResultModel:
    now = utcnow()
    product = ProductModel(
        id=new_id("product"),
        workspace_id="workspace:first",
        product_name="Conversion Studio",
        target_customer="Local service businesses",
        target_geography="Toronto",
        qualification_criteria=[],
        preferred_discovery_sources=[],
        constraints=[],
        ideal_customer_signals=[],
        exclusions=[],
        offer_summary="Online booking and conversion improvements for local contractors.",
        outreach_objective="Ask whether a short example would be useful.",
    )
    niche = NicheModel(
        id=new_id("niche"),
        slug="painters",
        label="Painters",
        category="Home services",
        active=True,
        signal_vocabulary=[],
    )
    business = BusinessModel(
        id=new_id("business"),
        display_name="Lakeside Painting",
        normalized_name="lakeside painting",
        website_url="https://example.com",
        domain="example.com",
        phone="416-555-0101",
        geography="Toronto",
        category_key="painters",
        market_key="toronto",
        first_seen_at=now,
        last_seen_at=now,
    )
    session.add_all([product, niche, business])
    session.flush()
    audience = TerritoryModel(
        id=new_id("territory"),
        workspace_id="workspace:first",
        product_id=product.id,
        niche_id=niche.id,
        market_key="toronto",
        city="Toronto",
        signal_keys=["website_quality_score"] if confirmed else [],
        label="Painters · Toronto",
        criteria_hash="test",
    )
    session.add(audience)
    session.flush()
    audience.match_state = "ready"
    audience.match_requested_count = 25
    audience.match_result_count = 1
    audience.match_new_result_count = 1
    audience.match_deadline_at = now + timedelta(minutes=5)
    audience.match_completed_at = now
    matched = [
        {
            "signal_key": "website_quality_score",
            "fact_key": "website_quality_score",
            "value": 42,
            "confidence": "confirmed",
            "pitch_eligible": True,
        }
    ] if confirmed else []
    result = AudienceResultModel(
        id=new_id("audience_result"),
        audience_id=audience.id,
        business_id=business.id,
        rank_position=1,
        is_new=True,
        match_snapshot={
            "title": business.display_name,
            "url": business.website_url,
            "contact_email": "owner@example.com",
            "raw": {
                "contact_url": "https://example.com/contact",
                "profile_match": {
                    "confirmed_signal_count": 1 if confirmed else 0,
                    "matched_signals": matched,
                },
            },
        },
    )
    lead = _lead_for_result(
        session,
        product_id=product.id,
        territory_id=audience.id,
        business_id=business.id,
        company_name=business.display_name,
        shortlisted_at=now,
    )
    result.outreach_lead_id = lead.id
    session.add(result)
    session.commit()
    return result


def _lead_for_result(
    session,
    *,
    product_id: str,
    territory_id: str,
    business_id: str,
    company_name: str,
    shortlisted_at,
) -> LeadModel:
    lead = LeadModel(
        id=new_id("lead"),
        campaign_id=None,
        territory_id=territory_id,
        product_id=product_id,
        business_id=business_id,
        contact_id=None,
        company_name=company_name,
        website_url="https://example.com",
        contact_email="owner@example.com",
        geography="Toronto",
        description=None,
        source="audience_result",
        status="qualified",
        review_status="unreviewed",
        shortlisted_at=shortlisted_at,
        raw_sources=[],
    )
    session.add(lead)
    return lead
