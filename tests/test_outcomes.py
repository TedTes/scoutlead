from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from campaigns.repository import CampaignRepository
from campaigns.schemas import CampaignCreate, LeadSeedInput
from db.models import (
    BusinessModel,
    ContactModel,
    LeadOutcomeModel,
    MessageModel,
    NicheModel,
)
from db.session import create_database
from leads.repository import LeadRepository
from leads.routes import update_lead
from leads.workspace import WorkspaceLeadService
from leads.schemas import LeadUpdate
from outcomes.follow_ups import OUTREACH_ZONE
from outcomes.policy import is_positive_outcome
from outcomes.schemas import (
    FollowUpAction,
    LeadOutcome,
    LeadOutcomeCreate,
    OutcomeChannel,
    OutcomeSource,
)
from outcomes.service import OutcomeService
from outcomes.maintenance import run_outcome_maintenance
from products.repository import ProductRepository
from products.schemas import ProductCreate, QualificationCriterion
from shared.errors import NotFoundError
from shared.utils import new_id, utcnow
from territories.schemas import TerritoryCreate
from territories.service import TerritoryService


def test_outcome_records_territory_dimensions_and_latest_value() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        lead, territory = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(
            session,
            workspace_id="workspace:first",
            recorded_by="user:first",
        )

        outcome = service.record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.REPLIED_POSITIVE,
                channel=OutcomeChannel.EMAIL,
                note="Interested in a meeting.",
            ),
        )

        session.refresh(lead)
        assert outcome.territory_id == territory.id
        assert outcome.niche_id == territory.niche_id
        assert outcome.market_key == "toronto"
        assert outcome.recorded_by == "user:first"
        assert lead.latest_outcome == LeadOutcome.REPLIED_POSITIVE.value
        assert is_positive_outcome(lead.latest_outcome) is True


def test_backdated_outcome_does_not_replace_newer_latest_outcome() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        now = utcnow()
        service.record(
            lead.id,
            LeadOutcomeCreate(outcome=LeadOutcome.WON, occurred_at=now),
        )
        service.record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.CONTACTED,
                occurred_at=now - timedelta(days=2),
            ),
        )

        session.refresh(lead)
        assert lead.latest_outcome == LeadOutcome.WON.value
        assert len(service.list_for_lead(lead.id)) == 2


def test_data_quality_outcomes_update_canonical_data_but_not_fit_outcomes() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        contact = session.get(ContactModel, lead.contact_id)
        business = session.get(BusinessModel, lead.business_id)

        service.record(lead.id, LeadOutcomeCreate(outcome=LeadOutcome.NOT_A_FIT))
        assert contact.verification_status == "unverified"
        assert business.status == "active"

        service.record(lead.id, LeadOutcomeCreate(outcome=LeadOutcome.WRONG_CONTACT))
        session.refresh(contact)
        assert contact.verification_status == "invalid"

        service.record(lead.id, LeadOutcomeCreate(outcome=LeadOutcome.BUSINESS_CLOSED))
        session.refresh(business)
        assert business.status == "closed"


def test_dismissing_lead_records_not_fit_outcome_once() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        auth = SimpleNamespace(
            workspace_id="workspace:first",
            user_id="user:first",
        )

        update_lead(
            lead.id,
            LeadUpdate(review_status="not_fit", review_note="Wrong segment"),
            session,
            auth,
        )
        update_lead(
            lead.id,
            LeadUpdate(review_status="not_fit"),
            session,
            auth,
        )

        outcomes = session.query(LeadOutcomeModel).all()
        assert len(outcomes) == 1
        assert outcomes[0].outcome == LeadOutcome.NOT_A_FIT.value
        assert outcomes[0].note == "Wrong segment"
        assert outcomes[0].recorded_by == "user:first"


def test_outcomes_are_workspace_scoped() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        OutcomeService(session, workspace_id="workspace:first").record(
            lead.id,
            LeadOutcomeCreate(outcome=LeadOutcome.CONTACTED),
        )

        with pytest.raises(NotFoundError):
            OutcomeService(session, workspace_id="workspace:other").list_for_lead(lead.id)


