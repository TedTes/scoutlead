"""Toronto licences: refresh against new snapshots, repeat searches; online presence pilot."""

import csv
import io
import json

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from business_index.online_presence import (
    Identity, PresenceFinder, SearchUnavailable, SiteSignals, kind_of, page_matches, site_signals,
)
from business_index.public_lists import page_text
from business_index.online_presence_pilot import apply_reviewed, pilot_identities, run_preview
from business_index.toronto_licences import (
    ATTRIBUTE, apply_import, import_plan, indexed_licence_ids, read_feed, reconcile_plan,
)
from db.models import BusinessAttributeModel, BusinessModel, LeadModel
from db.session import create_database
from tools.search_result import SearchResult

COLUMNS = ["Category", "Licence No.", "Operating Name", "Cancel Date", "Business Phone", "Licence Address Line 1",
           "Licence Address Line 2", "Licence Address Line 3", "Endorsements", "Issued", "Last Record Update"]


def feed(*rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, COLUMNS)
    writer.writeheader()
    for row in rows:
        writer.writerow({column: "" for column in COLUMNS} | row)
    return read_feed(out.getvalue().encode())


def row(licence, name, category="PERSONAL SERVICES SETTINGS", street="12 QUEEN ST W", postal="M5H 2M9",
        locality="TORONTO, ON", phone="416-555-0131", endorsements="", cancel=""):
    return {"Category": category, "Licence No.": licence, "Operating Name": name, "Cancel Date": cancel,
            "Business Phone": phone, "Licence Address Line 1": street, "Licence Address Line 2": locality,
            "Licence Address Line 3": postal, "Endorsements": endorsements, "Issued": "2025-01-01",
            "Last Record Update": "2026-12-01"}


def session():
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    return Session(engine, expire_on_commit=False)


def imported(db, data, limit=10):
    plan, _ = import_plan(db, data.new, limit)
    apply_import(db, plan)
    db.commit()


def test_the_feed_counts_dropped_localities_keeps_cancellations_and_tags_barbers_by_name():
    data = feed(
        row("B1", "Fade Masters Barbershop", endorsements="Hairstyling"),
        row("B2", "Studio Nine", endorsements="Hairstyling", street="9 KING ST"),
        row("B3", "North Salon", locality="NORTH YORK, ON"),
        row("B4", "Closed Salon", cancel="2026-11-01"),
    )
    types = {licence.name: licence.types for licences in data.new.values() for licence in licences}
    assert "barber" in types["Fade Masters Barbershop"] and "barber" not in types["Studio Nine"]
    assert data.dropped_localities == {"north york": 1}
    assert data.cancelled == {"B4": "2026-11-01"}


def test_a_new_snapshot_updates_changed_licences_and_retires_cancelled_ones_without_closing_businesses():
    with session() as db:
        imported(db, feed(row("A1", "Old Name Salon"), row("A2", "Second Salon", street="9 KING ST"),
                          row("A3", "Third Salon", street="3 BAY ST")))
        later = feed(row("A1", "New Name Salon"), row("A2", "Second Salon", street="9 KING ST", cancel="2026-12-20"))
        changes, summary = reconcile_plan(db, later)
        assert summary == {"updated": 1, "cancelled": 1, "out_of_area": 0, "business_fields_updated": 1,
                           "missing_from_feed": 1}
        apply_import(db, [], changes)
        db.commit()
        names = set(db.scalars(select(BusinessModel.display_name)))
        assert names == {"New Name Salon", "Second Salon", "Third Salon"}  # The missing A3 is left alone.
        assert all(status == "active" for status in db.scalars(select(BusinessModel.status)))
        found = indexed_licence_ids(db, term="personal services", place="Toronto", limit=10)
        second = db.scalar(select(BusinessModel.id).where(BusinessModel.display_name == "Second Salon"))
        assert second not in found and len(found) == 2
        assert reconcile_plan(db, later)[1]["updated"] == 0  # Replaying the same snapshot changes nothing.


