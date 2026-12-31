"""A search run reads each business's website against the search: what it is, and the filters written in words."""

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from business_index.fit_check import (
    AIFilterAnswer, AIFitAnswer, AIQuoteReview, AIQuoteReviews, FitChecker, quote_on_page, website_key,
)
from db.models import LeadModel, RunPipelineEventModel
from db.session import create_database
from leads.schemas import LeadRead
from products.schemas import BasicProductCreate
from products.service import ProductService
from search_specs.check import check_spec, resolve_place
from search_specs.schemas import SearchSpec, SpecAudience, SpecSignal
from shared.errors import ConfigurationError
from tests.test_search_run_sourcing import ClinicWebsites, MapListings, _facts_registry, _run_search

PAGES = {
    "https://bloorsmiles.example": "Bloor Smiles Dental. Family dentistry on Bloor. Booking is by phone only: 416 555 0101.",
    "https://annexdental.example": "Annex Smile Week 2026 - Toronto's biggest dental trade show. Buy tickets.",
}
CRITERIA = [{"id": "phone-only", "label": "Books by phone only", "evidence_needed": "Says booking is by phone only"}]


def fake_fetch(url, **_):
    text = PAGES.get(url)
    return (f"<html><body>{text}</body></html>".encode(), url) if text else None


class FakeJudge:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, *, context, page_text):
        self.calls.append(context)
        for marker, answer in self.answers.items():
            if marker in page_text:
                return answer
        return AIFitAnswer(business="unknown")


def review_supporting_quotes(*, candidates, page_text):
    return AIQuoteReviews(reviews=[
        AIQuoteReview(id=item["id"], required_state="present", observed_state="present")
        for item in candidates
    ])


@pytest.mark.parametrize(("label", "quote", "observed", "status"), [
    ("Needs a booking system", "Book Now: Choose your date and pay online", "present", "contradicted"),
    ("Needs a booking system", "Book Now", "unknown", "unknown"),
    ("Needs a booking system", "Check Availability", "unknown", "unknown"),
    ("Needs social media integration", "Follow Us", "unknown", "unknown"),
    ("Needs a booking system", "obtaining your tourist visa", "unknown", "unknown"),
    ("Needs a portfolio", "Gallery", "unknown", "unknown"),
    ("Needs a portfolio", "Browse our completed projects in the gallery", "present", "contradicted"),
    ("Outdated website", "Copyright 2013-2014", "unknown", "unknown"),
    ("Needs a booking system", "Call to book", "unknown", "unknown"),
    ("Needs a booking system", "Online bookings are unavailable", "absent", "verified"),
])
def test_website_filter_uses_independent_quote_review(label, quote, observed, status):
    criteria = [{"id": "filter", "label": label}]
    answer = AIFitAnswer(business="yes", filters=[AIFilterAnswer(id="filter", answer="met", quote=quote)])

    def review(*, candidates, page_text):
        assert candidates == [{"id": "filter", "filter": label, "shown_by": None, "quote": quote}]
        assert quote in page_text
        return AIQuoteReviews(reviews=[
            AIQuoteReview(id="filter", required_state="absent", observed_state=observed),
        ])

    checker = FitChecker(FakeJudge({quote: answer}), quote_reviewer=review,
                         fetch=lambda url, **_: (f"<p>{quote}</p>".encode(), url))
    result = checker.check([("a", "https://example.com")], context={}, criteria=criteria)["a"]
    finding, = result.findings
    assert finding["status"] == status
    assert finding["value"] == (None if status == "unknown" else quote)


def test_a_failed_quote_review_keeps_the_business_and_leaves_the_filter_unconfirmed():
    answer = AIFitAnswer(business="yes", filters=[
        AIFilterAnswer(id="phone-only", answer="met", quote="Booking is by phone only"),
    ])

    def unavailable(**_):
        raise ConfigurationError("No reviewer")

    checker = FitChecker(FakeJudge({"Bloor Smiles": answer}), quote_reviewer=unavailable, fetch=fake_fetch)
    result = checker.check([("a", "https://bloorsmiles.example")], context={}, criteria=CRITERIA)["a"]
    assert result.checked and not result.rejected_reason
    assert result.findings[0]["status"] == "unknown"


