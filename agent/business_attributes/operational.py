from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from business_attributes.freshness import FACT_TTL_DAYS, attribute_expires_at, fact_is_current
from business_attributes.repository import BusinessAttributeKey, BusinessAttributeValue
from business_attributes.source_payloads import SOURCE_PAYLOAD_PREFIX
from canonical.business_entity import GOOGLE_PLACES_SOURCES, assess_provider_business_entity
from canonical.normalization import first_raw_text, nested_raw
from canonical.website_evidence import assess_website_ownership
from db.models import BusinessModel, ContactModel, BusinessAttributeModel
from seeding.batches import observation_is_quarantined
from shared.utils import utcnow


VALID_CONTACT_STATUSES = frozenset({"valid", "verified", "passed"})
LISTING_SOURCES = frozenset(
    {
        "openstreetmap",
        "openstreetmap_seed",
        "apify",
        "homestars",
        "yellowpages",
    }
)


OPERATIONAL_KEY = BusinessAttributeKey.BUSINESS_OPERATIONAL
OSM_SOURCES = frozenset({"openstreetmap", "openstreetmap_seed"})


def explicit_operating_fact(
    observations: list[BusinessAttributeModel], *, now: datetime,
) -> BusinessAttributeValue | None:
    """Resolve explicit statuses from newest-first, canonical business evidence."""
    fallback = None
    for observation in observations:
        source = observation.source
        if not source or source in OSM_SOURCES:
            continue
        expires_at = attribute_expires_at(OPERATIONAL_KEY, observation.observed_at)
        if not fact_is_current(expires_at=expires_at, now=now):
            continue
        payload = observation.raw_payload
        status = _explicit_status(payload)
        if status is None:
            continue
        is_google = source in GOOGLE_PLACES_SOURCES
        if is_google:
            target_id = nested_raw(payload).get("verification_target_business_id")
            if target_id and target_id != observation.business_id:
                continue
            entity = assess_provider_business_entity(
                source=source,
                payload={"id": observation.external_id, **payload},
            )
            if entity.is_business is not True:
                continue
        fact = BusinessAttributeValue(
            key=OPERATIONAL_KEY,
            value=status == "operational",
            observed_at=observation.observed_at,
            expires_at=expires_at,
            source_provider=source,
            source_evidence_id=observation.id,
            confidence=100 if is_google or status != "operational" else 95,
        )
        if is_google:
            return fact
        if fallback is None:
            fallback = fact
    return fallback


def assess_business_operational(
    session: Session,
    *,
    business: BusinessModel,
) -> BusinessAttributeValue | None:
    """Use a current provider status or two independent supporting signals."""

    now = utcnow()
    cutoff = now - timedelta(days=FACT_TTL_DAYS[OPERATIONAL_KEY])
    observations = [
        candidate
        for candidate in session.scalars(
            select(BusinessAttributeModel)
            .where(
                BusinessAttributeModel.business_id == business.id,
                BusinessAttributeModel.attribute_key.startswith(SOURCE_PAYLOAD_PREFIX),
                BusinessAttributeModel.observed_at >= cutoff,
            )
            .order_by(BusinessAttributeModel.observed_at.desc())
        )
        if not observation_is_quarantined(session, candidate)
    ]
    explicit = explicit_operating_fact(observations, now=now)
    if explicit is not None:
        return explicit
    families: set[str] = set()
    website = next(
        (
            candidate
            for candidate in observations
            if candidate.source == "company_website_signal"
        ),
        None,
    )
    ownership = (
        assess_website_ownership(
            source=website.source,
            payload=website.raw_payload,
            business_name=business.display_name,
            business_phone=business.phone,
        )
        if website is not None else None
    )
    if ownership is not None and ownership.status == "passed" and business.website_url and any(
        candidate.source == "company_website_signal"
        and _website_is_reachable(candidate.raw_payload or {})
        for candidate in observations
    ):
        families.add("verified_owned_website")

    verified_contact = session.scalar(
        select(ContactModel.id)
        .where(
            ContactModel.business_id == business.id,
            ContactModel.verification_status.in_(VALID_CONTACT_STATUSES),
        )
        .limit(1)
    )
    if verified_contact is not None:
        families.add("verified_contact")

    listing = next(
        (
            candidate
            for candidate in observations
            if candidate.source in LISTING_SOURCES and candidate.external_id
            and (
                candidate.source not in OSM_SOURCES
                or assess_provider_business_entity(
                    source=candidate.source,
                    payload={**candidate.raw_payload, "id": candidate.external_id},
                ).is_business is True
            )
        ),
        None,
    )
    if listing is not None:
        families.add("current_provider_listing")

    if len(families) < 2:
        return None
    supporting_observation = listing or website
    assert supporting_observation is not None
    return BusinessAttributeValue(
        key=OPERATIONAL_KEY,
        value=True,
        observed_at=supporting_observation.observed_at,
        source_evidence_id=supporting_observation.id,
        source_provider=supporting_observation.source,
        confidence=85,
    )


def _explicit_status(payload: dict) -> str | None:
    raw = nested_raw(payload)
    value = first_raw_text(raw, ("businessStatus", "business_status"))
    normalized = str(value or "").strip().upper()
    if normalized == "OPERATIONAL":
        return "operational"
    if normalized in {"CLOSED_PERMANENTLY", "PERMANENTLY_CLOSED"}:
        return "permanently_closed"
    if normalized in {"CLOSED_TEMPORARILY", "TEMPORARILY_CLOSED"}:
        return "temporarily_closed"
    return None


def _website_is_reachable(payload: dict) -> bool:
    raw = nested_raw(payload)
    status = first_raw_text(
        raw,
        ("availability_status", "website_status", "status"),
    )
    normalized = str(status or "").strip().lower()
    if normalized in {"present", "available", "active", "reachable"}:
        return True
    http_status = first_raw_text(raw, ("http_status", "status_code"))
    try:
        code = int(float(http_status)) if http_status is not None else None
    except (TypeError, ValueError):
        return False
    return code is not None and 200 <= code < 400