def test_a_repeat_search_reaches_the_next_businesses():
    with session() as db:
        imported(db, feed(*[row(f"S{i}", f"Salon {i}", street=f"{i} QUEEN ST") for i in range(1, 5)]))
        first = indexed_licence_ids(db, term="personal services", place="Toronto", limit=2, exclude_product_id="p1")
        for business_id in first:
            db.add(LeadModel(id=f"lead-{business_id}", product_id="p1", business_id=business_id,
                             company_name="x", status="qualified", source="test", raw_sources=[]))
        db.commit()
        second = indexed_licence_ids(db, term="personal services", place="Toronto", limit=2, exclude_product_id="p1")
        assert len(second) == 2 and not set(first) & set(second)


def test_a_licence_that_moved_out_of_toronto_stops_being_searchable_and_comes_back_when_it_returns():
    with session() as db:
        imported(db, feed(row("M1", "Moving Salon"), row("M2", "Staying Salon", street="9 KING ST")))
        moved = feed(row("M1", "Moving Salon", locality="MISSISSAUGA, ON", postal="L5B 1M2"), row("M2", "Staying Salon", street="9 KING ST"))
        changes, summary = reconcile_plan(db, moved)
        assert summary["out_of_area"] == 1 and summary["missing_from_feed"] == 0
        apply_import(db, [], changes)
        db.commit()
        found = indexed_licence_ids(db, term="personal services", place="Toronto", limit=10)
        names = set(db.scalars(select(BusinessModel.display_name).where(BusinessModel.id.in_(found))))
        assert names == {"Staying Salon"}
        back = feed(row("M1", "Moving Salon"), row("M2", "Staying Salon", street="9 KING ST"))
        changes, summary = reconcile_plan(db, back)
        assert summary["updated"] == 1
        apply_import(db, [], changes)
        db.commit()
        assert len(indexed_licence_ids(db, term="personal services", place="Toronto", limit=10)) == 2


def run_salon_search(limit, rejected, contexts=None):
    """A Find leads run over three licensed salons with websites; returns lead names, progress and pages read."""
    from types import SimpleNamespace

    from business_index.fit_check import AIFitAnswer, FitChecker
    from business_index.refresh import BusinessIndexRefreshService
    from campaigns.schemas import CampaignRead
    from campaigns.service import CampaignService
    from db.models import CampaignModel
    from products.schemas import BasicProductCreate
    from products.service import ProductService
    from search_specs.check import resolve_place
    from search_specs.schemas import SearchSpec, SearchSpecRun, SearchSpecSave, SpecAudience
    from search_specs.service import save_spec, start_spec_search
    from source_providers.registry import SourceProviderRegistry
    from tests.test_smoke_campaign import FakeWorkflowLLM
    from tests.test_source_requests import FakeEmbeddingClient
    from tools.browser import DirectHttpBrowserTool
    from tools.search import SearchTool

    registry = SourceProviderRegistry.configured(
        google_places_configured=False, search_configured=False, openstreetmap_enabled=False,
        toronto_business_licences_enabled=True,
    )
    salons = [row(f"S{i}", f"Salon {i}", street=f"{i} QUEEN ST", endorsements="Hairstyling") for i in range(1, 4)]
    fetched = []

    def judge(*, context, page_text):
        if contexts is not None:
            contexts.append(context)
        return (AIFitAnswer(business="no", reason="A school", quote=page_text) if page_text in rejected
                else AIFitAnswer(business="yes"))

    def fetch(url, **_):
        fetched.append(url)
        return (url.split("//")[1].replace("-", " ").title().encode(), url)

    with Session(create_engine("sqlite:///:memory:"), expire_on_commit=False,
                 info={"google_places_paused": True}) as db:
        create_database(db.get_bind())
        imported(db, feed(*salons))
        for business in db.scalars(select(BusinessModel)):
            business.website_url = "https://" + business.display_name.lower().replace(" ", "-")
        db.commit()
        refresh = BusinessIndexRefreshService(
            session=db, registry=SimpleNamespace(run=None, provider_registry=registry),
            campaigns=CampaignService(session=db, llm=FakeWorkflowLLM(), browser=DirectHttpBrowserTool(),
                                      search_tool=SearchTool(), embedding=FakeEmbeddingClient()),
            auditor=None, embedding=FakeEmbeddingClient(),
        )
        refresh.fit_checker = FitChecker(judge, fetch=fetch)
        product = ProductService(db, workspace_id="test").create(BasicProductCreate(product_name="Salon software"))
        spec = SearchSpec(country_code="CA", places=[resolve_place("Toronto", "CA")], limit=limit,
                          audiences=[SpecAudience(id="s", label="Hair salons", keywords="hair salon", channel="local")])
        saved = save_spec(db, product, SearchSpecSave(base_version=0, spec=spec), registry)
        start_spec_search(db, product, SearchSpecRun(base_version=saved.version, request_id="licence-next"), registry)
        run = db.scalar(select(CampaignModel).where(CampaignModel.product_id == product.id))
        campaign = CampaignRead.model_validate(run)
        refresh.refresh(campaign.source_inputs["business_index_segment_id"], prepared_run=campaign)
        leads = list(db.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)))
        db.refresh(run)
        return leads, run.source_inputs.get("buyer_progress", {}), fetched


