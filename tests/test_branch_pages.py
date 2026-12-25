from __future__ import annotations

import importlib

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from business_attributes.branch_pages import branch_path, website_is_branch_page
from business_attributes.freshness import fact_is_current
from business_index.contracts import fact_label
from db.models import BusinessAttributeModel, BusinessModel, SignalDefinitionModel
from db.session import create_database
from search_specs.schemas import SpecSignal
from shared.utils import utcnow


def test_an_address_is_only_a_hint_of_a_branch_page():
    for url in (
        "https://www.brokerlink.ca/locations/ontario/toronto/university-avenue",
        "https://www.cooperators.ca/local/rjb-insurance-group/?utm_source=google",
        "https://www.belairdirect.com/en/contact-us/toronto-office.html",
    ):
        assert branch_path(url) is True, url
    for url in (
        "https://humberviewinsurance.ca/",
        "https://independent-cpa.example/services/agents",  # its own page about its agents
        "https://smallshop.example/locations",  # its own page listing where it is
        "https://www.n15salon.com/?utm_source=google&utm_medium=wix_google_business_profile",
        "example.com/contact",
    ):
        assert branch_path(url) is False, url
    for url in (None, "  ", "https://[old-listing.example"):  # nothing to read, or an address that can't be read
        assert branch_path(url) is None and website_is_branch_page(url, site_shared_elsewhere=True) is None


def test_a_branch_needs_another_business_elsewhere_on_the_same_site():
    url = "https://www.brokerlink.ca/locations/ontario/toronto"
    assert website_is_branch_page(url, site_shared_elsewhere=True) is True
    assert website_is_branch_page(url, site_shared_elsewhere=False) is False
    assert website_is_branch_page("https://humberviewinsurance.ca/", site_shared_elsewhere=True) is False


def test_the_filter_is_named_after_what_it_checks():
    assert fact_label("website_branch_page", "equals", True) == "Branch of a larger company"
    signal = SpecSignal(id="own-site", label="Independent businesses only", mode="excluded",
                        attribute_key="website_branch_page", operator="equals", value=True)
    assert signal.label == "Branch of a larger company"


def test_the_migration_fills_the_fact_in_for_indexed_businesses_and_only_adds_rows(monkeypatch):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    create_database(engine)
    now = utcnow()
    seen = {"first_seen_at": now, "last_seen_at": now}
    with Session(engine) as session:
        session.add_all([
            BusinessModel(id="branch", display_name="BrokerLink Toronto", normalized_name="brokerlink toronto",
                          website_url="https://www.brokerlink.ca/locations/ontario/toronto", domain="brokerlink.ca",
                          address="700 University Ave", **seen),
            BusinessModel(id="branch-2", display_name="BrokerLink Ottawa", normalized_name="brokerlink ottawa",
                          website_url="https://www.brokerlink.ca/locations/ontario/ottawa", domain="brokerlink.ca",
                          address="1 Bank St", **seen),
            # A branch-like page, but nothing else on the site: not counted as a branch.
            BusinessModel(id="alone", display_name="Smith CPA", normalized_name="smith cpa",
                          website_url="https://smithcpa.example/locations/main-office", domain="smithcpa.example",
                          address="5 King St", **seen),
            # The same independent listed twice, once without an address: not two places.
            BusinessModel(id="dup", display_name="Lee CPA", normalized_name="lee cpa",
                          website_url="https://leecpa.example/locations/main", domain="leecpa.example",
                          address="9 Queen St", **seen),
            BusinessModel(id="dup-2", display_name="Lee CPA Firm", normalized_name="lee cpa firm",
                          website_url="https://leecpa.example/locations/main", domain="leecpa.example", **seen),
            BusinessModel(id="own", display_name="Humberview", normalized_name="humberview",
                          website_url="https://humberviewinsurance.ca/", **seen),
            BusinessModel(id="broken", display_name="Old Listing", normalized_name="old listing",
                          website_url="https://[old-listing.example", **seen),
            BusinessModel(id="none", display_name="No Site", normalized_name="no site", **seen),
        ])
        session.commit()
    migration = importlib.import_module("db.migrations.versions.20261224_0120_website_branch_page")
    with engine.begin() as connection:
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()  # Running it again changes nothing.
    with Session(engine) as session:
        assert session.scalar(select(SignalDefinitionModel.status).where(
            SignalDefinitionModel.key == "website_branch_page")) == "derived"
        facts = dict(session.execute(select(BusinessAttributeModel.business_id, BusinessAttributeModel.value_boolean)
                                     .where(BusinessAttributeModel.attribute_key == "website_branch_page")).all())
        assert facts == {"branch": True, "branch-2": True, "alone": False, "dup": False, "dup-2": False,
                         "own": False}


