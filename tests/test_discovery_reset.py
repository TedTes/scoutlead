from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.service_factory import source_provider_registry
from business_index.eligibility import lead_eligible_business_conditions
from db.models import BusinessAttributeModel, BusinessModel, ContactModel, LeadModel, MessageModel, WorkspaceModel
from db.places_write_policy import ScoutLeadSession
from db.session import create_database
from leads.assessment import assess_lead
from leads.schemas import LeadRead
from leads.workspace import WorkspaceLeadService
from products.schemas import BasicProductCreate
from products.service import ProductService
from quality.discovery_reset import apply_reset, build_reset_plan
from search_specs.check import check_spec, resolve_place
from search_specs.schemas import SearchSpec, SpecAudience, SpecSignal


def test_old_settings_cannot_enable_places_and_saved_google_filters_are_reported(monkeypatch):
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", "unused-test-key")
    monkeypatch.setenv("GOOGLE_PLACES_PAUSED", "false")
    settings = Settings(_env_file=None)
    registry = source_provider_registry(SimpleNamespace(settings=settings, search=SimpleNamespace(is_configured=True)))
    assert not registry.provider("google_places").enabled
    spec = SearchSpec(
        country_code="CA", places=[resolve_place("Toronto", "CA")],
        audiences=[SpecAudience(id="buyers", label="Dentists", keywords="dentists")],
        signals=[SpecSignal(id="reviews", label="More than 50 reviews", mode="required",
                            attribute_key="google_review_count", operator="greater_than", value=50)],
    )
    check = check_spec(spec, registry)
    assert {item.source_id for item in check.searches} == {"openstreetmap"}
    assert not check.runnable and check.signals[0].unavailable_reason
    assert check_spec(spec.model_copy(update={"signals": []}), registry).runnable


