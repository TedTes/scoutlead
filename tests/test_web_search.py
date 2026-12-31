"""Web search: swappable providers, and turning results into businesses by checking each site."""

from types import SimpleNamespace

import httpx
import pytest

from app.config import Settings
from campaign_sources.schemas import CampaignSourceMode, CampaignSourceRead, CampaignSourceSlot
from tools import source_adapters
from tools.discovery import public_web
from tools.discovery.public_web import screen_web_results
from tools.search import SearchTool
from tools.search_result import SearchResult
from tools.source_adapters import ConfiguredSearchAdapter
from tools.web_search import WEB_SEARCH_PROVIDERS, BraveSearch, TavilySearch


def result(url, title="A result"):
    return SearchResult(title=title, url=url, source="test")


def page(body: str, title: str = "") -> bytes:
    return f"<html><head><title>{title}</title></head><body>{body}</body></html>".encode()


@pytest.fixture
def sites(monkeypatch):
    """Homepages by host; every fetch is recorded."""
    pages: dict[str, bytes] = {}
    visited: list[str] = []

    def fake_fetch(url, **_kwargs):
        visited.append(url)
        parsed = httpx.URL(url)
        host = parsed.host.removeprefix("www.")
        key = host if parsed.path in {"", "/"} else f"{host}{parsed.path}"
        return (pages[key], url) if key in pages else None

    monkeypatch.setattr(public_web, "fetch_public_content", fake_fetch)
    return SimpleNamespace(pages=pages, visited=visited)


# --- Providers ----------------------------------------------------------------------------------------


def test_brave_reads_the_next_page_with_an_offset(monkeypatch):
    urls = []

    def fake_get(url, **_kwargs):
        urls.append(url)
        return httpx.Response(200, request=httpx.Request("GET", url),
                              json={"web": {"results": [{"title": "Shop", "url": "https://shop.ca/"}]}})

    monkeypatch.setattr(httpx, "get", fake_get)
    brave = BraveSearch(api_key="key")
    assert [row.url for row in brave.search("home decor shop", limit=20, page=1)] == ["https://shop.ca/"]
    assert "offset=1" in urls[0] and "count=20" in urls[0]
    brave.search("home decor shop", limit=20)
    assert "offset" not in urls[1]


def test_a_provider_without_paging_returns_nothing_for_later_pages_without_calling_it(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("Tavily has no second page to ask for"))
    assert TavilySearch(api_key="key").search("florist", limit=10, page=1) == []
    assert SearchTool(provider="tavily", api_key="key").supports_paging is False
    assert SearchTool(provider="brave", api_key="key").supports_paging is True


def test_a_new_provider_is_one_registered_class(monkeypatch):
    class OtherSearch:
        name = "other"
        supports_paging = True

        def __init__(self, *, api_key, endpoint=None, timeout_seconds=20.0):
            self.api_key = api_key

        def search(self, query, *, limit, page=0):
            return [result(f"https://example{page}.ca/", title=query)]

    monkeypatch.setitem(WEB_SEARCH_PROVIDERS, "other", OtherSearch)
    tool = SearchTool(provider="other", api_key="key")
    assert tool.is_configured and tool.supports_paging
    assert [row.url for row in tool.lookup("bakery")] == ["https://example0.ca/"]
    assert Settings(search_provider="other").search_provider == "other"


def test_the_setting_refuses_an_unknown_provider():
    with pytest.raises(ValueError):
        Settings(search_provider="nonexistent")


# --- Site checks --------------------------------------------------------------------------------------


def test_a_deep_page_leads_to_its_homepage_and_a_site_without_structured_data_counts_on_name_and_contact(sites):
    sites.pages["oldfaithfulshop.com"] = page(
        '<a href="tel:+14165550100">Call us</a> Toronto, Canada', title="Old Faithful Shop | Home")
    businesses, counts = screen_web_results(
        [result("https://oldfaithfulshop.com/products/teapot")], location="", country="CA")
    assert sites.visited == ["https://oldfaithfulshop.com/"]
    shop, = businesses
    assert shop.title == "Old Faithful Shop"
    assert shop.raw["business_proof"] == "site_contact" and shop.raw["location_confirmed"] is True
    assert counts["accepted"] == 1