def test_unreviewed_legacy_website_evidence_is_hidden_from_the_lead_summary():
    from business_index.evidence import current_buyer_findings, lead_evidence, summarize

    website = {"label": "Needs a booking system", "status": "verified", "value": "Book Now", "source": "website"}
    registry = {"label": "Listed in a business directory", "status": "verified", "value": True, "source": "public_list"}
    findings = [website, registry]
    summary = summarize(findings)
    assert summary["why"] == website["label"]
    assert lead_evidence([{"evidence": summary, "buyer_match": findings}])["why"] == registry["label"]
    assert [item["status"] for item in current_buyer_findings(findings)] == ["unknown", "verified"]
    assert website["status"] == "verified"


def test_an_answer_counts_only_with_a_quote_from_the_page():
    judge = FakeJudge({
        "Bloor Smiles": AIFitAnswer(business="yes", filters=[
            AIFilterAnswer(id="phone-only", answer="met", quote="Booking is by phone only")]),
        "Smile Week": AIFitAnswer(business="no", reason="A trade show", quote="biggest dental trade show",
                                  filters=[AIFilterAnswer(id="phone-only", answer="met", quote="Book online now")]),
    })
    results = FitChecker(judge, quote_reviewer=review_supporting_quotes, fetch=fake_fetch).check(
        [("a", "https://bloorsmiles.example"), ("b", "https://annexdental.example"), ("c", None)],
        context={}, criteria=CRITERIA,
    )
    assert results["a"].rejected_reason is None
    assert results["a"].findings[0]["status"] == "verified" and results["a"].findings[0]["value"] == "Booking is by phone only"
    assert results["b"].rejected_reason == "A trade show"
    assert results["b"].findings[0]["status"] == "unknown"  # The quote isn't on the page.
    assert not results["c"].checked and results["c"].findings[0]["status"] == "unknown"  # No website to read.


def test_a_no_without_a_quote_keeps_the_business():
    judge = FakeJudge({"Smile Week": AIFitAnswer(business="no", reason="Looks like an event", quote="made up words")})
    result = FitChecker(judge, fetch=fake_fetch).check([("b", "https://annexdental.example")], context={}, criteria=[])
    assert result["b"].checked and result["b"].rejected_reason is None


def test_partial_words_cannot_reject_a_business_or_verify_a_filter():
    judge = FakeJudge({
        "Smile Week": AIFitAnswer(
            business="no", reason="An event", quote="dental trade sho",
            filters=[AIFilterAnswer(id="phone-only", answer="met", quote="uy tickets")],
        ),
    })
    result = FitChecker(judge, fetch=fake_fetch).check(
        [("b", "https://annexdental.example")], context={}, criteria=CRITERIA,
    )["b"]
    assert result.checked and result.rejected_reason is None
    assert result.findings[0]["status"] == "unknown"


def test_quote_matches_complete_words_in_order():
    assert quote_on_page("Café de Paris", "Welcome to CAFE\u0301 — de Paris!")
    assert not quote_on_page("retail shop", "Some retailers shop here.")
    assert not quote_on_page("retail shop", "Visit our retail clothing shop.")
    assert not quote_on_page("retail shop", "This shop offers retail prices.")


def test_a_missing_model_stops_the_checks_and_keeps_everything():
    calls = []

    def judge(**_):
        calls.append(1)
        raise ConfigurationError("No model")

    checker = FitChecker(judge, fetch=fake_fetch, parallel=1)
    results = checker.check([("a", "https://bloorsmiles.example"), ("b", "https://annexdental.example")],
                            context={}, criteria=CRITERIA)
    assert len(calls) == 1 and checker.unavailable == "No model"
    assert all(not result.checked and result.rejected_reason is None for result in results.values())


def test_a_word_filter_is_read_from_the_website_instead_of_hidden():
    spec = SearchSpec(country_code="CA", places=[resolve_place("Toronto", "CA")],
                      audiences=[SpecAudience(id="a", label="Dentists", keywords="dentist")],
                      signals=[SpecSignal(id="s1", label="Books by phone only", mode="preferred")])
    from tests.test_search_specs import registry

    signal = check_spec(spec, registry()).signals[0]
    assert not signal.verifiable and signal.read_from_website


