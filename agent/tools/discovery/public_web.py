from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from canonical.website_evidence import BLOCKED_WEBSITE_HOSTS
from shared.public_content import fetch_public_content
from tools.search import SearchResult


BUSINESS_PAGE = re.compile(r"^/(about(?:-us)?|services|contact(?:-us)?|careers|jobs)(?:/|$)", re.I)


def verified_web_businesses(rows: list[SearchResult], *, location: str) -> list[SearchResult]:
    businesses = []
    seen = set()
    for row in rows:
        try:
            link = urlsplit(row.url or "")
        except ValueError:
            continue
        host = (link.hostname or "").removeprefix("www.")
        if (link.scheme not in {"https", "http"} or not host or host in seen
                or link.username or link.password
                or (link.path not in {"", "/"} and not BUSINESS_PAGE.match(link.path))
                or any(host == blocked or host.endswith(f".{blocked}") for blocked in BLOCKED_WEBSITE_HOSTS)):
            continue
        seen.add(host)
        response = fetch_public_content(
            link._replace(path="/", query="", fragment="").geturl(), max_bytes=131_072, timeout=5,
            allow_partial=True, html_only=True, expected_host=host,
        )
        if response is None:
            continue
        content, website = response
        for entity in _organizations(content, host):
            address = entity.get("address")
            parts = [str(address[key]) for key in ("streetAddress", "addressLocality", "addressRegion",
                                                  "postalCode", "addressCountry")
                     if isinstance(address.get(key), str)] if isinstance(address, dict) else []
            geography = ", ".join(parts)
            if location and not _location_matches(location, address):
                continue
            name = entity["name"].strip()[:255]
            businesses.append(SearchResult(
                title=name, url=website, geography=geography or None,
                raw={"source_url": link._replace(query="", fragment="").geturl(), "address": geography or None,
                     "phone": entity.get("telephone") if isinstance(entity.get("telephone"), str) else None},
            ))
            break
    return businesses


def _organizations(content: bytes, host: str):
    soup = BeautifulSoup(content, "html.parser")
    accepted = {"Organization", "Corporation", "LocalBusiness", "ProfessionalService",
                "HomeAndConstructionBusiness", "MedicalBusiness", "Store", "FoodEstablishment",
                "Restaurant", "Dentist", "Plumber", "Electrician", "HVACBusiness", "FinancialService"}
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
            if not isinstance(types, list) or not accepted.intersection(x for x in types if isinstance(x, str)):
                continue
            try:
                website = urlsplit(str(entity.get("url") or ""))
            except ValueError:
                continue
            if (website.hostname or "").removeprefix("www.") == host and website.path in {"", "/"}:
                yield entity


def _location_matches(location: str, address) -> bool:
    if not isinstance(address, dict):
        return False
    place = location.split(",", 1)[0].strip().casefold()
    accepted = {"canada": {"canada", "ca"}, "united states": {"united states", "us", "usa"}}
    return any(
        str(address.get(key) or "").strip().casefold() in accepted.get(place, {place})
        for key in ("addressLocality", "addressRegion", "addressCountry")
    )