def test_contact_log_preserves_follow_up_without_moving_lead_to_contacted() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        follow_up_at = utcnow() + timedelta(days=1)

        outcome = service.record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.NO_ANSWER,
                channel=OutcomeChannel.PHONE,
                note="No pickup. Try again tomorrow.",
                follow_up_at=follow_up_at,
            ),
        )

        session.refresh(lead)
        assert lead.last_contacted_at is None
        assert lead.latest_outcome == LeadOutcome.NO_ANSWER.value
        assert outcome.note == "No pickup. Try again tomorrow."
        assert outcome.follow_up_at == follow_up_at.replace(tzinfo=None)
        assert service.list_for_lead(lead.id) == [outcome]


def test_no_reply_waits_for_cadence_and_last_call(monkeypatch) -> None:
    with _session_factory()() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        now = utcnow()
        first = now - timedelta(days=30)
        monkeypatch.setattr("outcomes.service.utcnow", lambda: first)
        outcome = service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.MESSAGE_SENT, channel=OutcomeChannel.EMAIL,
            mark_contacted=True, occurred_at=first, event_key="manual:sent",
            details={"subject": "Concept preview", "body": "Exact message text"},
        ))
        assert service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.MESSAGE_SENT, channel=OutcomeChannel.EMAIL,
            mark_contacted=True, event_key="manual:sent",
        )).id == outcome.id
        assert service.record_due_no_responses(days=14, now=now) == 0
        summary = service.summary(lead.id)
        assert summary["stage"] == "awaiting_reply"
        assert summary["reminder"]["step"] == 0
        assert summary["timeline"][-1]["details"]["body"] == "Exact message text"
        for step in range(3):
            reminder = summary["reminder"]
            if step == 0:
                summary = service.change_follow_up(lead.id, FollowUpAction(
                    action="snooze", reminder_id=reminder["id"],
                    date=(first + timedelta(days=4)).astimezone(OUTREACH_ZONE).date(),
                ))
                assert summary["reminder"]["id"] == reminder["id"]
            summary = service.change_follow_up(lead.id, FollowUpAction(action="done", reminder_id=reminder["id"]))
            if suggestion := summary["suggestion"]:
                summary = service.change_follow_up(lead.id, FollowUpAction(
                    action="schedule", date=suggestion["date"], channel=suggestion["channel"],
                ))
        call_time = now - timedelta(days=2)
        service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.NO_ANSWER, channel=OutcomeChannel.PHONE, occurred_at=call_time,
        ))
        assert service.record_due_no_responses(days=14, now=now) == 0
        assert service.record_due_no_responses(days=14, now=now + timedelta(days=13)) == 1
        assert service.list_for_lead(lead.id)[0].channel == OutcomeChannel.PHONE
        assert service.summary(lead.id)["stage"] == "no_reply"
        assert service.record_due_no_responses(days=14, now=now + timedelta(days=13)) == 0


def test_logging_and_backfill_keep_existing_workflow() -> None:
    with _session_factory()() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        now = utcnow()
        service.record(lead.id, LeadOutcomeCreate(outcome=LeadOutcome.NO_ANSWER, channel=OutcomeChannel.PHONE))
        assert lead.last_contacted_at is None
        service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.MESSAGE_SENT, channel=OutcomeChannel.EMAIL,
            mark_contacted=True, backfill=True, occurred_at=now - timedelta(days=30),
        ))
        assert lead.last_contacted_at is not None
        assert lead.next_follow_up_at is None
        lead.follow_up = {"id": "done", "step": 2, "status": "done", "channel": "email"}
        lead.outreach_stage = "awaiting_reply"
        session.commit()
        assert service.record_due_no_responses(days=14, now=now) == 0
        assert service.record_due_no_responses(days=14, now=now + timedelta(days=15)) == 1


def test_reply_pauses_reminder_and_activity_does_not_change_stage() -> None:
    with _session_factory()() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.MESSAGE_SENT, channel=OutcomeChannel.EMAIL, mark_contacted=True,
        ))
        for value in (LeadOutcome.DEMO_VISIT, LeadOutcome.AUTO_REPLY):
            service.record(lead.id, LeadOutcomeCreate(outcome=value))
        assert lead.outreach_stage == "awaiting_reply"
        assert lead.next_follow_up_at
        service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.REPLIED, source=OutcomeSource.REPLY_SYNC, channel=OutcomeChannel.EMAIL,
        ))
        assert lead.outreach_stage == "replied"
        assert lead.next_follow_up_at is None
        assert lead.follow_up["status"] == "paused"