def test_a_run_drops_what_isnt_the_business_searched_for_and_shows_the_filter_it_met(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    judge = FakeJudge({
        "Bloor Smiles": AIFitAnswer(business="yes", filters=[
            AIFilterAnswer(id="s1", answer="met", quote="Booking is by phone only")]),
        "Smile Week": AIFitAnswer(business="no", reason="A dental trade show, not a clinic",
                                  quote="biggest dental trade show"),
    })
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:fit").create(
            BasicProductCreate(product_name="Online booking for clinics"))
        signal = SpecSignal(id="s1", label="Books by phone only", mode="preferred",
                            evidence_needed="Says booking is by phone only")
        run = _run_search(monkeypatch, session, product, ClinicWebsites(), providers, limit=10, signals=[signal],
                          fit_checker=FitChecker(judge, quote_reviewer=review_supporting_quotes, fetch=fake_fetch))

        assert run.source_inputs["website_criteria"] == [
            {"id": "s1", "label": "Books by phone only", "evidence_needed": "Says booking is by phone only"}]
        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        assert [lead.company_name for lead in leads] == ["Bloor Smiles Dental"]
        match = LeadRead.model_validate(leads[0]).buyer_match
        assert [(item.label, item.status, item.value, item.source) for item in match] == [
            ("Books by phone only", "verified", "Booking is by phone only", "website")]
        assert judge.calls[0]["product_sold_to_these_businesses"]["name"] == "Online booking for clinics"
        assert judge.calls[0]["filters"] == [
            {"id": "s1", "filter": "Books by phone only", "shown_by": "Says booking is by phone only"}]
        dropped = session.scalar(select(RunPipelineEventModel).where(
            RunPipelineEventModel.campaign_id == run.id, RunPipelineEventModel.status == "rejected"))
        assert dropped.reason == "A dental trade show, not a clinic"


def test_a_not_met_answer_needs_a_quote_from_the_page_too():
    judge = FakeJudge({"Bloor Smiles": AIFitAnswer(business="yes", filters=[
        AIFilterAnswer(id="phone-only", answer="not_met", quote="Book online in seconds")])})
    result = FitChecker(judge, fetch=fake_fetch).check([("a", "https://bloorsmiles.example")],
                                                      context={}, criteria=CRITERIA)
    assert result["a"].findings[0]["status"] == "unknown"


class TwoQueries(ClinicWebsites):
    """Every query returns the same two sites, as two search phrases often do."""


def _two_audiences():
    return {"audiences": [SpecAudience(id="a", label="Dentists", keywords="dentists"),
                          SpecAudience(id="b", label="Dental clinics", keywords="dental clinics")]}


def test_a_business_dropped_once_stays_dropped_when_another_query_finds_it(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    judge = FakeJudge({
        "Bloor Smiles": AIFitAnswer(business="yes"),
        "Smile Week": AIFitAnswer(business="no", reason="A trade show", quote="biggest dental trade show"),
    })
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:twice").create(
            BasicProductCreate(product_name="Clinic software"))
        adapter = TwoQueries()
        run = _run_search(monkeypatch, session, product, adapter, providers, limit=10,
                          spec_extra=_two_audiences(), fit_checker=FitChecker(judge, fetch=fake_fetch))
        assert len(adapter.calls) == 2
        names = session.scalars(select(LeadModel.company_name).where(LeadModel.campaign_id == run.id)).all()
        assert names == ["Bloor Smiles Dental"]


def test_a_business_shown_to_meet_a_website_filter_gets_the_room_first(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    pages = {"https://bloorsmiles.example": "Bloor Smiles Dental. Book online in seconds.",
             "https://annexdental.example": "Annex Family Dentistry. Booking is by phone only an appointment."}

    def fetch(url, **_):
        return (f"<p>{pages[url]}</p>".encode(), url) if url in pages else None

    judge = FakeJudge({
        "Bloor Smiles": AIFitAnswer(business="yes"),
        "Annex Family": AIFitAnswer(business="yes", filters=[
            AIFilterAnswer(id="s1", answer="met", quote="Booking is by phone only")]),
    })
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:room").create(
            BasicProductCreate(product_name="Online booking for clinics"))
        signal = SpecSignal(id="s1", label="Books by phone only", mode="preferred")
        run = _run_search(monkeypatch, session, product, ClinicWebsites(), providers, limit=1, signals=[signal],
                          fit_checker=FitChecker(judge, quote_reviewer=review_supporting_quotes, fetch=fetch))
        names = session.scalars(select(LeadModel.company_name).where(LeadModel.campaign_id == run.id)).all()
        assert names == ["Annex Family Dentistry"]