def test_a_run_reads_the_next_licences_when_checks_reject_the_first_batch():
    leads, progress, _ = run_salon_search(limit=1, rejected={"Salon 1"})
    assert [lead.company_name for lead in leads] == ["Salon 2"]
    # The next batch read counts in "found", not only the first one.
    assert progress["found"] == 2


def test_the_website_check_judges_the_kind_by_the_search_words_and_keeps_the_product_apart():
    contexts = []
    run_salon_search(limit=1, rejected={"Salon 1"}, contexts=contexts)
    context = contexts[0]
    # The kind searched for comes with the words it was searched by, not only its label.
    assert context["searched_for"] == [{"kind": "Hair salons", "searched_as": "hair salon"}]
    # The product is named as what is sold to these businesses, not as what is searched for.
    assert "product" not in context
    assert context["product_sold_to_these_businesses"]["name"] == "Salon software"


def test_businesses_past_the_website_check_cap_still_become_leads_on_their_type(monkeypatch):
    import business_index.refresh as refresh_module

    monkeypatch.setattr(refresh_module, "FIT_CHECK_LIMIT", 1)
    leads, progress, fetched = run_salon_search(limit=3, rejected={"Salon 1"})
    assert len(fetched) == 1  # Only one website read.
    assert sorted(lead.company_name for lead in leads) == ["Salon 2", "Salon 3"]
    # With no website filters, an unread lead is matched on its type alone: nothing claims a website check.
    for lead in leads:
        findings = [finding for item in lead.raw_sources or [] for finding in item.get("buyer_match") or []]
        assert findings == []
    assert progress["found"] == 3 and progress["checked"] == 3


IDENTITY = Identity("b1", "Joe Renovations", "12 Queen St W", "M5H 2M9", "4165550131")
PAGES = {
    "https://joerenovations.ca/": ("<title>Joe Renovations | Kitchens</title>"
                                   "<p>Joe Renovations. Call (416) 555-0131. info@joerenovations.ca</p>"),
    "https://homestars.com/joe": "<title>Joe on HomeStars</title><p>Joe Renovations, 12 Queen Street West, "
                                 "Toronto, ON M5H 2M9. Reviews.</p>",
    "https://otherjoe.ca/": "<title>Joe Renovations Ottawa</title><p>Joe Renovations. Call 613-555-0000.</p>",
    "https://linkedin.com/company/joe": "<p>Joe Renovations 416-555-0131</p>",
}


class FakeSearch:
    def __init__(self, urls=None, error=None):
        self.queries, self.urls, self.error = [], urls, error

    def lookup(self, query, limit=5):
        self.queries.append(query)
        if self.error:
            raise self.error
        return [SearchResult(title="Joe", url=url) for url in (self.urls or [*PAGES, "https://www.instagram.com/joereno/"])]


def fake_fetch(url, **_):
    text = PAGES.get(url)
    return (text.encode(), url) if text and "linkedin" not in url else None


