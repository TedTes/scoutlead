"""Turn web search results into businesses: one per site, judged on the site's own homepage.

Works on result URLs and titles only, so it doesn't depend on which search provider found them.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup

from canonical.website_evidence import BLOCKED_WEBSITE_HOSTS
from shared.public_content import fetch_public_content
from tools.search_result import SearchResult


# Sites that list, sell for or write about other businesses: a result there is never the business itself.
NOT_A_BUSINESS_SITE_HOSTS = frozenset(BLOCKED_WEBSITE_HOSTS | {
    "amazon.ca", "amazon.com", "bloomberg.com", "canada411.ca", "clutch.co", "crunchbase.com", "ebay.ca",
    "ebay.com", "etsy.com", "glassdoor.ca", "glassdoor.com", "indeed.com", "medium.com", "pinterest.ca",
    "pinterest.com", "quora.com", "shopify.com", "squarespace.com", "tiktok.com", "tripadvisor.ca",
    "tripadvisor.com", "twitter.com", "wikipedia.org", "wix.com", "x.com", "yellowpages.com", "youtube.com",
    "youtu.be", "zoominfo.com",
})
# Whole path segments only: "/press/" is an article section, "/pressure-washing" is a service page.
ARTICLE_PATH = re.compile(
    r"/(blog|blogs|news|article|articles|guide|guides|magazine|press|stories)(/|$)"
    r"|/(top|best)-\d+(-|/|$)|/\d+-(best|top|great)-",
    re.I,
)
# Ranked or listed businesses, not one business: "Top 10 florists", "Best plumbers in Toronto".
# Business names that start with Best or Top ("Best Buy Canada", "Top Notch Plumbing") don't match.
LIST_TITLE = re.compile(
    r"\b(top|best)\s+\d+\b|^\s*\d+\s+(best|top|great)\b|^\s*(the\s+)?best(\s+[\w&'-]+){1,4}\s+(in|near)\s"
    r"|\bnear me\b|\blist of\b|\bdirectory\b|\bdirectories\b",
    re.I,
)
STRUCTURED_TYPES = {
    "Organization", "Corporation", "LocalBusiness", "ProfessionalService", "HomeAndConstructionBusiness",
    "MedicalBusiness", "Store", "OnlineStore", "OnlineBusiness", "FoodEstablishment", "Restaurant", "Dentist",
    "Plumber", "Electrician", "HVACBusiness", "FinancialService",
}
PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)")
EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
CA_POSTAL_CODE = re.compile(r"\b[ABCEGHJ-NPRSTVXY]\d[A-Z][ -]?\d[A-Z]\d\b", re.I)
GENERIC_TITLE = {"home", "homepage", "home page", "welcome", "index"}
# A homepage linking out to this many other sites is a directory or listing, not one business.
DIRECTORY_OUTBOUND_HOSTS = 30
COUNTRIES = {
    "CA": {"names": {"canada", "ca"}, "tld": ".ca"},
    "US": {"names": {"united states", "usa", "us", "united states of america"}, "tld": ".us"},
}
FETCH_WORKERS = 8
PAGE_BYTES = 1_572_864
# Where small sites usually keep their contact details, tried when the homepage links to none.
CONTACT_PATHS = ("/contact", "/pages/contact", "/contact-us")
CONTACT_LABELS = {"contact", "contact us", "contactez-nous", "nous joindre", "nous contacter"}
# Magazines, blogs and news sites write about businesses; they aren't buyers.
MEDIA_NAME = re.compile(r"\b(magazine|magazines|webzine|blog|newspaper|journal)\b", re.I)
MEDIA_TYPES = {"NewsMediaOrganization", "Periodical", "PublicationIssue", "Blog", "Newspaper"}
# Two-letter domains used worldwide rather than for their country.
GLOBAL_COUNTRY_DOMAINS = {"ai", "co", "fm", "gg", "io", "me", "so", "tv", "ly", "to", "cc", "ws", "sh", "vc"}
PERSONAL_MAIL_DOMAINS = {
    "gmail.com", "outlook.com", "hotmail.com", "hotmail.ca", "live.com", "live.ca", "yahoo.com", "yahoo.ca",
    "icloud.com", "me.com", "videotron.ca", "bell.net", "rogers.com", "shaw.ca", "sympatico.ca", "telus.net",
    "protonmail.com", "proton.me",
}


def verified_web_businesses(rows: list[SearchResult], *, location: str, country: str = "") -> list[SearchResult]:
    return screen_web_results(rows, location=location, country=country)[0]


def screen_web_results(
    rows: Iterable[SearchResult], *, location: str, country: str = "", seen: set[str] | None = None,
) -> tuple[list[SearchResult], Counter]:
    """The businesses among ``rows``, and how many results were dropped at each check.

    ``location`` is the city or province searched ("" for the whole country). ``seen`` holds sites
    already judged in this search, so a second page doesn't count them twice.
    """
    seen = set() if seen is None else seen
    counts: Counter = Counter()
    candidates: list[tuple[SearchResult, str, str]] = []
    for row in rows:
        counts["results"] += 1
        try:
            link = urlsplit(row.url or "")
        except ValueError:
            counts["not_a_business_site"] += 1
            continue
        host = (link.hostname or "").lower().removeprefix("www.")
        if link.scheme not in {"https", "http"} or not host or link.username or link.password or _listed_host(host):
            counts["not_a_business_site"] += 1
            continue
        if host in seen:
            counts["duplicate"] += 1
            continue
        if ARTICLE_PATH.search(link.path) or LIST_TITLE.search(row.title or ""):
            counts["list_or_article"] += 1
            continue
        seen.add(host)
        homepage = link._replace(path="/", query="", fragment="").geturl()
        candidates.append((row, host, homepage))

    def judge(candidate):
        _, host, homepage = candidate
        page = _fetch(homepage, host)
        if page is None:
            return "unreachable", None
        content, website = page
        found = _business(content, host)
        if isinstance(found, str):
            return found, None
        if not (found["phones"] or found["emails"] or found["postal_code"]):
            # Many small sites list their phone and email only on a contact page: the one the homepage
            # links to, else the usual addresses.
            for link in ([found["contact_link"]] if found["contact_link"] else [
                    f"https://{host}{path}" for path in CONTACT_PATHS]):
                contact_page = _fetch(link, host)
                if contact_page is not None:
                    _add_contact(found, contact_page[0])
                    break
        if found["proof"] == "site_contact" and not (found["phones"] or found["emails"] or found["postal_code"]):
            return "not_a_business", None
        return "found", (found, website)

    if candidates:
        with ThreadPoolExecutor(max_workers=min(FETCH_WORKERS, len(candidates))) as pool:
            outcomes = list(pool.map(judge, candidates))
    else:
        outcomes = []

    businesses: list[SearchResult] = []
    for (row, host, _), (outcome, judged) in zip(candidates, outcomes):
        if judged is None:
            counts[outcome] += 1
            continue
        found, website = judged
        confirmed, geography = _location(found, host, location=location, country=country)
        if confirmed is False:
            counts["wrong_location"] += 1
            continue
        if confirmed is None:
            counts["location_unconfirmed"] += 1
        counts["accepted"] += 1
        email = _own_email(found["emails"], host)
        businesses.append(SearchResult(
            title=found["name"][:255], url=website, geography=geography, contact_email=email,
            raw={"source_url": urlsplit(row.url or "")._replace(query="", fragment="").geturl(),
                 "address": found.get("address_text"), "phone": found["phones"][0] if found["phones"] else None,
                 "business_proof": found["proof"], "location_confirmed": confirmed is True},
        ))
    return businesses, counts


def _fetch(url: str, host: str) -> tuple[bytes, str] | None:
    # Shop homepages often run past 1 MB, with the phone and email in the footer at the end.
    return fetch_public_content(url, max_bytes=PAGE_BYTES, timeout=8, allow_partial=True,
                                html_only=True, expected_host=host)


def _listed_host(host: str) -> bool:
    return any(host == blocked or host.endswith(f".{blocked}") for blocked in NOT_A_BUSINESS_SITE_HOSTS)


def _business(content: bytes, host: str) -> dict | str:
    """What the homepage shows about the one business behind it, or why it isn't one:
    "list_or_article" (a directory or listing), "media" (a magazine, blog or news site) or "not_a_business"."""
    soup = BeautifulSoup(content, "html.parser")
    title = _clean(soup.title.get_text(" ") if soup.title else "")
    site_name = _meta(soup, "og:site_name")
    if MEDIA_NAME.search(title) or MEDIA_NAME.search(site_name) or MEDIA_TYPES & set(_structured_types(soup)):
        return "media"
    outbound = {
        (urlsplit(anchor.get("href") or "").hostname or "").lower().removeprefix("www.")
        for anchor in soup.find_all("a", href=True) if str(anchor.get("href")).startswith(("http://", "https://"))
    }
    outbound.discard("")
    outbound = {item for item in outbound if item != host and not item.endswith(f".{host}")}
    if len(outbound) >= DIRECTORY_OUTBOUND_HOSTS or LIST_TITLE.search(title):
        return "list_or_article"
    entity = next(_organizations(soup, host), None)
    found = {"phones": [], "emails": [], "postal_code": False, "text": "", "contact_link": _contact_link(soup, host)}
    _add_contact(found, soup)
    if entity is not None:
        address = entity.get("address") if isinstance(entity.get("address"), dict) else None
        if isinstance(entity.get("telephone"), str) and entity["telephone"].strip():
            found["phones"].insert(0, entity["telephone"].strip())
        if isinstance(entity.get("email"), str) and entity["email"].strip():
            found["emails"].insert(0, entity["email"].strip())
        return {**found, "name": _clean(entity["name"]), "proof": "structured_data", "address": address,
                "address_text": _address_text(address)}
    name = _site_name(soup)
    if not name:
        return "not_a_business"
    return {**found, "name": name, "proof": "site_contact", "address": None, "address_text": None}


def _add_contact(found: dict, page: bytes | BeautifulSoup) -> None:
    """Add the phones, emails and postal code a page shows to ``found``."""
    soup = page if isinstance(page, BeautifulSoup) else BeautifulSoup(page, "html.parser")
    text = " ".join(soup.get_text(" ").split())
    anchors = [str(anchor["href"]) for anchor in soup.find_all("a", href=True)]
    phones = [unquote(href[4:]).strip() for href in anchors if href.lower().startswith("tel:")] or PHONE.findall(text)
    emails = [unquote(href[7:].split("?")[0]).strip() for href in anchors
              if href.lower().startswith("mailto:")] or EMAIL.findall(text)
    found["phones"] += [phone for phone in phones if phone and phone not in found["phones"]]
    found["emails"] += [email for email in emails if EMAIL.fullmatch(email) and email not in found["emails"]]
    found["postal_code"] = found["postal_code"] or bool(CA_POSTAL_CODE.search(text))
    found["text"] = f"{found['text']} {text}".strip()


def _contact_link(soup: BeautifulSoup, host: str) -> str | None:
    """The site's own contact page, linked from its homepage: a link to a contact address first,
    then a link labelled Contact."""
    by_label = None
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        label = anchor.get_text(" ").strip().casefold()
        named = "contact" in href.casefold()
        if not named and label not in CONTACT_LABELS:
            continue
        try:
            link = urlsplit(href if "://" in href else f"https://{host}/{href.lstrip('/')}")
        except ValueError:
            continue
        if link.scheme not in {"http", "https"} or (link.hostname or "").lower().removeprefix("www.") != host:
            continue
        url = link._replace(query="", fragment="").geturl()
        if named:
            return url
        by_label = by_label or url
    return by_label


def _own_email(emails: list[str], host: str) -> str | None:
    """An email the business itself uses: on its own domain or a related one (boutique1861.com for
    1861.ca), or a personal mailbox shown on its site. Others (a web designer's, a platform's) aren't
    the business's."""
    site = host.split(".")[0]
    for email in emails:
        domain = email.rsplit("@", 1)[-1].lower()
        label = domain.split(".")[0]
        if domain == host or host.endswith(f".{domain}") or domain.endswith(f".{host}") \
                or (len(site) >= 4 and site in label) or (len(label) >= 4 and label in site):
            return email.lower()
    for email in emails:
        if email.rsplit("@", 1)[-1].lower() in PERSONAL_MAIL_DOMAINS:
            return email.lower()
    return None