def test_outcomes_remain_the_source_data_without_a_derived_model_table() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        lead, territory = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")

        for index in range(10):
            service.record(
                lead.id,
                LeadOutcomeCreate(
                    outcome=(
                        LeadOutcome.NO_ANSWER
                        if index == 0
                        else LeadOutcome.REACHED
                    ),
                    occurred_at=utcnow() + timedelta(seconds=index),
                ),
            )

        rows = session.query(LeadOutcomeModel).all()
        assert len(rows) == 10
        assert {row.niche_id for row in rows} == {territory.niche_id}


def test_daily_maintenance_preserves_contacted_leads_without_touch_history() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        OutcomeService(session, workspace_id="workspace:first").record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.CONTACTED,
                occurred_at=utcnow() - timedelta(days=15),
            ),
        )

        run_outcome_maintenance(session, no_response_days=14)

        session.refresh(lead)
        assert lead.latest_outcome == LeadOutcome.CONTACTED.value
        assert len(session.query(LeadOutcomeModel).all()) == 1


def test_contacted_lead_without_logged_touch_shows_details_missing() -> None:
    with _session_factory()() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        service.record(lead.id, LeadOutcomeCreate(outcome=LeadOutcome.CONTACTED))

        assert service.summary(lead.id)["stage"] == "details_missing"
        workspace = WorkspaceLeadService(session, workspace_id="workspace:first")
        page = workspace.page(view="contacted")
        assert [item.outreach_stage for item in page.items] == ["details_missing"]
        assert workspace.page(view="contacted", outreach_stage="awaiting_reply").total == 0
        assert workspace.page(view="contacted", outreach_stage="details_missing").total == 1

        service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.MESSAGE_SENT, channel=OutcomeChannel.EMAIL,
            backfill=True, occurred_at=utcnow() - timedelta(days=3),
        ))
        assert service.summary(lead.id)["stage"] == "awaiting_reply"
        page = WorkspaceLeadService(session, workspace_id="workspace:first").page(view="contacted")
        assert [item.outreach_stage for item in page.items] == ["awaiting_reply"]


def test_unanswered_calls_do_not_count_as_awaiting_reply() -> None:
    with _session_factory()() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        service.record(lead.id, LeadOutcomeCreate(outcome=LeadOutcome.NO_ANSWER, channel=OutcomeChannel.PHONE))
        # Leads migrated with a pending call reminder were stored as awaiting reply.
        lead.last_contacted_at = utcnow()
        lead.outreach_stage = "awaiting_reply"
        session.commit()

        assert service.summary(lead.id)["stage"] == "not_reached"
        page = WorkspaceLeadService(session, workspace_id="workspace:first").page(view="contacted")
        assert [item.outreach_stage for item in page.items] == ["not_reached"]

        service.record(lead.id, LeadOutcomeCreate(outcome=LeadOutcome.VOICEMAIL, channel=OutcomeChannel.PHONE))
        assert service.summary(lead.id)["stage"] == "awaiting_reply"


def test_closed_stages_are_shown_without_a_logged_touch() -> None:
    with _session_factory()() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        service.record(lead.id, LeadOutcomeCreate(outcome=LeadOutcome.CONTACTED))
        service.record(lead.id, LeadOutcomeCreate(outcome=LeadOutcome.WON))
        assert service.summary(lead.id)["stage"] == "won"


def test_contacted_history_shows_saved_channel_snapshots_without_unsent_draft_or_duplicates() -> None:
    with _session_factory()() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        service = OutcomeService(session, workspace_id="workspace:first")
        now = utcnow()
        package_id = "legacy_outreach_package"
        service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.CONTACTED, channel=OutcomeChannel.PHONE,
            note="Marked sms outreach sent.", occurred_at=now,
        ))
        service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.MESSAGE_SENT, channel=OutcomeChannel.INSTAGRAM,
            details={"body": "Logged Instagram message"}, occurred_at=now,
            event_key=f"package:{package_id}:instagram",
        ))
        session.add(MessageModel(
            id=package_id, lead_id=lead.id, product_id=lead.product_id, campaign_id=lead.campaign_id,
            channel="outreach_package", status="sent", sent_at=now, personalization_notes=[],
            body="Later draft", approach_tag="legacy",
            generation_context={"events": [
                {"id": "old_text", "event_type": "message_sent", "channel": "sms",
                 "created_at": now.isoformat(), "metadata": {"draft": {"initial": "Exact text previously sent"}}},
                {"id": "recorded_dm", "event_type": "message_sent", "channel": "instagram",
                 "created_at": now.isoformat(), "metadata": {"draft": {"initial": "Logged Instagram message"}}},
                {"id": "draft_email", "event_type": "message_drafted", "channel": "email",
                 "created_at": now.isoformat(), "metadata": {"draft": {"body": "Unsent email draft"}}},
            ]},
        ))
        session.commit()
        timeline = service.summary(lead.id)["timeline"]
        assert sorted((item["channel"], item["details"]["body"]) for item in timeline) == [
            ("instagram", "Logged Instagram message"), ("text", "Exact text previously sent"),
        ]


