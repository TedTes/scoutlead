from types import SimpleNamespace

from business_index.evidence import evidence_order, rank_key, summarize
from business_index.public_lists import (
    AIListRow,
    AIListRows,
    ListRow,
    PublicListReader,
    match_row,
    page_text,
    quote_holds,
    source_criteria,
)


def _finding(label, key, value, operator="equals", **extra):
    return {"label": label, "status": "verified", "key": key, "operator": operator, "value": value,
            "effect": "required", **extra}


# --- labels ---------------------------------------------------------------------------------------


def test_each_kind_of_evidence_gets_its_label():
    assert summarize([_finding("No online booking", "online_booking_present", False)])["label"] == "need"
    assert summarize([_finding("Few reviews", "google_review_count", 8, "less_than")])["label"] == "need"
    assert summarize([_finding("No website", "website_status", "missing")])["label"] == "need"
    assert summarize([_finding("New domain", "domain_age_days", 40, "less_than")])["label"] == "trigger"
    assert summarize([_finding("Won a contract", "public_list.awards", True, event_date="2026-12-01")])["label"] == "trigger"
    assert summarize([_finding("Shows testimonials", "testimonials_present", True)])["label"] == "fit_fact"
    assert summarize([])["label"] == "category"


def test_only_verified_evidence_counts_and_an_excluded_criterion_is_not_fit():
    findings = [
        {**_finding("No online booking", "online_booking_present", False), "status": "unknown"},
        {**_finding("Has a privacy policy", "privacy_policy_present", True), "effect": "excluded"},
    ]
    assert summarize(findings)["label"] == "category"


def test_the_products_main_evidence_type_decides_the_label_and_ranks_first():
    findings = [
        _finding("No online booking", "online_booking_present", False),
        _finding("Won a contract", "public_list.awards", True, event_date="2026-12-01"),
    ]
    assert summarize(findings)["label"] == "need"
    order = evidence_order("trigger")
    assert order == ("trigger", "need", "fit_fact")
    picked = summarize(findings, order)
    assert picked["label"] == "trigger" and picked["why"] == "Won a contract"
    assert picked["kinds"] == ["trigger", "need"]
    assert rank_key({"label": "trigger"}, order) < rank_key({"label": "need"}, order) < rank_key(
        {"label": "category"}, order)
    assert evidence_order("need", "need") == ("need", "trigger", "fit_fact")


# --- public lists ---------------------------------------------------------------------------------


def test_a_row_is_kept_only_when_its_quote_and_name_are_on_the_page():
    text = page_text(b"<html><body><h1>Awards</h1><p>ABC Cleaning Inc. - janitorial services, awarded 2026-11-02</p>"
                     b"<script>ignore()</script></body></html>")
    assert "ignore" not in text
    real = AIListRow(name="ABC Cleaning Inc.", quote="janitorial services, awarded")
    invented = AIListRow(name="ABC Cleaning Inc.", quote="awarded the hospital contract")
    missing_name = AIListRow(name="XYZ Security", quote="janitorial services")
    assert quote_holds(real, text)
    assert not quote_holds(invented, text)
    assert not quote_holds(missing_name, text)


def test_a_public_list_rejects_partial_words_in_the_name_or_quote():
    text = "Annex Dentally — awarded the cleaning contract."

    assert quote_holds(AIListRow(name="ANNEX DENTALLY", quote="dentally, awarded"), text)
    assert not quote_holds(AIListRow(name="Annex Dental", quote="awarded the cleaning contract"), text)
    assert not quote_holds(AIListRow(name="Annex Dentally", quote="awarded the clean"), text)


def test_json_data_is_read_as_text():
    assert "ABC Cleaning" in page_text(b'{"rows": [{"name": "ABC Cleaning"}]}')


def _business(**values):
    return SimpleNamespace(**{"display_name": "", "domain": None, "website_url": None, "phone": None,
                              "address": None, **values})


def _row(**values):
    return ListRow(**{"name": "ABC Cleaning Inc.", "quote": "q", "source_id": "s", "source_name": "S",
                      "source_url": "https://s.example", **values})