def _structured_types(soup: BeautifulSoup) -> list[str]:
    types: list[str] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            document = json.loads(script.get_text() or script.string or "")
        except (TypeError, ValueError):
            continue
        entities = document.get("@graph", [document]) if isinstance(document, dict) else document
        for entity in entities if isinstance(entities, list) else []:
            if isinstance(entity, dict):
                value = entity.get("@type") or []
                types += [value] if isinstance(value, str) else [item for item in value if isinstance(item, str)]
    return types


def _meta(soup: BeautifulSoup, prop: str) -> str:
    meta = soup.find("meta", attrs={"property": prop})
    return _clean(str(meta.get("content") or "")) if meta else ""


def _clean(value: str) -> str:
    """Text as a person reads it: some sites escape twice, so "&amp;#39;" must become an apostrophe."""
    text = " ".join(str(value).split())
    for _ in range(2):
        decoded = html.unescape(text)
        if decoded == text:
            break
        text = decoded
    return text


def _organizations(soup: BeautifulSoup, host: str):
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            document = json.loads(script.get_text() or script.string or "")
        except (TypeError, ValueError):
            continue
        entities = document.get("@graph", [document]) if isinstance(document, dict) else document
        for entity in entities if isinstance(entities, list) else []:
            if not isinstance(entity, dict) or not isinstance(entity.get("name"), str) or not entity["name"].strip():
                continue
            types = entity.get("@type") or []
            types = [types] if isinstance(types, str) else types
            if not isinstance(types, list) or not STRUCTURED_TYPES.intersection(x for x in types if isinstance(x, str)):
                continue
            try:
                website = urlsplit(str(entity.get("url") or ""))
            except ValueError:
                continue
            if (website.hostname or "").lower().removeprefix("www.") == host and website.path in {"", "/"}:
                yield entity