def _session_factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _territory_lead(session, *, workspace_id: str):
    product = ProductRepository(session, workspace_id=workspace_id).create(
        ProductCreate(
            product_name="Contractor Coverage",
            offer_summary="Commercial insurance for contractors.",
            target_customer="HVAC contractors",
            target_geography="Toronto",
            qualification_criteria=[QualificationCriterion(label="HVAC business")],
        )
    )
    niche = NicheModel(
        id=new_id("niche"),
        slug="home_service_hvac",
        label="HVAC contractors",
        category="HVAC",
        default_query="HVAC contractors",
        active=True,
    )
    session.add(niche)
    session.commit()
    territory = TerritoryService(session, workspace_id=workspace_id).create(
        TerritoryCreate(
            product_id=product.id,
            niche_id=niche.id,
            niche_slug=niche.slug,
            niche_label=niche.label,
            market_key="Toronto",
            confirmed=True,
        )
    )
    campaign = CampaignRepository(session, workspace_id=workspace_id).create(
        CampaignCreate(
            product_id=product.id,
            territory_id=territory.id,
            name="HVAC Toronto",
            max_leads=25,
        )
    )
    lead = LeadRepository(session, workspace_id=workspace_id).create_from_seed(
        campaign.id,
        product.id,
        LeadSeedInput(
            company_name="Example HVAC",
            website_url="https://example-hvac.test",
            contact_email="owner@example-hvac.test",
            geography="Toronto",
            description="Independent HVAC contractor",
        ),
    )
    return lead, territory


def test_gmail_sync_reconciles_existing_sent_message_before_matching_replies() -> None:
    from email_connections import gmail_sync

    with _session_factory()() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        lead.shortlisted_at = utcnow()
        session.commit()
        service = OutcomeService(session, workspace_id="workspace:first")
        sent_at = utcnow()
        original = service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.CONTACTED, channel=OutcomeChannel.EMAIL,
            source=OutcomeSource.EMAIL_SEND, occurred_at=sent_at,
            event_key="message:example", details={"provider_message_id": "gmail:sent-id"},
        ))
        mailbox = {"workspace": "workspace:first", "email": "me@example.test"}
        pending = {}
        sent = {
            "id": "sent-id", "thread_id": "thread-1", "occurred_at": sent_at,
            "sender": "me@example.test", "recipients": [lead.contact_email],
            "subject": "Concept preview", "body": "A concept for your website",
            "demo_url": None, "touch_token": None, "sent": True, "automatic": False, "bounce": False,
        }
        assert gmail_sync._apply(session, mailbox, sent, pending)
        assert gmail_sync._apply(session, mailbox, sent, pending)
        automatic = {**sent, "id": "automatic-id", "sender": lead.contact_email,
                     "sent": False, "automatic": True, "occurred_at": sent_at + timedelta(minutes=1)}
        assert gmail_sync._apply(session, mailbox, automatic, pending)
        assert lead.outreach_stage == "awaiting_reply"
        replied = {**automatic, "id": "reply-id", "automatic": False, "occurred_at": sent_at + timedelta(minutes=2)}
        assert gmail_sync._apply(session, mailbox, replied, pending)
        session.commit()
        assert original.details["thread_id"] == "thread-1"
        assert original.details["subject"] == "Concept preview"
        assert lead.outreach_stage == "replied"
        assert lead.next_follow_up_at is None
        assert sorted(event.outcome for event in service.list_for_lead(lead.id)) == [
            "auto_reply", "contacted", "reminder", "replied",
        ]