def test_a_page_counts_only_with_the_name_and_a_whole_phone_or_a_whole_address():
    assert page_matches(IDENTITY, "Joe Renovations. Call (416) 555-0131") == ["name", "phone"]
    assert page_matches(IDENTITY, "Joe Renovations, 12 Queen Street West, Toronto ON M5H 2M9") == ["name", "address"]
    # Address parts scattered over the page, and digits from unrelated numbers, don't count.
    assert page_matches(IDENTITY, "Joe Renovations. 12 photos. Queen St W store hours. Ships to M5H 2M9") == []
    assert page_matches(IDENTITY, "Joe Renovations. Order 416, unit 555, ref 0131") == []
    assert page_matches(IDENTITY, "Joe Renovations of Ottawa. Call 613-555-0000.") == []
    # A phone shared with other businesses needs the address too.
    shared = Identity("b1", "Joe Renovations", "12 Queen St W", "M5H 2M9", "4165550131", shared_phone=True)
    assert page_matches(shared, "Joe Renovations. Call (416) 555-0131") == []
    assert page_matches(shared, "Joe Renovations 416-555-0131, 12 Queen St W, Toronto M5H 2M9") == [
        "name", "phone", "address"]


def test_a_page_counts_only_its_own_postal_code_after_the_street():
    # A page listing several locations: the street is followed by another location's postal code.
    multi = ("Joe Renovations locations: 12 Queen St W, Toronto ON M5V 1A1. "
             "88 King St E, Toronto ON M5H 2M9. Call us.")
    assert page_matches(IDENTITY, multi) == []
    assert page_matches(IDENTITY, "Joe Renovations, 12 Queen St W, Suite 400, Toronto, ON M5H 2M9") == [
        "name", "address"]
    for floor in ("2nd Floor", "Floor 2", "2nd Floor, Suite 400"):
        assert page_matches(IDENTITY, f"Joe Renovations, 12 Queen St W, {floor}, Toronto, ON M5H 2M9") == [
            "name", "address"]


def test_an_address_without_its_postal_code_does_not_borrow_the_next_locations():
    for other_street in ("88 King St E", "9 The Esplanade", "9 Queens Quay W"):
        page = f"Joe Renovations locations: 12 Queen St W, Toronto. {other_street}, Toronto ON M5H 2M9."
        assert page_matches(IDENTITY, page) == []


def test_malformed_structured_data_is_ignored_and_the_run_goes_on():
    data = [{"@type": "LocalBusiness", "name": "Joe Renovations", "url": 5,
             "address": {"streetAddress": ["12 Queen St W"], "postalCode": 52092}},
            {"@type": "LocalBusiness", "name": "Joe Renovations", "url": "http://[bad"}]
    content = (f'<script type="application/ld+json">{json.dumps(data)}</script>'
               "<p>Joe Renovations. Call (416) 555-0131.</p>").encode()
    signals = site_signals(content)
    assert page_matches(IDENTITY, page_text(content), signals) == ["name", "phone"]
    assert kind_of("https://directory.ca/joe", IDENTITY, signals) == "listing"
    result = PresenceFinder(FakeSearch(urls=["https://directory.ca/joe"]),
                            fetch=lambda url, **_: (content, url), guess_domains=False).find(IDENTITY)
    assert [page.kind for page in result.found] == ["listing"]


def test_structured_data_on_the_page_can_give_the_address_and_the_official_site():
    data = {"@context": "https://schema.org", "@type": "HomeAndConstructionBusiness", "name": "Joe Renovations",
            "url": "https://jr-build.ca/",
            "address": {"@type": "PostalAddress", "streetAddress": "12 Queen St W", "postalCode": "M5H 2M9"}}
    content = (f'<title>Home</title><script type="application/ld+json">{json.dumps(data)}</script>'
               "<p>Joe Renovations. Kitchens and baths.</p>").encode()
    signals = site_signals(content)
    assert page_matches(IDENTITY, page_text(content), signals) == ["name", "address"]
    assert kind_of("https://jr-build.ca/", IDENTITY, signals) == "website"
    # The same structured data copied onto another site doesn't make that site the business's own.
    assert kind_of("https://directory.ca/joe", IDENTITY, signals) == "listing"
    # Nor does a directory's entry for the business with no link of its own.
    unlinked = site_signals(content.replace(b'"url": "https://jr-build.ca/", ', b""))
    assert unlinked.organizations and kind_of("https://directory.ca/joe", IDENTITY, unlinked) == "listing"
    profile_url = "https://directory.ca/businesses/joe-renovations"
    profile = site_signals(content.replace(b"https://jr-build.ca/", profile_url.encode()))
    assert kind_of(profile_url, IDENTITY, profile) == "listing"