def test_rows_match_firmly_on_website_phone_or_name_and_address_and_weakly_on_name_alone():
    business = _business(display_name="ABC Cleaning", domain="abccleaning.example",
                         phone="(416) 555-0101", address="12 King St W, Toronto, ON")
    assert match_row(_row(website="http://www.abccleaning.example/about"), business) == "strong"
    assert match_row(_row(phone="+1 416-555-0101"), business) == "strong"
    assert match_row(_row(address="12 King Street West, Toronto"), business) == "strong"
    assert match_row(_row(), business) == "uncertain"
    assert match_row(_row(address="99 Queen St E"), business) == "uncertain"
    assert match_row(_row(name="XYZ Security"), business) is None


def test_a_dead_url_falls_back_to_web_search_and_invented_rows_are_dropped():
    pages = {"https://found.example/awards": b"<p>ABC Cleaning Inc. won the janitorial contract</p>"}
    fetched = []

    def fetch(url, **_):
        fetched.append(url)
        return (pages[url], url) if url in pages else None

    class Search:
        def __init__(self):
            self.queries = []

        def lookup(self, query, limit=5):
            self.queries.append(query)
            return [SimpleNamespace(url="https://found.example/awards")]

    def extract(*, source, text, context):
        return AIListRows(rows=[
            AIListRow(name="ABC Cleaning Inc.", quote="won the janitorial contract"),
            AIListRow(name="Made Up Ltd.", quote="won the janitorial contract"),
        ])

    search = Search()
    reader = PublicListReader(extract, fetch=fetch, search=search)
    sources = [
        {"id": "a", "name": "City awards", "url": "https://dead.example/x", "filter": "janitorial", "enabled": True},
        {"id": "b", "name": "Switched off", "url": "https://off.example", "enabled": False},
    ]
    rows, reports = reader.read(sources, {"place": "Toronto"})
    assert fetched == ["https://dead.example/x", "https://found.example/awards"]
    assert search.queries == ["City awards janitorial Toronto"]
    assert [row.name for row in rows] == ["ABC Cleaning Inc."]
    assert rows[0].source_url == "https://found.example/awards"
    assert [(report.source_id, report.status, report.rows, report.rejected) for report in reports] == [
        ("a", "read", 1, 1)]


def test_a_dead_url_with_no_search_is_reported_dead():
    reader = PublicListReader(lambda **_: AIListRows(), fetch=lambda url, **_: None)
    rows, reports = reader.read([{"id": "a", "name": "A", "url": "https://dead.example", "enabled": True}], {})
    assert rows == [] and reports[0].status == "dead"


def test_switched_on_lists_become_preferred_criteria():
    spec = {"sources": [
        {"id": "awards", "name": "City awards", "url": "https://a.example", "shows": "Contract winners", "enabled": True},
        {"id": "off", "name": "Off", "url": "https://b.example", "enabled": False},
    ]}
    assert source_criteria(spec) == [{
        "id": "list-awards", "label": "Listed in City awards", "evidence_needed": "Contract winners",
        "effect": "alternative", "required": False,
        "predicate": {"key": "public_list.awards", "operator": "equals", "value": True},
    }]


# --- AI suggestions -------------------------------------------------------------------------------


def test_suggested_lists_are_kept_only_with_web_urls_and_start_switched_off():
    from search_specs.assistant import AIPublicSource, AISuggestions, validate_suggestions
    from search_specs.schemas import SearchSpec
    from search_specs.service import seed_from_suggestions
    from source_providers.registry import SourceProviderRegistry

    registry = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    raw = AISuggestions(
        evidence_main="trigger", evidence_second="trigger",
        public_sources=[
            AIPublicSource(name="Contract awards", url="https://open.example/awards?q=cleaning"),
            AIPublicSource(name="Same again", url="https://open.example/awards?q=cleaning"),
            AIPublicSource(name="Not a web page", url="ftp://files.example/list"),
        ],
    )
    suggestions = validate_suggestions(raw, registry)
    assert suggestions.evidence_main == "trigger" and suggestions.evidence_second is None
    assert [source.name for source in suggestions.public_sources] == ["Contract awards"]

    spec = seed_from_suggestions(SearchSpec(), suggestions)
    assert spec.evidence_main == "trigger"
    assert [(source.name, source.enabled) for source in spec.sources] == [("Contract awards", False)]
