import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from db.models import BusinessAttributeModel, LeadModel, MessageModel, RunPipelineEventModel, SourceItemModel
from db.places_write_policy import ScoutLeadSession
from db.session import create_database
from leads.repository import LeadRepository
from leads.schemas import LeadRead, LeadResearch
from messages.repository import MessageRepository
from messages.schemas import OutreachDraft
from shared.utils import utcnow
from source_providers.places_retirement import BUSINESS_DETAILS_UNAVAILABLE, existing_place_id


@pytest.mark.parametrize("row", [
    lambda: SourceItemModel(provider_id="google_places", raw_payload={"rating": 4.8}),
    lambda: BusinessAttributeModel(attribute_key="phone", source_provider="google_places_seed"),
    lambda: BusinessAttributeModel(attribute_key="google_review_count", value_number=90),
    lambda: LeadModel(source="google_places", company_name="Restricted listing", raw_sources=[]),
    lambda: LeadModel(source="openstreetmap", raw_sources=[{"source": "google_places", "address": "Restricted"}]),
    lambda: RunPipelineEventModel(provider_id="configured_search", response_payload={
        "results": [{"source": "google_places", "name": "Restricted business name"}],
    }),
])
def test_places_outputs_are_rejected_even_without_the_pause_flag(row):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    with ScoutLeadSession(engine, info={"google_places_paused": False}) as session:
        session.add(row())
        with pytest.raises(ValueError, match="Google Places content cannot be stored"):
            session.flush()
        session.rollback()


def test_legacy_lead_can_keep_its_place_link_and_save_new_details_and_drafts():
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    # Seed historical data directly, as if it predated the write policy.
    with Session(engine) as session:
        session.add(LeadModel(
            id="legacy", product_id="demo", source="google_places", status="discovered",
            company_name="Historical listing",
            raw_sources=[{"source": "google_places", "raw": {"id": "ChIJ_legacy123", "rating": 4.8}}],
            shortlisted_at=utcnow(), last_contacted_at=utcnow(),
        ))
        session.commit()

    with ScoutLeadSession(engine) as session:
        session.add(LeadModel(
            id="independent", product_id="demo", source="openstreetmap", status="discovered",
            company_name="Independently sourced", raw_sources=[{"phone": "4165550199", "latitude": 43.7}],
        ))
        session.add(LeadModel(
            id="maps-only", product_id="demo", source="google_places", status="discovered",
            company_name=BUSINESS_DETAILS_UNAVAILABLE, business_details_unavailable=True,
            google_place_id="ChIJ_example123", raw_sources=[],
        ))
        lead = session.get(LeadModel, "legacy")
        lead.description = "Independently researched description."
        lead.review_status = "not_fit"
        lead.review_note = "Reviewed before migration"
        lead.reviewed_at = utcnow()
        session.commit()
        LeadRepository(session).attach_research("legacy", LeadResearch(
            summary="Verified on the official website.", contact_email="hello@salon.example", confidence=100,
        ))
        draft = MessageRepository(session).create_draft(None, "demo", "legacy", OutreachDraft(body="Hello from DemoDayStudio."))
        assert set(session.scalars(select(LeadModel.id))) == {"legacy", "independent", "maps-only"}
        saved = session.get(LeadModel, "legacy")
        assert saved.review_status == "not_fit" and saved.review_note == "Reviewed before migration"
        assert saved.shortlisted_at and saved.last_contacted_at
        assert saved.description == "Independently researched description."
        assert saved.contact_email == "hello@salon.example"
        assert session.get(MessageModel, draft.id).body == "Hello from DemoDayStudio."
        assert LeadRead.model_validate(saved).google_place_id == "ChIJ_legacy123"
        assert saved.google_place_id is None  # A read can find the old ID without modifying history.


def test_only_known_unambiguous_places_get_a_link():
    assert existing_place_id(None, {"raw": {"id": "osm-123"}}, source="openstreetmap") is None
    assert existing_place_id(None, {"raw": {"id": "places/ChIJ_legacy"}}, source="google_places") == "ChIJ_legacy"
    assert existing_place_id(None, [{"place_id": "ChIJ_first"}, {"place_id": "ChIJ_other"}]) is None
    assert existing_place_id("ChIJ_saved", [{"place_id": "ChIJ_old"}]) == "ChIJ_saved"