def test_preview_and_reset_preserve_exact_workflow_history():
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enforce_fk(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    create_database(engine)
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        session.add(WorkspaceModel(id="demo-ws", name="My workspace"))
        session.flush()
        product = ProductService(session, workspace_id="demo-ws").create(BasicProductCreate(product_name="DemoDayStudio"))
        for key in ("shortlisted", "dismissed", "contacted", "untouched"):
            business_id = f"business-{key}"
            url = f"https://{key}.example"
            session.add(BusinessModel(id=business_id, display_name=key, normalized_name=key,
                                      website_url=url, first_seen_at=now, last_seen_at=now))
            session.flush()
            session.add(BusinessAttributeModel(
                id=f"fact-{key}", business_id=business_id, attribute_key="__source_payload__:google_places",
                value_type="json", source_provider="google_places",
                evidence={"raw": {"id": f"ChIJ_{key}", "rating": 4.8}}, observed_at=now,
            ))
            session.add(LeadModel(
                id=key, product_id=product.id, business_id=business_id, company_name=key, website_url=url,
                source="google_places", status="discovered", raw_sources=[],
                shortlisted_at=now if key == "shortlisted" else None,
                review_status="not_fit" if key == "dismissed" else "unreviewed",
                review_note="Already reviewed" if key == "dismissed" else None,
                last_contacted_at=now if key == "contacted" else None,
            ))
        session.flush()
        session.add_all([
            BusinessAttributeModel(id="osm-observation", business_id="business-contacted",
                                   attribute_key="__source_payload__:openstreetmap", value_type="json",
                                   source_provider="openstreetmap", observed_at=now,
                                   evidence={"raw": {"tags": {"name": "Independent Salon", "addr:housenumber": "12",
                                                              "addr:street": "King St", "phone": "+1 416 555 0190"}}}),
            BusinessAttributeModel(id="independent-operating", business_id="business-contacted",
                                   attribute_key="business_operational", value_type="boolean", value_boolean=True,
                                   source_provider="company_website_signal", evidence_hash="independent",
                                   confidence=95, observed_at=now, expires_at=now.replace(year=now.year + 1)),
        ])
        for key, phone in (
            ("google-only", "+14165550101"),
            ("website-confirmed", "+14165550102"),
            ("uncertain", "+14165550103"),
            ("independent-fact", "+14165550104"),
        ):
            session.add(ContactModel(id=key, business_id="business-contacted", email=f"{key}@example.com",
                                     phone=phone, first_seen_at=now, last_seen_at=now))
        session.add_all([
            BusinessAttributeModel(
                id="google-phone", business_id="business-contacted", attribute_key="phone",
                source_provider="company_website_seed", value_type="text", value_text="+14165550104", observed_at=now,
            ),
            BusinessAttributeModel(
                id="phone-observation", business_id="business-contacted", attribute_key="__source_payload__:company_website_seed",
                source_provider="company_website_seed", value_type="json",
                evidence={"phone": "+14165550101", "website_enrichment": {"phones": ["+1 (416) 555-0102"]}},
                observed_at=now,
            ),
        ])
        session.get(BusinessAttributeModel, "fact-contacted").evidence = {
            "raw": {"id": "ChIJ_contacted", "nationalPhoneNumber": "+1 (416) 555-0101",
                    "internationalPhoneNumber": "+14165550102", "contact_phone": "+14165550104"},
        }
        session.add(MessageModel(id="email", product_id=product.id, lead_id="contacted", channel="email",
                                 status="sent", body="Our earlier conversation", approach_tag="manual",
                                 personalization_notes=[]))
        session.commit()
        other = ProductService(session, workspace_id="demo-ws").create(BasicProductCreate(product_name="Another product"))
        session.add(LeadModel(id="independent", product_id=other.id, company_name="Independent listing",
                              source="openstreetmap", status="discovered", raw_sources=[]))
        session.commit()

    with ScoutLeadSession(engine, info={"google_places_paused": True}) as session:
        preview = build_reset_plan(session).report
        assert preview["leads_by_status"] == {"shortlisted": 1, "dismissed": 1, "contacted": 1, "leads": 2}
        assert preview["clear_leads"] == 0 and preview["retained_place_links"] == 4
        assert preview["contact_phones"] == {
            "cleared_google_only": 1, "retained_independent": 1, "retained_uncertain": 2,
        }
        assert session.get(LeadModel, "untouched") is not None
        with pytest.raises(ValueError, match="no longer matches"):
            apply_reset(session, preview_id="stale")

        apply_reset(session, preview_id=preview["preview_id"])
        session.commit()
        assert set(session.scalars(select(LeadModel.id))) == {
            "shortlisted", "dismissed", "contacted", "untouched", "independent",
        }
        assert session.get(MessageModel, "email").body == "Our earlier conversation"
        assert session.get(LeadModel, "dismissed").review_note == "Already reviewed"
        card = LeadRead.model_validate(session.get(LeadModel, "shortlisted"))
        assert card.business_details_unavailable and card.google_place_id == "ChIJ_shortlisted"
        assert card.website_url is None and card.raw_sources == []
        assert set(session.scalars(select(BusinessAttributeModel.id))) == {
            "osm-observation", "independent-operating", "google-phone", "phone-observation",
        }
        assert session.get(ContactModel, "google-only").phone is None
        assert session.get(ContactModel, "website-confirmed").phone == "+14165550102"
        assert session.get(ContactModel, "uncertain").phone == "+14165550103"
        assert session.get(ContactModel, "independent-fact").phone == "+14165550104"
        mixed = session.get(BusinessModel, "business-contacted")
        assert mixed.display_name == "Independent Salon" and mixed.address == "12 King St"
        assert mixed.phone == "+14165550190"
        assert not session.get(LeadModel, "contacted").business_details_unavailable
        assert session.get(LeadModel, "contacted").company_name == "Independent Salon"
        assert list(session.scalars(select(BusinessModel.id).where(
            *lead_eligible_business_conditions(independent=True),
        ))) == ["business-contacted"]
        assert "untouched" in {lead.id for lead in WorkspaceLeadService(session, workspace_id="demo-ws").page().items}


def test_independent_website_evaluation_does_not_require_google_review_counts():
    evidence = {"website_status": {"value": "missing", "provider": "configured_search"}}
    verdict, _, assessment = assess_lead(evidence, None, has_recorded_url=False, website_url=None, independent=True)
    assert verdict == "qualified" and assessment["minimum_reviews"] is None
    assert assess_lead({}, None, has_recorded_url=False, website_url=None, independent=True)[0] == "insufficient_evidence"