def _branch_fact(session, business_id):
    return session.scalar(select(BusinessAttributeModel.value_boolean).where(
        BusinessAttributeModel.business_id == business_id, BusinessAttributeModel.attribute_key == "website_branch_page"))


def test_indexing_marks_both_branches_whichever_was_found_first_and_a_missing_address_proves_nothing():
    from types import SimpleNamespace

    from business_attributes.core_attributes import sync_observed_business_attributes

    engine = create_engine("sqlite+pysqlite:///:memory:")
    create_database(engine)
    now = utcnow()
    with Session(engine) as session:
        session.add(SignalDefinitionModel(
            id="attribute_website_branch_page", key="website_branch_page", label="Branch page",
            value_type="boolean", category="classification", status="derived", version=1, config={}))

        def index(business_id, url, address, domain="brokerlink.ca"):
            business = BusinessModel(id=business_id, display_name=business_id, normalized_name=business_id,
                                     website_url=url, domain=domain, address=address,
                                     first_seen_at=now, last_seen_at=now)
            session.add(business)
            session.flush()
            sync_observed_business_attributes(session, business=business, observation=SimpleNamespace(
                id=f"obs-{business_id}", raw_payload={}, source="web", observed_at=now))
            session.commit()
            return business

        index("toronto", "https://www.brokerlink.ca/locations/ontario/toronto", "700 University Ave")
        assert _branch_fact(session, "toronto") is False  # Nothing else on the site yet.
        # The same branch listed again without an address is not a second place.
        index("toronto-again", "https://www.brokerlink.ca/locations/ontario/toronto", None)
        assert _branch_fact(session, "toronto") is False and _branch_fact(session, "toronto-again") is False
        # A second branch elsewhere confirms both, the one found first included.
        ottawa = index("ottawa", "https://www.brokerlink.ca/locations/ontario/ottawa", "1 Bank St")
        assert _branch_fact(session, "ottawa") is True and _branch_fact(session, "toronto") is True
        assert _branch_fact(session, "toronto-again") is False

        index("gta", "https://new.example/locations/gta", "5 King St", domain="new.example")
        assert _branch_fact(session, "gta") is False
        ottawa.website_url = "https://new.example/locations/ottawa"
        ottawa.domain = "new.example"
        session.flush()
        sync_observed_business_attributes(session, business=ottawa, observation=SimpleNamespace(
            id="obs-ottawa-move", raw_payload={}, source="web", observed_at=utcnow()))
        assert _branch_fact(session, "toronto") is False
        assert _branch_fact(session, "gta") is True

        ottawa.website_url = None
        ottawa.domain = None
        session.flush()
        sync_observed_business_attributes(session, business=ottawa, observation=SimpleNamespace(
            id="obs-ottawa-no-site", raw_payload={}, source="web", observed_at=utcnow()))
        assert _branch_fact(session, "gta") is False
        expired = session.scalar(select(BusinessAttributeModel).where(
            BusinessAttributeModel.business_id == "ottawa", BusinessAttributeModel.attribute_key == "website_branch_page",
        ))
        assert not fact_is_current(expires_at=expired.expires_at, now=utcnow())


def test_branch_answers_are_the_same_whatever_order_the_listings_are_indexed_in():
    from itertools import permutations
    from types import SimpleNamespace

    from business_attributes.core_attributes import sync_observed_business_attributes

    listings = [
        ("toronto", "https://www.brokerlink.ca/locations/ontario/toronto", "700 University Ave"),
        ("head-office", "https://www.brokerlink.ca/", "1 Bay St"),  # the company's homepage, elsewhere
        ("toronto-again", "https://www.brokerlink.ca/locations/ontario/toronto", None),
    ]
    results = set()
    for order in permutations(listings):
        engine = create_engine("sqlite+pysqlite:///:memory:")
        create_database(engine)
        now = utcnow()
        with Session(engine) as session:
            session.add(SignalDefinitionModel(
                id="attribute_website_branch_page", key="website_branch_page", label="Branch page",
                value_type="boolean", category="classification", status="derived", version=1, config={}))
            for business_id, url, address in order:
                business = BusinessModel(id=business_id, display_name=business_id, normalized_name=business_id,
                                         website_url=url, domain="brokerlink.ca", address=address,
                                         first_seen_at=now, last_seen_at=now)
                session.add(business)
                session.flush()
                sync_observed_business_attributes(session, business=business, observation=SimpleNamespace(
                    id=f"obs-{business_id}", raw_payload={}, source="web", observed_at=now))
                session.commit()
            results.add(tuple(_branch_fact(session, business_id) for business_id, _, _ in listings))
    # One answer for every order: the Toronto branch page is a branch (the head office is elsewhere); the
    # homepage isn't a branch page; the listing without an address can't be placed, so it isn't counted.
    assert results == {(True, False, False)}