def test_demo_visits_attach_to_exact_touch_and_deduplicate_repeated_reads(monkeypatch) -> None:
    from demo_sites import visit_sync
    from demo_sites.attribution import touch_token, tracked_demo_link

    with _session_factory()() as session:
        lead, _ = _territory_lead(session, workspace_id="workspace:first")
        lead.demo = {"url": "https://preview.example/demo/", "slug": "demo"}
        lead.shortlisted_at = utcnow()
        session.commit()
        link = tracked_demo_link(lead.demo["url"], "email")
        token = touch_token(link)
        assert token and len(token) == 18
        service = OutcomeService(session, workspace_id="workspace:first")
        service.record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.MESSAGE_SENT, channel=OutcomeChannel.EMAIL, mark_contacted=True,
            details={"demo_url": link},
        ))
        started_at = int(utcnow().timestamp() * 1000)
        rows = [
            {"id": "visit-1", "started_at": started_at, "last_at": started_at, "src": token, "seconds": 15, "burst": 1},
            {"id": "visit-2", "started_at": started_at, "last_at": started_at, "src": None, "seconds": 0, "burst": 4},
        ]
        monkeypatch.setattr(visit_sync.DemoCloudflare, "visits", lambda *args, **kwargs: rows)
        settings = SimpleNamespace(demo_workspace_id="workspace:first", demo_cloudflare_account_id="account")
        visit_sync.sync_demo_visits(session, settings, lead.id)
        rows[0]["seconds"] = 40
        visit_sync.sync_demo_visits(session, settings, lead.id)
        visits = [event for event in service.list_for_lead(lead.id) if event.outcome == "demo_visit"]
        assert len(visits) == 2
        assert next(event for event in visits if event.channel == "email").details == {
            "touch_token": token, "visit_class": "tagged", "duration_seconds": 40,
        }
        assert next(event for event in visits if event.channel == "other").details["visit_class"] == "likely_automated"
        assert lead.outreach_stage == "awaiting_reply"


def test_ambiguous_gmail_recipient_is_left_for_the_user_to_link() -> None:
    from email_connections import gmail_sync

    with _session_factory()() as session:
        first, _ = _territory_lead(session, workspace_id="workspace:first")
        second = LeadRepository(session, workspace_id="workspace:first").create_from_seed(
            first.campaign_id, first.product_id,
            LeadSeedInput(company_name="Another HVAC company", website_url="https://other-hvac.test",
                          contact_email="another@example.test", geography="Toronto",
                          description="HVAC contractors"),
        )
        first.shortlisted_at = second.shortlisted_at = utcnow()
        second.contact_email = first.contact_email
        session.commit()
        now = utcnow()
        message = {
            "id": "ambiguous", "thread_id": "thread-1", "occurred_at": now,
            "sender": "me@example.test", "recipients": [first.contact_email],
            "subject": "Preview", "body": "Private body", "demo_url": None, "touch_token": None,
            "sent": True, "automatic": False, "bounce": False,
        }
        pending = {}
        assert not gmail_sync._apply(session, {"workspace": "workspace:first", "email": "me@example.test"},
                                     message, pending)
        assert {row["id"] for row in pending["ambiguous"]["leads"]} == {first.id, second.id}
        assert "body" not in pending["ambiguous"]
        assert first.last_contacted_at is None and second.last_contacted_at is None
        assert session.query(LeadOutcomeModel).count() == 0


def test_gmail_bounce_preserves_actual_failed_recipient_and_message_reference() -> None:
    from base64 import urlsafe_b64encode
    from email_connections.gmail_sync import _read

    def coded(value: str) -> dict[str, str]:
        return {"data": urlsafe_b64encode(value.encode()).decode()}
    result = _read({
        "id": "dsn", "threadId": "another-thread", "internalDate": 1796480700000,
        "payload": {
            "headers": [{"name": "From", "value": "Mailer Daemon <mailer-daemon@example.test>"}],
            "mimeType": "multipart/report",
            "parts": [
                {"mimeType": "message/delivery-status", "body": coded("Final-Recipient: rfc822; sales@example.test\nAction: failed")},
                {"mimeType": "text/rfc822-headers", "body": coded("Message-ID: <outreach@example.test>")},
            ],
        },
    })
    assert result["bounce"] is True
    assert result["bounced_recipient"] == "sales@example.test"
    assert result["references"] == ["<outreach@example.test>"]