def test_lists_articles_and_directories_are_not_businesses(sites):
    sites.pages["shopdirectory.ca"] = page("".join(
        f'<a href="https://shop{number}.ca/">Shop {number}</a>' for number in range(40)) + " 416-555-0100",
        title="Canadian shops")
    sites.pages["nocontact.ca"] = page("Beautiful things", title="Nice Things")
    businesses, counts = screen_web_results([
        result("https://magazine.ca/top-10-boutiques", title="Top 10 boutiques in Canada"),
        result("https://news.ca/news/boutiques"),
        result("https://www.etsy.com/shop/maker"),
        result("https://shopdirectory.ca/"),
        result("https://nocontact.ca/"),
    ], location="", country="CA")
    assert businesses == []
    # Only the two sites are opened (with the usual contact addresses tried for the one showing none).
    assert sites.visited == ["https://shopdirectory.ca/", "https://nocontact.ca/", "https://nocontact.ca/contact",
                             "https://nocontact.ca/pages/contact", "https://nocontact.ca/contact-us"]
    assert (counts["list_or_article"], counts["not_a_business_site"], counts["not_a_business"]) == (3, 1, 1)


def test_a_city_search_needs_the_city_on_the_site(sites):
    sites.pages["torontoflorist.ca"] = page("Visit us at 1 King St, Toronto. info@torontoflorist.ca",
                                            title="Toronto Florist")
    sites.pages["calgaryflorist.ca"] = page("Visit us in Calgary. info@calgaryflorist.ca", title="Calgary Florist")
    businesses, counts = screen_web_results(
        [result("https://torontoflorist.ca/"), result("https://calgaryflorist.ca/")],
        location="Toronto, Ontario", country="CA")
    assert [item.title for item in businesses] == ["Toronto Florist"]
    assert businesses[0].geography == "Toronto, Ontario"
    assert counts["wrong_location"] == 1


def test_a_country_search_keeps_unclear_sites_marked_and_drops_ones_in_another_country(sites):
    sites.pages["unclear.com"] = page("Hand-made candles. hello@unclear.com", title="Unclear Candles")
    sites.pages["usshop.com"] = page(
        '<script type="application/ld+json">{"@type":"Store","name":"US Shop","url":"https://usshop.com/",'
        '"address":{"addressCountry":"US"}}</script>', title="US Shop")
    businesses, counts = screen_web_results(
        [result("https://unclear.com/"), result("https://usshop.com/")], location="", country="CA")
    unclear, = businesses
    assert unclear.raw["location_confirmed"] is False and unclear.geography is None
    assert (counts["location_unconfirmed"], counts["wrong_location"]) == (1, 1)


def test_a_second_page_skips_sites_already_judged(sites):
    sites.pages["shop.ca"] = page("info@shop.ca", title="Shop")
    seen: set[str] = set()
    screen_web_results([result("https://shop.ca/")], location="", country="CA", seen=seen)
    businesses, counts = screen_web_results([result("https://shop.ca/about")], location="", country="CA", seen=seen)
    assert businesses == [] and counts["duplicate"] == 1 and sites.visited == ["https://shop.ca/"]


# --- Adapter ------------------------------------------------------------------------------------------


class FakeSearchTool:
    is_configured = True

    def __init__(self, pages, *, supports_paging):
        self.pages = pages
        self.supports_paging = supports_paging
        self.calls = []

    def search(self, *, query, limit, page=0, **_):
        self.calls.append(page)
        return self.pages[page] if page < len(self.pages) else []


def _run(tool, monkeypatch, limit=3):
    monkeypatch.setattr(source_adapters, "ProductRead", SimpleNamespace(model_validate=lambda data: data))
    monkeypatch.setattr(source_adapters, "CampaignRead", SimpleNamespace(model_validate=lambda data: data))
    source = CampaignSourceRead(
        id="source_1", campaign_id="campaign_1", slot=CampaignSourceSlot.DISCOVERY,
        provider_id="configured_search", mode=CampaignSourceMode.ACCUMULATE,
        input={"query": "home decor shop Canada", "verified_businesses": True, "location": "", "country": "CA"},
        config={"limit": limit}, priority=10, enabled=True,
        created_at="2026-12-23T00:00:00Z", updated_at="2026-12-23T00:00:00Z",
    )
    return ConfiguredSearchAdapter(tool).run(source, {"product": {}, "campaign": {}})