@pytest.mark.parametrize("long_redirect", [False, True])
def test_what_a_business_is_is_saved_once_and_reused_by_another_product(monkeypatch, long_redirect):
    from db.models import BusinessAttributeModel

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    judge = FakeJudge({
        "Bloor Smiles": AIFitAnswer(business="yes", kind="family dental practice", quote="Family dentistry on Bloor"),
        "Smile Week": AIFitAnswer(business="no", reason="A trade show", kind="dental trade show",
                                  quote="biggest dental trade show"),
        "dental trade show": AIFitAnswer(business="no", reason="A trade show", quote="biggest dental trade show"),
    })
    fetched = []
    bloor_url = "https://bloorsmiles.example"
    final_url = f"{bloor_url}/?ref={'a' * 1100}" if long_redirect else bloor_url

    def fetch(url, **kwargs):
        fetched.append(url)
        result = fake_fetch(url, **kwargs)
        if url == bloor_url and result:
            return result[0], final_url
        return result

    with Session(engine, expire_on_commit=False) as session:
        products = ProductService(session, workspace_id="workspace:kind")
        _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Clinic software")),
                    ClinicWebsites(), providers, limit=10, fit_checker=FitChecker(judge, fetch=fetch))
        kinds = {fact.value_text: fact for fact in session.scalars(select(BusinessAttributeModel).where(
            BusinessAttributeModel.attribute_key == "website_business_kind"))}
        assert set(kinds) == {"family dental practice", "dental trade show"}
        bloor_kind = kinds["family dental practice"]
        assert all(len(fact.evidence_hash) == 64 for fact in kinds.values())
        assert bloor_kind.source_url == bloor_url
        if long_redirect:
            assert bloor_kind.evidence["page_url"] == final_url
        assert len(fetched) == 2

        # Another product's search reads the saved answer instead of the site, and still drops the trade show.
        fetched.clear()
        run = _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Dental supplies")),
                          ClinicWebsites(), providers, limit=10, request_id="second-run",
                          fit_checker=FitChecker(judge, fetch=fetch))
        assert fetched == []
        names = session.scalars(select(LeadModel.company_name).where(LeadModel.campaign_id == run.id)).all()
        assert names == ["Bloor Smiles Dental"]
        event = session.scalar(select(RunPipelineEventModel).where(
            RunPipelineEventModel.campaign_id == run.id,
            RunPipelineEventModel.business_id == bloor_kind.business_id,
            RunPipelineEventModel.event_type == "website_read",
        ))
        assert event.item_key == (bloor_kind.business_id if long_redirect else final_url)
        assert event.response_payload["page_url"] == final_url


def test_a_business_the_run_had_no_room_to_read_waits_like_an_unchecked_one():
    from types import SimpleNamespace

    from business_index.refresh import BusinessIndexRefreshService

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    with Session(engine) as session:
        service = BusinessIndexRefreshService(session=session, registry=None, campaigns=None, auditor=None,
                                              embedding=None)
        service.fit_checker = FitChecker(FakeJudge({}), fetch=fake_fetch)
        service._fit_findings = {"run": {"read": [{"status": "verified"}]}}
        run = SimpleNamespace(id="run", source_inputs={"buyer_criteria": [], "website_criteria": CRITERIA})
        assert service._preference_shortfall(run, ["read", "not-read"]) == {"not-read": (0, 1)}