def _site_name(soup: BeautifulSoup) -> str | None:
    site_name = _meta(soup, "og:site_name")
    if site_name:
        return site_name[:120]
    title = _clean(soup.title.get_text(" ") if soup.title else "")
    parts = [part.strip() for part in re.split(r"\s[|–—\-:•]\s", title) if part.strip()]
    parts = [part for part in parts if part.casefold() not in GENERIC_TITLE]
    if not parts:
        return None
    name = parts[0] if len(parts) == 1 else min(parts, key=len)
    return name[:120] if 2 <= len(name) <= 120 else None


def _address_text(address: dict | None) -> str | None:
    if not address:
        return None
    parts = [str(address[key]) for key in ("streetAddress", "addressLocality", "addressRegion", "postalCode",
                                          "addressCountry") if isinstance(address.get(key), str)]
    return ", ".join(parts) or None


def _location(found: dict, host: str, *, location: str, country: str) -> tuple[bool | None, str | None]:
    """(True, geography) when the site shows it's in the searched area, False when it can't be,
    None when a country-wide search can't tell."""
    address, text = found.get("address"), found.get("text") or ""
    if location:
        place = location.split(",", 1)[0].strip()
        if address is not None and _address_in(place, address):
            return True, found.get("address_text")
        if place and re.search(rf"\b{re.escape(place)}\b", text, re.I):
            return True, found.get("address_text") or location
        return False, None
    rule = COUNTRIES.get((country or "").upper())
    if rule is None:
        return True, found.get("address_text")
    suffix = host.rsplit(".", 1)[-1]
    if len(suffix) == 2 and f".{suffix}" != rule["tld"] and suffix not in GLOBAL_COUNTRY_DOMAINS:
        return False, None  # A .fr or .uk site isn't a business in this country.
    if address is not None:
        named = str(address.get("addressCountry") or "").strip().casefold()
        if named:
            return (named in rule["names"]), found.get("address_text")
    if host.endswith(rule["tld"]) or (country.upper() == "CA" and CA_POSTAL_CODE.search(text)):
        return True, found.get("address_text")
    if any(re.search(rf"\b{re.escape(name)}\b", text, re.I) for name in rule["names"] if len(name) > 3):
        return True, found.get("address_text")
    return None, None


def _address_in(place: str, address: dict) -> bool:
    place = place.casefold()
    accepted = {"canada": {"canada", "ca"}, "united states": {"united states", "us", "usa"}}
    return any(
        str(address.get(key) or "").strip().casefold() in accepted.get(place, {place})
        for key in ("addressLocality", "addressRegion", "addressCountry")
    )