def test_the_adapter_reads_another_page_when_the_first_has_too_few_businesses(sites, monkeypatch):
    for name in ("one", "two", "three"):
        sites.pages[f"{name}.ca"] = page(f"info@{name}.ca", title=name.title())
    first = [result("https://one.ca/")] + [result(f"https://magazine.ca/best-{n}") for n in range(19)]
    second = [result("https://two.ca/"), result("https://three.ca/")]
    tool = FakeSearchTool([first, second], supports_paging=True)
    outcome = _run(tool, monkeypatch)
    assert tool.calls == [0, 1]
    assert [row["title"] for row in outcome.data] == ["One", "Two", "Three"]
    assert outcome.raw["screening"]["pages"] == 2
    assert outcome.raw["screening"]["list_or_article"] == 19


def test_the_adapter_asks_once_when_the_provider_cannot_page(sites, monkeypatch):
    sites.pages["one.ca"] = page("info@one.ca", title="One")
    tool = FakeSearchTool([[result("https://one.ca/")] * 20], supports_paging=False)
    outcome = _run(tool, monkeypatch)
    assert tool.calls == [0] and len(outcome.data) == 1


def test_business_pages_and_names_that_look_like_lists_are_still_checked(sites):
    sites.pages["cleanpressure.ca"] = page("info@cleanpressure.ca", title="Clean Pressure | Pressure washing")
    sites.pages["bestbuy.ca"] = page("info@bestbuy.ca", title="Best Buy Canada")
    sites.pages["topnotch.ca"] = page("info@topnotch.ca", title="Top Notch Plumbing")
    businesses, counts = screen_web_results([
        result("https://cleanpressure.ca/pressure-washing"),
        result("https://bestbuy.ca/best-sellers", title="Best Buy Canada"),
        result("https://topnotch.ca/", title="Top Notch Plumbing"),
        result("https://magazine.ca/10-best-plumbers-toronto"),
        result("https://guide.ca/plumbers", title="The best plumbing companies near Toronto"),
        result("https://plumbing.ca/press/award"),
    ], location="", country="CA")
    assert [item.title for item in businesses] == ["Clean Pressure", "Best Buy Canada", "Top Notch Plumbing"]
    assert counts["list_or_article"] == 3


def test_magazines_and_news_sites_are_not_businesses(sites):
    sites.pages["ellecanada.com"] = page("info@ellecanada.com Canada",
                                         title="ELLE Canada Magazine | Beauty, Fashion and Lifestyle")
    sites.pages["deals.ca"] = page(
        '<script type="application/ld+json">{"@type":["NewsMediaOrganization","Organization"],"name":"Deals",'
        '"url":"https://deals.ca/"}</script> info@deals.ca', title="Deals")
    businesses, counts = screen_web_results(
        [result("https://ellecanada.com/"), result("https://deals.ca/")], location="", country="CA")
    assert businesses == [] and counts["media"] == 2


def test_a_site_in_another_country_is_not_in_a_canada_search(sites):
    sites.pages["tourist.fr"] = page("hello@tourist.fr", title="Tourist")
    sites.pages["studio.io"] = page("hello@studio.io", title="Studio")
    businesses, counts = screen_web_results(
        [result("https://tourist.fr/"), result("https://studio.io/")], location="", country="CA")
    assert [item.title for item in businesses] == ["Studio"] and counts["wrong_location"] == 1


def test_the_contact_page_is_read_when_the_homepage_shows_no_contact(sites):
    sites.pages["quietshop.ca"] = page('<a href="/pages/contact">Contact</a> Handmade gifts', title="Quiet Shop")
    sites.pages["quietshop.ca/pages/contact"] = page(
        '<a href="mailto:hello@quietshop.ca">Email</a> <a href="mailto:dev@webagency.com">Site by</a> 613-555-0199')
    shop, = screen_web_results([result("https://quietshop.ca/")], location="", country="CA")[0]
    assert sites.visited == ["https://quietshop.ca/", "https://quietshop.ca/pages/contact"]
    assert shop.contact_email == "hello@quietshop.ca" and shop.raw["phone"] == "613-555-0199"


def test_an_email_that_is_not_the_businesss_own_is_left_out(sites):
    sites.pages["bakery.ca"] = page('<a href="mailto:dev@webagency.com">Site by</a> 613-555-0199', title="Bakery")
    sites.pages["florist.ca"] = page('<a href="mailto:florist.owner@gmail.com">Email us</a>', title="Florist")
    bakery, florist = screen_web_results(
        [result("https://bakery.ca/"), result("https://florist.ca/")], location="", country="CA")[0]
    assert bakery.contact_email is None and florist.contact_email == "florist.owner@gmail.com"