def test_only_businesses_with_websites_use_the_vetting_cap(monkeypatch):
    from types import SimpleNamespace

    from business_index.refresh import BusinessIndexRefreshService
    from db.models import BusinessModel
    from shared.utils import utcnow

    monkeypatch.setattr("business_index.refresh.FIT_CHECK_LIMIT", 1)
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    fetched = []

    def failed_fetch(url, **_):
        fetched.append(url)
        return None

    with Session(engine) as session:
        now = utcnow()
        session.add_all([
            BusinessModel(id=name, display_name=name, normalized_name=name, website_url=url,
                          first_seen_at=now, last_seen_at=now)
            for name, url in [("no-site", None), ("blank-site", " "), ("unreachable", "https://first.example/"),
                              ("over-cap", "https://second.example/")]
        ])
        session.commit()
        service = BusinessIndexRefreshService(session=session, registry=None, campaigns=None, auditor=None,
                                              embedding=None)
        service.fit_checker = FitChecker(FakeJudge({}), fetch=failed_fetch)
        run = SimpleNamespace(id="run", source_inputs={"website_criteria": CRITERIA})
        monkeypatch.setattr(service, "_fit_context", lambda *_: {})

        service._check_fit(run, None, ["no-site"], None, None)
        service._check_fit(run, None, ["blank-site", "unreachable"], None, None)
        service._check_fit(run, None, ["unreachable", "over-cap"], None, None)

        assert fetched == ["https://first.example/"]
        assert service._preference_shortfall(run, ["no-site", "unreachable", "over-cap"]) == {
            "no-site": (0, 1), "unreachable": (0, 1), "over-cap": (0, 1),
        }


@pytest.mark.parametrize(("adapter", "expected_statuses", "fetch_count"), [
    (MapListings, ["unknown"], 0),
    (ClinicWebsites, ["unknown", "verified"], 1),
])
def test_skipped_website_checks_still_show_unverified_filters(monkeypatch, adapter, expected_statuses, fetch_count):
    monkeypatch.setattr("business_index.refresh.FIT_CHECK_LIMIT", 1)
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    judge = FakeJudge({"": AIFitAnswer(business="yes", filters=[
        AIFilterAnswer(id="s1", answer="met", quote="dental"),
    ])})
    signal = SpecSignal(id="s1", label="Website mentions dental services", mode="preferred",
                        evidence_needed="Mentions dental services on the company website")
    fetched = []

    def fetch(url, **kwargs):
        fetched.append(url)
        return fake_fetch(url, **kwargs)

    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:unverified").create(
            BasicProductCreate(product_name="Clinic software"),
        )
        run = _run_search(monkeypatch, session, product, adapter(), providers, limit=10, signals=[signal],
                          fit_checker=FitChecker(judge, quote_reviewer=review_supporting_quotes, fetch=fetch))
        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        findings = [finding for lead in leads for finding in (LeadRead.model_validate(lead).buyer_match or [])
                    if finding.label == signal.label]
        assert sorted(finding.status for finding in findings) == expected_statuses
        assert len(fetched) == fetch_count
        for finding in findings:
            if finding.status == "unknown":
                assert finding.source is None and finding.source_url is None
                assert finding.evidence_needed == signal.evidence_needed


def test_a_saved_answer_is_not_used_once_the_business_has_a_new_website(monkeypatch):
    from db.models import BusinessModel

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    PAGES_WITH_NEW = {**PAGES, "https://annexclinic.example": "Annex Family Dentistry. Cleanings and fillings."}
    judge = FakeJudge({
        "Bloor Smiles": AIFitAnswer(business="yes", kind="dental clinic", quote="Family dentistry on Bloor"),
        "Smile Week": AIFitAnswer(business="no", reason="A trade show", kind="dental trade show",
                                  quote="biggest dental trade show"),
        "dental trade show": AIFitAnswer(business="no", reason="A trade show", quote="biggest dental trade show"),
        "dental clinic": AIFitAnswer(business="yes"),
        "Cleanings and fillings": AIFitAnswer(business="yes", kind="dental clinic", quote="Cleanings and fillings"),
    })
    fetched = []

    def fetch(url, **_):
        fetched.append(url)
        text = PAGES_WITH_NEW.get(url)
        return (f"<p>{text}</p>".encode(), url) if text else None

    with Session(engine, expire_on_commit=False) as session:
        products = ProductService(session, workspace_id="workspace:moved")
        _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Clinic software")),
                    ClinicWebsites(), providers, limit=10, fit_checker=FitChecker(judge, fetch=fetch))
        annex = session.scalar(select(BusinessModel).where(BusinessModel.display_name == "Annex Family Dentistry"))
        annex.website_url = "https://annexclinic.example"
        session.commit()

        fetched.clear()
        run = _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Dental supplies")),
                          ClinicWebsites(), providers, limit=10, request_id="moved-run",
                          fit_checker=FitChecker(judge, fetch=fetch))
        assert fetched == ["https://annexclinic.example"]
        names = sorted(session.scalars(select(LeadModel.company_name).where(LeadModel.campaign_id == run.id)))
        assert names == ["Annex Family Dentistry", "Bloor Smiles Dental"]