def test_a_page_is_the_official_site_only_on_evidence_about_the_site_itself():
    def signals(title="", site_name=""):
        return SiteSignals(title=title, site_name=site_name)

    assert kind_of("https://joerenovations.ca/", IDENTITY, signals("Joe Renovations | Kitchens")) == "website"
    assert kind_of("https://jr-build.ca/", IDENTITY, signals("Home", site_name="Joe Renovations Inc.")) == "website"
    # A third-party page titled with the business's name, on a domain not named like it, is a listing.
    assert kind_of("https://bestcontractors.ca/joe", IDENTITY, signals("Joe Renovations - Reviews")) == "listing"
    assert kind_of("https://joerenovations.ca/", IDENTITY, signals("Best contractors in Toronto")) == "listing"
    assert kind_of("https://homestars.com/joe", IDENTITY, signals(site_name="Joe Renovations")) == "listing"


def test_a_name_like_domain_that_redirects_to_a_directory_is_a_listing():
    def fetch(url, **_):
        if url == "https://joerenovations.ca/":
            return PAGES["https://homestars.com/joe"].encode(), "https://homestars.com/joe"
        return None

    result = PresenceFinder(FakeSearch(urls=["https://joerenovations.ca/"]), fetch=fetch, guess_domains=False).find(IDENTITY)
    [page] = result.found
    assert page.kind == "listing" and page.url == "https://homestars.com/joe"
    assert page.found_url == "https://joerenovations.ca/" and "12 queen st w" in page.evidence


def test_the_finder_confirms_pages_skips_excluded_sites_and_keeps_unreadable_ones_unverified():
    fetched = []

    def fetch(url, **kwargs):
        fetched.append(url)
        # The fetch is told which hosts not to follow, redirects included.
        assert not kwargs["allow_host"]("linkedin.com") and kwargs["allow_host"]("joerenovations.ca")
        return fake_fetch(url, **kwargs)

    result = PresenceFinder(FakeSearch(), fetch=fetch, guess_domains=False).find(IDENTITY)
    by_url = {item.url: item for item in result.found}
    assert fetched[0] == "https://joerenovations.ca/"  # Name-like domains are read first.
    assert by_url["https://joerenovations.ca/"].kind == "website"
    assert by_url["https://joerenovations.ca/"].emails == ["info@joerenovations.ca"]
    assert by_url["https://homestars.com/joe"].kind == "listing"
    assert by_url["https://www.instagram.com/joereno/"].status == "unverified"
    assert "https://otherjoe.ca/" not in by_url
    assert not any("linkedin" in url for url in fetched)
    assert result.search_calls == 2


def test_the_finder_stops_on_a_refused_search_or_a_spent_budget():
    import httpx
    import pytest

    for status in (429, 432):
        refused = httpx.HTTPStatusError("quota", request=httpx.Request("GET", "https://s"),
                                        response=httpx.Response(status))
        finder = PresenceFinder(FakeSearch(error=refused), fetch=fake_fetch, guess_domains=False)
        with pytest.raises(SearchUnavailable):
            finder.find(IDENTITY)
        assert finder.search_calls == 1  # The refused search is counted.
    finder = PresenceFinder(FakeSearch(), fetch=fake_fetch, guess_domains=False, search_budget=3)
    finder.find(IDENTITY)
    with pytest.raises(SearchUnavailable):
        finder.find(IDENTITY)


