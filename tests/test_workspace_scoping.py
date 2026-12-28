from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import pytest

from campaigns.repository import CampaignRepository
from campaigns.schemas import CampaignCreate
from db.session import create_database
from leads.repository import LeadRepository
from leads.workspace import WorkspaceLeadService
from messages.repository import MessageRepository
from messages.schemas import OutreachDraft
from products.repository import ProductRepository
from products.schemas import ProductCreate, ProductUpdate, QualificationCriterion
from shared.errors import NotFoundError
from shared.utils import utcnow


def test_products_are_scoped_by_workspace_and_can_share_source_fingerprints() -> None:
    session_factory = _session_factory()

    with session_factory() as session:
        first = ProductRepository(session, workspace_id="user:first").create(
            _product("QuoteVan", "source:quotevan")
        )
        second = ProductRepository(session, workspace_id="user:second").create(
            _product("QuoteVan", "source:quotevan")
        )

        assert [product.id for product in ProductRepository(session, workspace_id="user:first").list()] == [
            first.id
        ]
        assert [product.id for product in ProductRepository(session, workspace_id="user:second").list()] == [
            second.id
        ]
        with pytest.raises(NotFoundError):
            ProductRepository(session, workspace_id="user:first").get(second.id)


def test_duplicate_preserves_product_choices_and_archive_preserves_records() -> None:
    with _session_factory()() as session:
        products = ProductRepository(session, workspace_id="user:first")
        product = products.create(_product("QuoteVan", "source:quotevan"))
        products.update(product.id, ProductUpdate.model_validate({
            "integration_preferences": {"gmail_drafts": False},
            "webhook_url": "https://crm.example.com/webhook",
            "webhook_enabled": True,
        }))
        duplicate = products.duplicate(product.id, "QuoteVan copy")
        assert duplicate.id != product.id
        assert duplicate.qualification_criteria == product.qualification_criteria
        assert duplicate.integration_preferences["gmail_drafts"] is False
        assert duplicate.source_fingerprint is None
        assert duplicate.webhook_url is None and not duplicate.webhook_enabled
        assert products.archive(product.id).archived_at
        assert products.get(product.id).product_name == "QuoteVan"
        assert duplicate.archived_at is None
        with pytest.raises(NotFoundError):
            ProductRepository(session, workspace_id="user:other").archive(product.id)


def test_product_switcher_scopes_businesses_before_deduplication() -> None:
    with _session_factory()() as session:
        workspace = "user:first"
        products = ProductRepository(session, workspace_id=workspace)
        first = products.create(_product("QuoteVan", "source:quotevan"))
        second = products.create(_product("LeadDesk", "source:leaddesk"))
        campaigns = CampaignRepository(session, workspace_id=workspace)
        leads = LeadRepository(session, workspace_id=workspace)

        first_lead, second_lead = [
            leads.create_from_search_result(
                campaigns.create(CampaignCreate(product_id=product.id, name=product.product_name, max_leads=5)).id,
                product.id,
                {"title": "Painter Co", "url": "https://painter.example", "source": "seed"},
            )
            for product in (first, second)
        ]
        second_lead.business_id = first_lead.business_id
        first_lead.last_contacted_at = utcnow()
        second_lead.shortlisted_at = utcnow()
        session.commit()

        service = WorkspaceLeadService(session, workspace_id=workspace)
        first_page = service.page(view="contacted", product_id=first.id)
        second_page = service.page(view="shortlisted", product_id=second.id)
        assert [item.id for item in first_page.items] == [first_lead.id]
        assert [item.id for item in second_page.items] == [second_lead.id]
        assert first_page.counts.shortlisted == second_page.counts.contacted == 0
        assert WorkspaceLeadService(session, workspace_id="user:other").page(
            view="shortlisted", product_id=second.id,
        ).total == 0
        products.archive(first.id)
        assert service.page(view="contacted").total == 0
        assert service.page(view="contacted", product_id=first.id).total == 1
        assert service.page(view="shortlisted").total == 1


def test_campaign_lead_and_message_reads_are_scoped_by_product_workspace() -> None:
    session_factory = _session_factory()

    with session_factory() as session:
        product = ProductRepository(session, workspace_id="user:first").create(
            _product("QuoteVan", "source:quotevan")
        )
        campaign = CampaignRepository(session, workspace_id="user:first").create(
            CampaignCreate(product_id=product.id, name="Toronto painters", max_leads=5)
        )
        lead = LeadRepository(session, workspace_id="user:first").create_from_search_result(
            campaign.id,
            product.id,
            {
                "title": "Painter Co",
                "url": "https://painter.example",
                "description": "Residential painting contractor",
                "source": "seed",
            },
        )
        message = MessageRepository(session, workspace_id="user:first").create_draft(
            campaign.id,
            product.id,
            lead.id,
            OutreachDraft(
                subject="Quick question",
                body="Hi, open to a quick question?",
                personalization_notes=[],
                approach_tag="test",
            ),
        )

        other_campaigns = CampaignRepository(session, workspace_id="user:second")
        other_leads = LeadRepository(session, workspace_id="user:second")
        other_messages = MessageRepository(session, workspace_id="user:second")

        with pytest.raises(NotFoundError):
            other_campaigns.get(campaign.id)
        with pytest.raises(NotFoundError):
            other_leads.get(lead.id)
        with pytest.raises(NotFoundError):
            other_messages.get(message.id)


def test_minimal_offer_can_be_created_without_founder_validation_fields() -> None:
    session_factory = _session_factory()

    with session_factory() as session:
        offer = ProductRepository(session, workspace_id="user:first").create(
            ProductCreate(
                product_name="Contractor Coverage",
                offer_summary="Commercial insurance for independent home-service contractors.",
                target_customer="Independent HVAC contractors",
                target_geography="Toronto/GTA",
                qualification_criteria=[
                    QualificationCriterion(
                        label="Operates an HVAC service business",
                        required=True,
                        evidence_required=True,
                    )
                ],
                ideal_customer_signals=["service fleet", "commercial projects"],
                exclusions=["directories", "equipment suppliers"],
            )
        )

        assert offer.offer_summary.startswith("Commercial insurance")
        assert offer.problem_being_solved is None
        assert offer.validation_goal is None
        assert offer.ideal_customer_signals == ["service fleet", "commercial projects"]


def _session_factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _product(name: str, source_fingerprint: str) -> ProductCreate:
    return ProductCreate(
        product_name=name,
        product_description="Quote software for residential service contractors.",
        target_customer="Residential painting contractors",
        problem_being_solved="Quoting takes too long after an in-person estimate.",
        value_proposition="Create and send quote-ready service pages faster.",
        target_geography="Toronto, Ontario, Canada",
        validation_goal="Find contractors to interview.",
        qualification_criteria=[
            QualificationCriterion(
                label="Residential painting",
                description="Business serves residential painting customers.",
                weight=2,
                required=True,
            )
        ],
        preferred_discovery_sources=[],
        outreach_objective="Ask for feedback on quoting workflow.",
        constraints=["Human approval required before sending."],
        source_fingerprint=source_fingerprint,
    )