def test_a_website_key_normalizes_the_http_request():
    assert website_key("https://Example.com:443#top") == website_key("https://example.com/")
    assert website_key("https://example.com/clinic?x=1#top") == website_key("https://example.com/clinic?x=1")
    assert website_key("") is None
    assert website_key("example.com") is None
    assert website_key("ftp://example.com/clinic") is None
    assert website_key("https://example.com:invalid") is None


@pytest.mark.parametrize("different_url", [
    "http://example.com/clinic?x=1&x=2",
    "https://www.example.com/clinic?x=1&x=2",
    "https://example.com:8080/clinic?x=1&x=2",
    "https://example.com/show?x=1&x=2",
    "https://example.com/clinic/?x=1&x=2",
    "https://example.com/clinic",
    "https://example.com/clinic?x=1",
    "https://example.com/clinic?x=2&x=1",
])
def test_a_different_http_request_gets_a_different_website_key(different_url):
    assert website_key("https://example.com/clinic?x=1&x=2") != website_key(different_url)


def test_a_saved_label_never_counts_as_a_quote_from_the_page():
    from business_index.fit_check import KnownKind

    # The judge quotes the earlier label back; it isn't in the saved page quote, so nothing is dropped.
    judge = FakeJudge({"": AIFitAnswer(business="no", reason="A trade show", quote="dental trade show")})
    checker = FitChecker(judge, fetch=fake_fetch)
    known = {"a": KnownKind("dental trade show", "Annual expo for dentists", "https://annexdental.example")}
    result = checker.check([("a", "https://annexdental.example")], context={}, criteria=[], known=known)
    assert result["a"].checked and result["a"].rejected_reason is None
    assert judge.calls[0]["earlier_read"] == "dental trade show"


@pytest.mark.parametrize("new_url", ["https://annexdental.example/clinic", "https://annexdental.example/?page=clinic"])
def test_a_saved_answer_is_not_used_for_another_page_on_the_same_domain(monkeypatch, new_url):
    from db.models import BusinessModel

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    pages = {**PAGES, new_url: "Annex Family Dentistry. Cleanings and fillings."}
    judge = FakeJudge({
        "Bloor Smiles": AIFitAnswer(business="yes", kind="dental clinic", quote="Family dentistry on Bloor"),
        "Smile Week": AIFitAnswer(business="no", reason="A trade show", kind="dental trade show",
                                  quote="biggest dental trade show"),
        "biggest dental trade show": AIFitAnswer(business="no", reason="A trade show",
                                                 quote="biggest dental trade show"),
        "Cleanings and fillings": AIFitAnswer(business="yes"),
    })
    fetched = []

    def fetch(url, **_):
        fetched.append(url)
        text = pages.get(url)
        return (f"<p>{text}</p>".encode(), url) if text else None

    with Session(engine, expire_on_commit=False) as session:
        products = ProductService(session, workspace_id="workspace:path")
        _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Clinic software")),
                    ClinicWebsites(), providers, limit=10, fit_checker=FitChecker(judge, fetch=fetch))
        annex = session.scalar(select(BusinessModel).where(BusinessModel.display_name == "Annex Family Dentistry"))
        annex.website_url = new_url
        session.commit()

        fetched.clear()
        run = _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Dental supplies")),
                          ClinicWebsites(), providers, limit=10, request_id="path-run",
                          fit_checker=FitChecker(judge, fetch=fetch))
        assert fetched == [new_url]
        names = sorted(session.scalars(select(LeadModel.company_name).where(LeadModel.campaign_id == run.id)))
        assert names == ["Annex Family Dentistry", "Bloor Smiles Dental"]