def previewed(db):
    imported(db, feed(row("C1", "Joe Renovations", category="BUILDING RENOVATOR", phone="416-555-0131"),
                      row("C2", "Other Renovations", category="BUILDING RENOVATOR", street="5 BAY ST",
                          phone="416-555-0999")))
    out = io.StringIO()
    summary = run_preview(db, PresenceFinder(FakeSearch(), fetch=fake_fetch, guess_domains=False), 10, out)
    records = {record["name"]: record for record in map(json.loads, out.getvalue().splitlines())}
    return summary, records["Joe Renovations"], records["Other Renovations"]


def joe_website(db):
    return db.scalar(select(BusinessModel.website_url).where(BusinessModel.display_name == "Joe Renovations"))


def test_preview_writes_nothing_and_apply_stores_only_reviewed_approvals_without_searching():
    with session() as db:
        summary, joe, other = previewed(db)
        assert summary["businesses"] == 2 and summary["stopped"] is None and summary["search_calls"] == 4
        assert joe_website(db) is None
        assert joe["outcome"] == "confirmed" and other["outcome"] == "only_unverified"

        # The reviewer approves Joe's own site and turns down the directory page.
        for page in joe["pages"]:
            page["approved"] = page["kind"] == "website"
        joe["reviewed"] = other["reviewed"] = True
        result = apply_reviewed(db, [joe, other])
        assert result["stored"] == 1 and result["website_set"] == 1
        assert result["false_matches"] == 1  # The directory page the finder proposed and the reviewer turned down.
        # The other business's only page couldn't be read: not stored as "nothing found", so it is tried again.
        assert result["left_for_retry"] == 1
        assert joe_website(db) == "https://joerenovations.ca/"
        assert [identity.name for identity, _ in pilot_identities(db, 10)] == ["Other Renovations"]


def test_apply_skips_records_with_undecided_pages_changed_licences_or_a_newer_check():
    with session() as db:
        _, joe, _ = previewed(db)
        joe["reviewed"] = True
        joe["pages"][0]["approved"] = True  # The rest left undecided.
        assert apply_reviewed(db, [joe])["incomplete"] == 1 and joe_website(db) is None

        for page in joe["pages"]:
            page["approved"] = page["kind"] == "website"
        licence = db.scalar(select(BusinessAttributeModel).where(BusinessAttributeModel.source_external_id == "C1"))
        original_hash, licence.evidence_hash = licence.evidence_hash, "changed"
        db.commit()
        assert apply_reviewed(db, [joe])["skipped_licence_changed"] == 1 and joe_website(db) is None

        licence.evidence_hash = original_hash
        db.commit()
        older = dict(joe, previewed_at="2000-01-01T00:00:00+00:00", pages=[
            dict(page, approved=page["kind"] == "listing") for page in joe["pages"]])
        assert apply_reviewed(db, [joe])["stored"] == 1
        # An older review, applied after, doesn't replace the newer stored check.
        assert apply_reviewed(db, [older])["skipped_newer_check"] == 1
        assert joe_website(db) == "https://joerenovations.ca/"


def test_rejecting_every_confirmed_page_while_another_was_unread_leaves_the_business_for_a_later_try():
    with session() as db:
        _, joe, _ = previewed(db)
        assert any(page["status"] == "unverified" for page in joe["pages"])
        for page in joe["pages"]:
            page["approved"] = False if page["status"] == "confirmed" else None
        joe["reviewed"] = True
        assert apply_reviewed(db, [joe])["left_for_retry"] == 1
        assert "Joe Renovations" in [identity.name for identity, _ in pilot_identities(db, 10)]


