from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from business_attributes.branch_pages import branch_path, classify_site, site_domain
from business_attributes.repository import BusinessAttributeRepository, BusinessAttributeValue, attribute_value
from business_attributes.operational import OPERATIONAL_KEY, assess_business_operational
from canonical.normalization import external_id_from_raw, first_raw_text, nested_raw
from canonical.website_evidence import assess_website_ownership
from business_index.eligibility import without_google_inventory
from db.models import (
    BusinessModel,
    BusinessAttributeDefinitionModel,
    ContactModel,
    BusinessAttributeModel,
)
from shared.utils import utcnow


VALID_CONTACT_STATUSES = frozenset({"valid", "verified", "passed"})


def sync_observed_business_attributes(
    session: Session,
    *,
    business: BusinessModel,
    observation: BusinessAttributeModel,
    track_changes: bool = True,
) -> int:
    """Materialize observed canonical attributes as scored business facts.

    Only non-null values are written. Missing data therefore remains unknown
    and can never become a false opportunity merely because a source omitted it.
    """

    raw = nested_raw(observation.raw_payload or {})
    if session.info.get("google_places_paused") and not session.scalar(
        select(BusinessModel.id).where(BusinessModel.id == business.id, without_google_inventory())
    ):
        return 0
    values: dict[str, Any] = {
        "business_name": business.display_name,
        "trade_category": business.category_key,
        "provider_business_id": external_id_from_raw(raw),
        "address": business.address,
        "city": first_raw_text(raw, ("city", "locality", "town")) or business.market_key,
        "region": first_raw_text(
            raw,
            ("region", "province", "state", "administrative_area_level_1"),
        ),
        "postal_code": first_raw_text(raw, ("postal_code", "postcode", "zip", "zip_code")),
        "latitude": business.latitude,
        "longitude": business.longitude,
        "phone": business.phone,
        "website_url": business.website_url,
        "domain": business.domain,
        "is_directory": business.is_directory,
        "is_chain": business.is_chain,
        "is_franchise": business.is_franchise,
    }

    operational = assess_business_operational(
        session,
        business=business,
    )
    # Presence is only asserted when a Google provider observation exists. The
    # absence of such an observation is unknown, not false.
    if observation.source in {"google_places", "google_places_seed"}:
        values["google_business_profile_present"] = True

    ownership = assess_website_ownership(
        source=observation.source or "",
        payload=observation.raw_payload or {},
        business_name=business.display_name,
        business_phone=business.phone,
    )
    if ownership is not None:
        values["website_ownership"] = ownership.status

    contacts = list(
        session.scalars(
            select(ContactModel)
            .where(ContactModel.business_id == business.id)
            .order_by(ContactModel.last_seen_at.desc())
        )
    )
    verified_email = next(
        (
            contact.email
            for contact in contacts
            if contact.email and contact.verification_status in VALID_CONTACT_STATUSES
        ),
        None,
    )
    values["verified_email"] = verified_email

    contact_form = session.scalar(
        select(BusinessAttributeModel).where(
            BusinessAttributeModel.business_id == business.id,
            BusinessAttributeModel.attribute_key == "contact_form_url",
        )
    )
    contact_form_url = attribute_value(contact_form)
    preferred_channel = (
        "email"
        if verified_email
        else "contact_form"
        if contact_form_url
        else None
    )
    values["preferred_contact_channel"] = preferred_channel

    repository = BusinessAttributeRepository(session)
    defined_keys = set(
        session.scalars(
            select(BusinessAttributeDefinitionModel.key).where(
                BusinessAttributeDefinitionModel.key.in_([*values, OPERATIONAL_KEY]),
                BusinessAttributeDefinitionModel.status.in_(("active", "derived")),
            )
        )
    )
    written = 0
    if operational is not None and operational.key in defined_keys:
        repository.upsert(business.id, operational, track_change=track_changes)
        written += 1
    confidence = _source_confidence(observation.source)
    for key, value in values.items():
        if key not in defined_keys or value is None or value == "":
            continue
        repository.upsert(
            business.id,
            BusinessAttributeValue(
                key=key,
                value=value,
                observed_at=observation.observed_at,
                source_evidence_id=observation.id,
                confidence=confidence,
            ),
            track_change=track_changes,
        )
        written += 1
    return written + sync_branch_page_attributes(session, business, track_changes=track_changes)


def sync_branch_page_attributes(session: Session, business: BusinessModel, *, track_changes: bool = True) -> int:
    """Recheck both sites if a listing changes domains or loses its website."""
    key = "website_branch_page"
    definition = session.scalar(select(BusinessAttributeDefinitionModel.id).where(
        BusinessAttributeDefinitionModel.key == key,
        BusinessAttributeDefinitionModel.status.in_(("active", "derived")),
    ))
    if definition is None:
        return 0
    previous = session.scalar(select(BusinessAttributeModel).where(
        BusinessAttributeModel.business_id == business.id, BusinessAttributeModel.attribute_key == key,
    ))
    # Canonical ingestion may already have flushed the website change. Keep the last classified domain
    # on the fact so the old site can still be rechecked.
    evidence = (previous.evidence or {}) if previous is not None else {}
    previous_domain = evidence.get("domain") or site_domain(evidence.get("website_url"))
    host = site_domain(business.website_url)
    domain = (business.domain or host) if host else None
    now = utcnow()
    if domain is None and previous_domain and previous is not None:
        previous.expires_at = now
        previous.evidence = {}

    repository = BusinessAttributeRepository(session)
    written = 0
    for site in sorted({value for value in (previous_domain, domain) if value}):
        listings = list(session.execute(select(BusinessModel.id, BusinessModel.website_url, BusinessModel.address).where(
            BusinessModel.domain == site, BusinessModel.id != business.id,
            BusinessModel.website_url.is_not(None),
        ).order_by(BusinessModel.id)))
        if site == domain:
            listings.append((business.id, business.website_url, business.address))
        verdicts = classify_site(listings)
        for business_id, url, _ in listings:
            branch = verdicts[business_id]
            if branch is None or (business_id != business.id and not branch_path(url)):
                continue
            repository.upsert(business_id, BusinessAttributeValue(
                key=key, value=branch, observed_at=now, confidence=90,
                evidence={"domain": site, "website_url": url},
            ), track_change=track_changes)
            written += 1
    return written


def _source_confidence(source: str) -> int:
    if source in {"google_places", "google_places_seed", "openstreetmap"}:
        return 95
    if source in {"company_website_signal", "website_presence_check"}:
        return 90
    return 85
