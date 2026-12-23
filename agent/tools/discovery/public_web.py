"""Turn web search results into businesses: one per site, judged on the site's own homepage.

Works on result URLs and titles only, so it doesn't depend on which search provider found them.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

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

    def fetch(candidate):
        _, host, homepage = candidate
        return fetch_public_content(homepage, max_bytes=262_144, timeout=6, allow_partial=True,
                                    html_only=True, expected_host=host)

    if candidates:
        with ThreadPoolExecutor(max_workers=min(FETCH_WORKERS, len(candidates))) as pool:
            pages = list(pool.map(fetch, candidates))
    else:
        pages = []

    businesses: list[SearchResult] = []
    for (row, host, _), page in zip(candidates, pages):
        if page is None:
            counts["unreachable"] += 1
            continue
        content, website = page
        found = _business(content, host)
        if found is None:
            counts["not_a_business"] += 1
            continue
        if found == "directory":
            counts["list_or_article"] += 1
            continue
        confirmed, geography = _location(found, host, location=location, country=country)
        if confirmed is False:
            counts["wrong_location"] += 1
            continue
        if confirmed is None:
            counts["location_unconfirmed"] += 1
        counts["accepted"] += 1
        businesses.append(SearchResult(
            title=found["name"][:255], url=website, geography=geography,
            raw={"source_url": urlsplit(row.url or "")._replace(query="", fragment="").geturl(),
                 "address": found.get("address_text"), "phone": found.get("phone"),
                 "business_proof": found["proof"], "location_confirmed": confirmed is True},
        ))
    return businesses, counts


def _listed_host(host: str) -> bool:
    return any(host == blocked or host.endswith(f".{blocked}") for blocked in NOT_A_BUSINESS_SITE_HOSTS)


def _business(content: bytes, host: str) -> dict | str | None:
    """What the homepage shows about the business behind it; "directory" when it lists other sites."""
    soup = BeautifulSoup(content, "html.parser")
    entity = next(_organizations(soup, host), None)
    text = " ".join(soup.get_text(" ").split())
    outbound = {
        (urlsplit(anchor.get("href") or "").hostname or "").lower().removeprefix("www.")
        for anchor in soup.find_all("a", href=True) if str(anchor.get("href")).startswith(("http://", "https://"))
    }
    outbound.discard("")
    outbound = {item for item in outbound if item != host and not item.endswith(f".{host}")}
    title = (soup.title.get_text(" ") if soup.title else "").strip()
    if len(outbound) >= DIRECTORY_OUTBOUND_HOSTS or LIST_TITLE.search(title):
        return "directory"
    phones = [str(anchor["href"])[4:] for anchor in soup.find_all("a", href=True)
              if str(anchor["href"]).lower().startswith("tel:")] or PHONE.findall(text)
    emails = [str(anchor["href"])[7:].split("?")[0] for anchor in soup.find_all("a", href=True)
              if str(anchor["href"]).lower().startswith("mailto:")] or EMAIL.findall(text)
    if entity is not None:
        address = entity.get("address") if isinstance(entity.get("address"), dict) else None
        telephone = entity.get("telephone") if isinstance(entity.get("telephone"), str) else None
        return {"name": entity["name"].strip(), "proof": "structured_data", "address": address,
                "address_text": _address_text(address), "phone": telephone or (phones[0] if phones else None),
                "text": text}
    name = _site_name(soup)
    if not name or not (phones or emails or CA_POSTAL_CODE.search(text)):
        return None
    return {"name": name, "proof": "site_contact", "address": None, "address_text": None,
            "phone": phones[0].strip() if phones else None, "text": text}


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
    meta = soup.find("meta", attrs={"property": "og:site_name"})
    if meta and str(meta.get("content") or "").strip():
        return str(meta["content"]).strip()[:120]
    title = (soup.title.get_text(" ") if soup.title else "").strip()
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