def test_names_escaped_twice_read_normally(sites):
    sites.pages["ellesboutique.ca"] = (
        b'<html><head><meta property="og:site_name" content="Elle&amp;#39;s Boutique"></head>'
        b'<body>info@ellesboutique.ca</body></html>')
    shop, = screen_web_results([result("https://ellesboutique.ca/")], location="", country="CA")[0]
    assert shop.title == "Elle's Boutique"


def _name(html: str, host: str):
    from bs4 import BeautifulSoup
    return public_web._site_name(BeautifulSoup(html, "html.parser"), host)


def test_the_name_is_the_part_of_a_title_that_matches_the_sites_address():
    assert _name(
        "<head><title>Zenfolio | Boa Solutions - Mir Lada - equipment and studio rentals for film, video, "
        "photography in Toronto</title></head>", "mirlada.zenfolio.com",
    ) == "Mir Lada"
    assert _name(
        '<head><meta property="og:site_name" content="Avangard Photography Toronto Wedding Photographer | We are '
        'wedding visual narrators, dedicated to capturing every moment"><script type="application/ld+json">'
        '{"@type": "Organization", "name": "Avangard Photography", "url": "https://www.avangardphoto.com/blog/"}'
        "</script></head>", "avangardphoto.com",
    ) == "Avangard Photography"


def test_a_descriptive_title_gives_way_to_the_name_the_page_shows_or_the_address_spells():
    page = "<head><title>Wedding Photographers Toronto</title></head><body><footer>© 2026 Calin</footer></body>"
    assert _name(page, "bycalin.com") == "Calin"
    assert _name("<head><title>Toronto Photographer - Architecture</title></head>", "christopher-dew.com") \
        == "Christopher Dew"


def test_a_partial_match_on_the_address_does_not_cut_a_name_short():
    page = ("<head><title>Christopher Luk Photography</title></head>"
            "<body><p>Chris shoots portraits</p></body>")
    assert _name(page, "chrisluk.com") == "Christopher Luk Photography"


def test_the_sites_own_branding_wins_over_a_name_spelled_from_its_address():
    page = '<head><meta property="og:site_name" content="Cedar Studio"><title>Cedar Studio</title></head>'
    assert _name(page, "north-wind-photo.example") == "Cedar Studio"


def test_words_from_separate_parts_of_the_page_never_form_a_name():
    page = ("<head><title>Portraits and Weddings</title></head>"
            "<body><p>Book with Christopher today.</p><p>Dew drops at sunrise.</p></body>")
    assert _name(page, "christopherdew.com") == "Portraits and Weddings"
    page = "<head><title>Portraits</title></head><body><footer>© 2026 Christopher Dew</footer></body>"
    assert _name(page, "christopherdew.com") == "Christopher Dew"


def test_a_name_in_the_pages_text_never_overrides_the_sites_own_branding():
    page = ('<head><meta property="og:site_name" content="Cedar Studio"><title>Cedar Studio</title></head>'
            "<body><p>We used Oak Studio for the photos last year.</p></body>")
    assert _name(page, "oakstudio.example") == "Cedar Studio"


def test_a_business_logo_is_used_before_guessing_a_name_from_the_domain(sites):
    sites.pages["north-wind-photo.ca"] = page(
        '<header><img src="/logo.svg" alt="Cedar Studio"></header>'
        '<p>Call 416-555-0199 for more information.</p>',
        title="Toronto Wedding Photography",
    )
    studio, = screen_web_results(
        [result("https://north-wind-photo.ca/")], location="", country="CA",
    )[0]
    assert studio.title == "Cedar Studio"
    assert _name('<img src="/logo.svg" alt="Company logo">', "north-wind-photo.ca") == "North Wind Photo"


def test_logo_tagline_does_not_override_the_business_name_in_the_domain(sites):
    sites.pages["christopher-dew.com"] = page(
        '<header><img src="/logo.svg" alt="Toronto Photographer - Architecture, Interior Design"></header>'
        '<p>Call 416-555-0199 for more information.</p>',
        title="Toronto Photographer - Architecture",
    )
    studio, = screen_web_results(
        [result("https://christopher-dew.com/")], location="", country="CA",
    )[0]
    assert studio.title == "Christopher Dew"
