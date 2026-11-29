from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from territories.location_catalog import SUPPORTED_COUNTRIES, _catalog, regions


COUNTRY_NAMES = {
    "CA": ("Canada", "CA", "CAN"),
    "US": ("United States", "US", "USA", "U.S.", "U.S.A.", "United States of America"),
    "MX": ("Mexico", "México", "MX", "MEX"),
}
CANADIAN_POSTAL_CODES = {
    "01": "AB", "02": "BC", "03": "MB", "04": "NB", "05": "NL", "07": "NS",
    "08": "ON", "09": "PE", "10": "QC", "11": "SK", "12": "YT", "13": "NT", "14": "NU",
}
CANADIAN_REGION_ALIASES = {"10": ("Québec",)}


def _fold(value: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFKD", value) if not unicodedata.combining(char)
    )


def _key(value: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.lower()).split())


COUNTRY_ALIASES = {
    _key(_fold(name)): country for country, names in COUNTRY_NAMES.items() for name in names
}
COUNTRY_SUFFIXES = sorted(COUNTRY_ALIASES, key=lambda alias: (-len(alias), alias))


@dataclass(frozen=True)
class _Region:
    code: str
    name: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class _City:
    name: str
    country: str
    region: _Region | None

    @property
    def key(self) -> str:
        parts = [self.name, self.region.name if self.region else "", COUNTRY_NAMES[self.country][0]]
        return _key(_fold(" ".join(parts)))


@lru_cache(maxsize=None)
def _regions(country: str) -> tuple[_Region, ...]:
    result: list[_Region] = []
    for row in regions(country):
        code, name = row["code"], row["name"]
        aliases = (name, code)
        if country == "CA":
            aliases = (name, CANADIAN_POSTAL_CODES[code], *CANADIAN_REGION_ALIASES.get(code, ()))
        result.append(_Region(code, name, aliases))
    return tuple(result)


def _country_code(value: str | None) -> str | None:
    return COUNTRY_ALIASES.get(_key(_fold(value or "")))


@lru_cache(maxsize=None)
def _region_aliases(country: str) -> dict[str, _Region]:
    return {
        _key(_fold(alias)): region for region in _regions(country) for alias in region.aliases
    }


@lru_cache(maxsize=1)
def _catalog_city_names() -> dict[str, dict[tuple[str, str], set[str]]]:
    names: dict[str, dict[tuple[str, str], set[str]]] = {}
    for row in _catalog().get_cities().values():
        if row["countrycode"] not in SUPPORTED_COUNTRIES:
            continue
        scope = (row["countrycode"], row["admin1code"])
        names.setdefault(_key(_fold(row["name"])), {}).setdefault(scope, set()).add(row["name"])
    return names


@lru_cache(maxsize=4096)
def _city_parts(
    label: str,
    *,
    city: str | None = None,
    region_code: str | None = None,
    region_name: str | None = None,
    country_code: str | None = None,
) -> _City | None:
    chunks = [part.strip() for part in label.split(",") if part.strip()]
    parts = _key(_fold(label))
    country = _country_code(country_code)
    for suffix in COUNTRY_SUFFIXES:
        if parts.endswith(f" {suffix}"):
            from_label = COUNTRY_ALIASES[suffix]
            # In a two-part label, CA can be the US state of California.
            if suffix == "ca" and country != "CA" and (len(chunks) == 2 or country == "US"):
                break
            if country and country != from_label:
                return None
            country = from_label
            parts = parts.removesuffix(f" {suffix}")
            break

    region_value = region_code or ""
    if country and region_value.upper().startswith(f"{country}-"):
        region_value = region_value[len(country) + 1:]
    explicit_region = _key(_fold(region_value))
    explicit_name = _key(_fold(region_name or ""))
    if country and city:
        regions_by_code = {item.code.lower(): item for item in _regions(country)}
        aliases = _region_aliases(country)
        region = (
            regions_by_code.get(explicit_region)
            or aliases.get(explicit_region)
            or aliases.get(explicit_name)
        )
        if region:
            return _City(city, country, region)

    words = parts.split()
    candidates = (country,) if country else SUPPORTED_COUNTRIES
    for index in range(1, len(words)):
        locality, suffix = " ".join(words[:index]), " ".join(words[index:])
        if city and locality != _key(_fold(city)):
            continue
        matches = [
            (code, region) for code in candidates if (region := _region_aliases(code).get(suffix))
        ]
        if len(matches) > 1:
            return None
        if matches:
            code, region = matches[0]
            name = city or (chunks[0] if _key(_fold(chunks[0])) == locality else locality)
            return _City(name, code, region)

    if not country or not parts or (city and _key(_fold(city)) != parts):
        return None
    name = city or (chunks[0] if _key(_fold(chunks[0])) == parts else parts)
    return _City(name, country, None)


def market_key(label: str | None, **location: str | None) -> str | None:
    """Use one ASCII city/region/country key, preserving unqualified market names."""
    value = label or location.get("city") or ""
    place = _city_parts(value, **location)
    return place.key if place else _key(_fold(value)) or None


def market_key_aliases(
    label: str | None,
    *,
    include_legacy_city: bool = False,
    **location: str | None,
) -> tuple[str, ...]:
    """Spellings still present in older market keys and city attributes."""
    value = label or location.get("city") or ""
    place = _city_parts(value, **location)
    if not place:
        return tuple(dict.fromkeys(alias for alias in (_key(_fold(value)), _key(value)) if alias))

    catalog_names = _catalog_city_names().get(_key(_fold(place.name)), {})
    official_names = {
        name
        for (country, region), spellings in catalog_names.items()
        if country == place.country and (place.region is None or region == place.region.code)
        for name in spellings
    }
    names = tuple(dict.fromkeys((place.name, _fold(place.name), *sorted(official_names))))
    values = [place.key]
    countries = COUNTRY_NAMES[place.country]
    scopes = catalog_names.keys() if include_legacy_city else ()
    # A country-only or bare city key is useful for old data when its scope is unique.
    # Never let a bare Springfield bind an Illinois request to another state.
    unique_in_country = bool(place.region) and (
        {region for code, region in scopes if code == place.country} == {place.region.code}
    )
    if place.region:
        for region in place.region.aliases:
            region_key = _key(_fold(region))
            unambiguous_region = region_key not in COUNTRY_ALIASES and not any(
                region_key in _region_aliases(other)
                for other in SUPPORTED_COUNTRIES if other != place.country
            )
            for name in names:
                for country in countries:
                    values.extend((
                        _key(f"{name} {region} {country}"),
                        f"{name}, {region}, {country}".lower(),
                    ))
                if unambiguous_region:
                    values.extend((_key(f"{name} {region}"), f"{name}, {region}".lower()))
    if not place.region or unique_in_country:
        for name in names:
            for country in countries:
                values.extend((_key(f"{name} {country}"), f"{name}, {country}".lower()))

    if len(scopes) == 1 and any(
        code == place.country and (place.region is None or region == place.region.code)
        for code, region in scopes
    ):
        values.extend(_key(name) for name in names)
    return tuple(dict.fromkeys(values))