def test_hitting_the_page_limit_keeps_the_business_eligible_for_retry():
    with session() as db:
        imported(db, feed(row("C1", "Joe Renovations", category="BUILDING RENOVATOR")))
        urls = [f"https://candidate{i}.example/" for i in range(7)]

        def fetch(url, **_):
            return (b"Joe Renovations. Call 416-555-0131." if url == urls[-1] else b"Another business."), url

        out = io.StringIO()
        summary = run_preview(db, PresenceFinder(FakeSearch(urls=urls), fetch=fetch, guess_domains=False, pages_per_business=6), 10, out)
        record = json.loads(out.getvalue())
        assert record["pages_read"] == 6 and record["outcome"] == "page_limit_reached"
        assert summary["businesses_at_page_limit"] == 1
        record["reviewed"] = True
        assert apply_reviewed(db, [record])["left_for_retry"] == 1
        assert len(pilot_identities(db, 10)) == 1

        out = io.StringIO()
        summary = run_preview(db, PresenceFinder(FakeSearch(urls=urls[:6]), fetch=fetch, guess_domains=False, pages_per_business=6), 10, out)
        record = json.loads(out.getvalue())
        assert record["pages_read"] == 6 and record["outcome"] == "nothing_found"
        assert summary["businesses_at_page_limit"] == 0
        record["reviewed"] = True
        assert apply_reviewed(db, [record])["stored"] == 1


def test_the_default_preview_checks_later_results_in_the_same_two_searches():
    urls = [f"https://candidate{i}.example/" for i in range(18)]
    fetched = []

    class TwoResultPages:
        def __init__(self):
            self.calls = 0

        def lookup(self, query, limit):
            start = self.calls * 9
            self.calls += 1
            return [SearchResult(title="Joe", url=url) for url in urls[start:start + 9]]

    def fetch(url, **_):
        fetched.append(url)
        return (b"Joe Renovations. Call 416-555-0131." if url == urls[6] else b"Another business."), url

    result = PresenceFinder(TwoResultPages(), fetch=fetch, guess_domains=False).find(IDENTITY)
    assert result.search_calls == 2 and result.pages_read == 16
    assert fetched == urls[:8] + urls[9:17]
    assert [page.url for page in result.confirmed] == [urls[6]]
    assert not result.page_limit_reached


def test_failed_searches_leave_the_business_for_a_later_try():
    import httpx

    with session() as db:
        imported(db, feed(row("C1", "Joe Renovations", category="BUILDING RENOVATOR")))
        failure = httpx.ConnectError("down")
        out = io.StringIO()
        run_preview(db, PresenceFinder(FakeSearch(error=failure), fetch=fake_fetch, guess_domains=False), 10, out)
        [record] = map(json.loads, out.getvalue().splitlines())
        assert record["outcome"] == "search_failed"
        record["reviewed"] = True
        assert apply_reviewed(db, [record])["left_for_retry"] == 1
        assert len(pilot_identities(db, 10)) == 1


def test_a_phone_shared_with_another_licence_counts_as_shared_even_without_a_business_phone():
    with session() as db:
        imported(db, feed(row("P1", "Joe Renovations", category="BUILDING RENOVATOR"),
                          row("P2", "Joe Plumbing", category="BUILDING RENOVATOR", street="5 BAY ST")))
        for business in db.scalars(select(BusinessModel)):
            business.phone = None if business.display_name == "Joe Plumbing" else business.phone
        db.commit()
        assert all(identity.shared_phone for identity, _ in pilot_identities(db, 10))


def test_a_blank_locality_is_unknown_and_does_not_retire_the_licence():
    # A placeholder locality with a Toronto postal code, or none, hasn't moved either.
    assert feed(row("L1", "Salon", locality="UNKNOWN")).out_of_area == {}
    assert feed(row("L1", "Salon", locality="UNKNOWN", postal="")).out_of_area == {}
    with session() as db:
        imported(db, feed(row("L1", "Blank Salon")))
        blank = feed(row("L1", "Blank Salon", locality=""))
        assert blank.out_of_area == {} and blank.dropped_localities["(blank)"] == 1
        changes, summary = reconcile_plan(db, blank)
        assert summary["out_of_area"] == 0
        apply_import(db, [], changes)
        db.commit()
        assert len(indexed_licence_ids(db, term="personal services", place="Toronto", limit=10)) == 1
        changes, summary = reconcile_plan(db, feed(row("L1", "Blank Salon", street="14 QUEEN ST W")))
        assert summary["updated"] == 1


def test_a_conflicting_postal_code_does_not_replace_a_toronto_address():
    with session() as db:
        imported(db, feed(row("L1", "Salon"), row("L2", "Other Salon", street="20 BAY ST")))
        conflict = feed(row("L1", "Salon", street="14 QUEEN ST W", postal="L5B 3C1"),
                        row("L1", "Salon", street="14 QUEEN ST W", postal="L5B 3C1"))
        assert conflict.conflicting_geography == {"L1": {"L5B 3C1"}}
        assert not conflict.new and not conflict.out_of_area
        changes, summary = reconcile_plan(db, conflict)
        assert changes == []
        assert summary["missing_from_feed"] == 1
        assert db.scalar(select(BusinessModel.address).where(BusinessModel.display_name == "Salon")) == (
            "12 QUEEN ST W, Toronto, ON M5H 2M9"
        )
        assert len(indexed_licence_ids(db, term="personal services", place="Toronto", limit=10)) == 2


def test_guessed_domains_come_from_the_name_and_numbered_companies_have_none():
    from business_index.online_presence import guessed_urls

    urls = guessed_urls(Identity("b", "Levstein & Stern Plumbing Inc."))
    assert "https://levsteinandsternplumbing.ca/" in urls and "https://levsteinsternplumbing.com/" in urls
    assert "https://levstein-stern-plumbing.ca/" in urls
    assert guessed_urls(Identity("b", "1862036 ONTARI0 INC")) == []


def test_a_guessed_domain_proven_by_phone_or_address_is_found_without_any_search():
    search = FakeSearch()
    result = PresenceFinder(search, fetch=fake_fetch).find(IDENTITY)
    [page] = result.confirmed
    assert (page.url, page.kind, page.via) == ("https://joerenovations.ca/", "website", "guess")
    assert search.queries == [] and result.search_calls == 0 and result.guesses_read == 1

    # Without a search tool only guesses are tried; a guess that doesn't answer adds nothing.
    other = Identity("b2", "Nobody Here Renovations", "1 Bay St", "M5J 2T3", "4165550000")
    result = PresenceFinder(None, fetch=fake_fetch).find(other)
    assert result.found == [] and result.search_calls == 0 and result.guesses_read == 0


def test_a_guess_only_preview_never_stores_nothing_found():
    with session() as db:
        imported(db, feed(row("G1", "Nobody Here Salon")))
        out = io.StringIO()
        run_preview(db, PresenceFinder(None, fetch=fake_fetch), 10, out)
        [record] = map(json.loads, out.getvalue().splitlines())
        assert record["outcome"] == "not_guessed"
        record["reviewed"] = True
        assert apply_reviewed(db, [record])["left_for_retry"] == 1


def test_the_ai_judge_can_drop_a_matching_page_only_with_a_quote_from_it():
    from business_index.online_presence import PresenceAnswer

    def finder(answer=None, error=None):
        def judge(*, record, page):
            assert record["name"] == "Joe Renovations" and page["matched_on"] == ["name", "phone"]
            if error:
                raise error
            return answer
        return PresenceFinder(None, fetch=fake_fetch, judge=judge)

    moved = PresenceAnswer(same_business="no", kind="website", reason="Another company",
                           quote="Joe Renovations. Call (416) 555-0131")
    result = finder(moved).find(IDENTITY)
    assert result.found == [] and result.judge_rejected[0]["reason"] == "Another company"
    # A "no" whose quote isn't on the page can't drop it: the code's match stands, marked unknown.
    invented = PresenceAnswer(same_business="no", reason="Closed", quote="Permanently closed")
    [page] = finder(invented).find(IDENTITY).found
    assert page.judged == "unknown" and page.kind == "website"
    # A "yes" decides the kind of page on a site code doesn't know.
    listing = PresenceAnswer(same_business="yes", kind="listing", reason="A directory entry",
                             quote="Joe Renovations")
    [page] = finder(listing).find(IDENTITY).found
    assert (page.judged, page.kind) == ("yes", "listing")
    # A failed AI call leaves the code's answer.
    [page] = finder(error=RuntimeError("down")).find(IDENTITY).found
    assert (page.judged, page.kind) == ("unknown", "website")
