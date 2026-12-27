from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agents.embeddings import EmbeddingClient, MissingEmbeddingClient
from canonical.attributes import apply_business_attributes, extract_business_attributes
from canonical.normalization import (
    contact_name_from_raw,
    email_from_raw,
    external_id_from_raw,
    iter_raw_layers,
    normalize_business_name,
    normalize_domain,
    normalize_email,
    phone_from_raw,
    query_from_source_input,
    query_signature,
    meaningful_observation_hash,
    source_input_signature,
    source_url_from_raw,
    stable_content_hash,
)
from canonical.semantics import (
    business_semantic_profile,
    cosine_similarity,
    market_is_compatible,
    request_semantic_profile,
)
from canonical.website_evidence import MAPPED_OFFICIAL_WEBSITE, _public_website_url, trusted_website_evidence
from territories.location_keys import market_key as canonical_market_key, market_key_aliases
from business_attributes.repository import BusinessAttributeRepository, BusinessAttributeValue
from business_attributes.source_payloads import (
    SOURCE_PAYLOAD_PREFIX,
    source_payload_attribute_key,
)
from business_attributes.service import reconcile_business_attributes
from business_attributes.core_attributes import sync_observed_business_attributes
from business_index.eligibility import without_google_inventory
from business_validation.policy import business_is_publishable
from db.models import (
    BusinessModel,
    BusinessNicheMembershipModel,
    ContactModel,
    BusinessAttributeModel,
)
from niches.resolver import (
    lexical_resolution_has_taxonomy_evidence,
    resolve_niche,
    source_inputs_from_raw,
)
from seeding.batches import active_membership_condition, observation_is_quarantined
from shared.utils import new_id, normalize_text, normalize_url, utcnow
from shared.geospatial import haversine_distance_km
from source_providers.places_retirement import GOOGLE_PAUSED_MESSAGE, GOOGLE_PLACES_SOURCES


@dataclass(frozen=True)
class CanonicalLeadLink:
    business_id: str | None
    contact_id: str | None
    source_evidence_id: str | None = None
    identity_resolution: str = "unknown"
    identity_conflict: bool = False
    identity_conflict_reason: str | None = None
    identity_candidate_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class IdentityResolution:
    business: BusinessModel | None
    method: str
    conflict_reason: str | None = None
    candidate_ids: tuple[str, ...] = ()

    @property
    def conflict(self) -> bool:
        return self.conflict_reason is not None


@dataclass(frozen=True)
class NicheBusinessMatch:
    similarity: float | None
    business: BusinessModel
    membership: BusinessNicheMembershipModel


class CanonicalRepository:
    def __init__(self, session: Session, *, embedding: EmbeddingClient | None = None) -> None:
        self.session = session
        self.embedding = embedding or MissingEmbeddingClient()

    def upsert_from_discovery_result(
        self,
        *,
        company_name: str,
        website_url: str | None = None,
        contact_email: str | None = None,
        geography: str | None = None,
        description: str | None = None,
        source: str | None = None,
        raw: dict[str, Any] | None = None,
        allow_raw_contact_email: bool = True,
        append_observation: bool = False,
        mapped_official_website: bool = False,
        review_location_conflicts: bool = False,
    ) -> CanonicalLeadLink:
        raw_payload = deepcopy(raw or {})
        raw_payload.pop(MAPPED_OFFICIAL_WEBSITE, None)
        if website_url:
            raw_payload.setdefault("website_url", website_url)
        if mapped_official_website and (mapped_url := _public_website_url(website_url)):
            raw_payload["website_url"] = mapped_url
            raw_payload[MAPPED_OFFICIAL_WEBSITE] = mapped_url
        source_name = normalize_text(source) or "unknown"
        if self.session.info.get("google_places_paused") and source_name in GOOGLE_PLACES_SOURCES:
            raise ValueError(GOOGLE_PAUSED_MESSAGE)
        trusted_website = trusted_website_evidence(
            source=source_name,
            payload=raw_payload,
            business_name=company_name,
            business_phone=phone_from_raw(raw_payload),
        )
        canonical_url = trusted_website.url if trusted_website is not None else None
        if review_location_conflicts:
            conflicts = self._discovery_location_conflicts(company_name, canonical_url, source_name, raw_payload)
            if conflicts:
                return CanonicalLeadLink(
                    None, None, identity_conflict=True, identity_resolution="location_conflict",
                    identity_conflict_reason="Businesses share an identifier but have different street addresses.",
                    identity_candidate_ids=conflicts,
                )
        business, identity = self._upsert_business(
            company_name=company_name,
            website_url=canonical_url,
            geography=geography,
            description=description,
            source=source_name,
            raw=raw_payload,
        )
        contact = self._upsert_contact(
            business=business,
            email=contact_email,
            raw=raw_payload,
            allow_raw_email=allow_raw_contact_email,
        )
        observation = self._record_evidence(
            business=business,
            source=source_name,
            query=_query_from_raw(raw_payload),
            raw=raw_payload
            or {
                "company_name": company_name,
                "website_url": website_url,
                "contact_email": contact_email,
                "geography": geography,
                "description": description,
                "source": source_name,
            },
            append=append_observation,
        )
        self._record_discovered_membership(
            business=business,
            observation=observation,
            source=source_name,
            raw=raw_payload,
        )
        reconcile_business_attributes(self.session, business.id)
        sync_observed_business_attributes(
            self.session,
            business=business,
            observation=observation,
        )
        self.session.flush()
        return CanonicalLeadLink(
            business_id=business.id,
            contact_id=contact.id if contact else None,
            source_evidence_id=observation.id,
            identity_resolution=identity.method,
            identity_conflict=identity.conflict,
            identity_conflict_reason=identity.conflict_reason,
            identity_candidate_ids=identity.candidate_ids,
        )

    def _discovery_location_conflicts(
        self, name: str, website: str | None, source: str, payload: dict[str, Any],
    ) -> tuple[str, ...]:
        address = _normalized_address(_address_from_raw(payload))
        domain, phone = normalize_domain(website), phone_from_raw(payload)
        if not any(char.isdigit() for char in address) or not (domain or phone):
            return ()
        identifiers = [column == value for column, value in ((BusinessModel.domain, domain), (BusinessModel.phone, phone))
                       if value]
        matching = list(self.session.scalars(select(BusinessModel).where(
            BusinessModel.normalized_name == normalize_business_name(name), or_(*identifiers),
        )))
        if len(matching) != 1:
            return ()
        existing = matching[0]
        existing_address = _normalized_address(existing.address)
        if not any(char.isdigit() for char in existing_address) or address == existing_address:
            return ()
        external_id = external_id_from_raw(payload)
        if external_id and self.session.scalar(select(BusinessAttributeModel.id).where(
            BusinessAttributeModel.business_id == existing.id, BusinessAttributeModel.source_provider == source,
            BusinessAttributeModel.source_external_id == external_id,
            BusinessAttributeModel.attribute_key.startswith(SOURCE_PAYLOAD_PREFIX),
        ).limit(1)):
            return ()
        return (existing.id,)

    def record_business_evidence(
        self,
        *,
        business: BusinessModel,
        source: str,
        raw: dict[str, Any],
        contact_email: str | None = None,
    ) -> CanonicalLeadLink:
        """Attach evidence, contact data, and explicit structured attributes."""
        if self.session.info.get("google_places_paused") and source in GOOGLE_PLACES_SOURCES:
            raise ValueError(GOOGLE_PAUSED_MESSAGE)
        if MAPPED_OFFICIAL_WEBSITE in raw:
            raw = {**raw}
            del raw[MAPPED_OFFICIAL_WEBSITE]
        website_evidence = trusted_website_evidence(
            source=source,
            payload=raw,
            business_name=business.display_name,
            business_phone=business.phone,
        )
        if website_evidence is not None:
            business = self.business_for_website_evidence(
                business=business,
                website_url=website_evidence.url,
            )
        apply_business_attributes(
            business,
            extract_business_attributes([raw], category=business.category_key),
        )
        if business.website_url is None and website_evidence is not None:
            business.website_url = website_evidence.url
            business.domain = normalize_domain(website_evidence.url)
        contact = self._upsert_contact(
            business=business,
            email=contact_email,
            raw=raw,
        )
        observation = self._record_evidence(
            business=business,
            source=source,
            query=_query_from_raw(raw),
            raw=raw,
        )
        reconcile_business_attributes(self.session, business.id)
        sync_observed_business_attributes(
            self.session,
            business=business,
            observation=observation,
        )
        self.session.flush()
        return CanonicalLeadLink(
            business_id=business.id,
            contact_id=contact.id if contact else None,
            source_evidence_id=observation.id,
        )

    def business_for_website_evidence(
        self,
        *,
        business: BusinessModel,
        website_url: str,
    ) -> BusinessModel:
        """Return the canonical owner when website evidence reveals a duplicate.

        A business can be discovered without a domain and later enriched with a
        website already owned by another row for the same normalized name. Route
        that evidence to the existing canonical row before mutating either ORM
        object so PostgreSQL's identity constraint is never used as control flow.
        """
        domain = normalize_domain(website_url)
        if not domain or not business.normalized_name:
            return business
        existing = self.session.scalar(
            select(BusinessModel)
            .where(
                BusinessModel.id != business.id,
                BusinessModel.normalized_name == business.normalized_name,
                BusinessModel.domain == domain,
            )
            .order_by(BusinessModel.created_at)
            .limit(1)
        )
        return existing or business

    def list_exact_index_matches(
        self,
        *,
        source: str,
        source_input: dict[str, Any],
        limit: int,
    ) -> list[dict[str, Any]]:
        resolution = resolve_niche(
            self.session,
            source_inputs=source_input,
            source_input=query_from_source_input(source_input),
        )
        if resolution is None:
            return []
        signature = source_input_signature(source=source, source_input=source_input)
        if not signature:
            return []
        statement = (
            select(
                BusinessAttributeModel,
                BusinessModel,
                BusinessNicheMembershipModel,
            )
            .join(BusinessModel, BusinessModel.id == BusinessAttributeModel.business_id)
            .join(
                BusinessNicheMembershipModel,
                BusinessNicheMembershipModel.business_id == BusinessModel.id,
            )
            .where(
                BusinessAttributeModel.attribute_key.startswith(
                    SOURCE_PAYLOAD_PREFIX
                ),
                BusinessAttributeModel.source == source,
                BusinessAttributeModel.query_signature == signature,
                BusinessNicheMembershipModel.niche_id == resolution.niche_id,
            )
            .where(active_membership_condition())
            .order_by(BusinessAttributeModel.observed_at.desc())
        )
        rows: list[dict[str, Any]] = []
        seen_business_ids: set[str] = set()
        for observation, business, membership in self.session.execute(statement).all():
            if business.id in seen_business_ids:
                continue
            if not market_is_compatible(resolution.market_key, membership.market_key):
                continue
            if business.status != "active" or not business_is_publishable(
                self.session,
                business_id=business.id,
                niche_id=membership.niche_id,
                market_key=membership.market_key,
            ):
                continue
            seen_business_ids.add(business.id)
            row = _observation_to_search_result(observation, business)
            raw = dict(row.get("raw") or {})
            raw["business_index_exact_match"] = True
            raw["niche_membership"] = {
                "id": membership.id,
                "niche_id": resolution.niche_id,
                "niche_slug": resolution.slug,
                "niche_label": resolution.label,
                "market_key": membership.market_key,
                "confidence": membership.confidence,
                "evidence": membership.evidence,
                "seed_batch_id": _membership_batch_id(membership.evidence),
                "resolution_type": resolution.match_type,
                "resolution_score": resolution.score,
            }
            row["raw"] = raw
            rows.append(row)
            if len(rows) >= limit:
                break
        return rows

    def list_cached_discovery_results(self, **kwargs) -> list[dict[str, Any]]:
        """Compatibility alias for the former cache-oriented API."""
        return self.list_exact_index_matches(**kwargs)

    def list_existing_matches(
        self,
        *,
        source_inputs: dict[str, Any],
        source_input: str | None,
        limit: int,
        min_score: float,
        min_results: int,
    ) -> list[dict[str, Any]]:
        if limit <= 0 or min_results <= 0:
            return []

        profile = request_semantic_profile(
            source_inputs=source_inputs,
            source_input=source_input,
        )
        if not profile.text:
            return []

        resolution = resolve_niche(
            self.session,
            source_inputs=source_inputs,
            source_input=source_input,
        )
        if resolution is None:
            return []

        self._backfill_niche_semantic_fields(
            niche_id=resolution.niche_id,
            request_market_key=resolution.market_key,
            limit=max(limit * 20, 200),
        )
        query_embedding = self.embedding.embed_text(profile.text)
        if query_embedding:
            matches = self._niche_embedding_matches(
                query_embedding=query_embedding,
                niche_id=resolution.niche_id,
                market_key=resolution.market_key,
                limit=limit,
                min_score=min_score,
            )
        else:
            matches = self._niche_membership_matches(
                niche_id=resolution.niche_id,
                market_key=resolution.market_key,
                limit=limit,
            )

        if len(matches) < min_results:
            return []

        rows: list[dict[str, Any]] = []
        for match in matches[:limit]:
            business = match.business
            membership = match.membership
            observation = self._membership_observation(membership)
            row = (
                _observation_to_search_result(observation, business)
                if observation is not None
                else _business_to_search_result(business)
            )
            raw = dict(row.get("raw") or {})
            raw["business_index_semantic_match"] = True
            raw["semantic_similarity"] = (
                round(match.similarity, 4) if match.similarity is not None else None
            )
            raw["semantic_request"] = {
                "niche_id": resolution.niche_id,
                "niche_slug": resolution.slug,
                "market_key": resolution.market_key,
                "text": profile.text,
            }
            raw["niche_membership"] = {
                "id": membership.id,
                "niche_id": resolution.niche_id,
                "niche_slug": resolution.slug,
                "niche_label": resolution.label,
                "market_key": membership.market_key,
                "confidence": membership.confidence,
                "evidence": membership.evidence,
                "seed_batch_id": _membership_batch_id(membership.evidence),
                "resolution_type": resolution.match_type,
                "resolution_score": resolution.score,
            }
            row["raw"] = raw
            rows.append(row)
        return rows

    def list_semantic_discovery_results(self, **kwargs) -> list[dict[str, Any]]:
        """Compatibility alias for the former cache-oriented API."""
        return self.list_existing_matches(**kwargs)

    def apply_contact_verification(
        self,
        *,
        contact_id: str | None,
        status: str,
        provider: str | None,
        checked_at,
        reason: str | None,
        score: int | None,
        details: dict[str, Any] | None,
    ) -> None:
        if not contact_id:
            return
        contact = self.session.get(ContactModel, contact_id)
        if contact is None:
            return
        contact.verification_status = status
        contact.verification_provider = provider
        contact.verification_checked_at = checked_at
        contact.verification_reason = reason
        contact.verification_score = score
        contact.verification_details = details
        contact.last_seen_at = utcnow()
        self.session.flush()
        observation = self._latest_observation_for_business(contact.business_id)
        business = self.session.get(BusinessModel, contact.business_id)
        if observation is not None and business is not None:
            sync_observed_business_attributes(
                self.session,
                business=business,
                observation=observation,
            )

    def _upsert_business(
        self,
        *,
        company_name: str,
        website_url: str | None,
        geography: str | None,
        description: str | None,
        source: str,
        raw: dict[str, Any],
    ) -> tuple[BusinessModel, IdentityResolution]:
        now = utcnow()
        display_name = normalize_text(company_name)
        normalized_name = normalize_business_name(display_name)
        # A directory or map listing identifies the observation, not the business website.
        # Falling back to it here merges unrelated businesses under the source's domain.
        normalized_url = normalize_url(website_url)
        domain = normalize_domain(normalized_url)
        normalized_geography = normalize_text(geography) or None
        phone = phone_from_raw(raw)
        profile = business_semantic_profile(
            company_name=display_name,
            website_url=normalized_url,
            geography=normalized_geography,
            description=description,
            source=source,
            raw=raw,
        )
        attributes = extract_business_attributes([raw], category=profile.category_key)
        observed_address = _address_from_raw(raw) or normalized_geography

        identity = self._find_business(
            source=source,
            external_id=external_id_from_raw(raw),
            normalized_name=normalized_name,
            domain=domain,
            phone=phone,
            geography=normalized_geography,
            address=observed_address,
            latitude=attributes.latitude,
            longitude=attributes.longitude,
        )
        business = identity.business
        if business is None:
            business = BusinessModel(
                id=new_id("business"),
                display_name=display_name,
                normalized_name=normalized_name,
                website_url=normalized_url,
                domain=domain,
                phone=phone,
                address=observed_address,
                geography=normalized_geography,
                category_key=profile.category_key,
                market_key=profile.market_key,
                customer_kind="unknown",
                semantic_text=profile.text,
                first_seen_at=now,
                last_seen_at=now,
            )
            apply_business_attributes(business, attributes)
            self._refresh_embedding_if_needed(business, profile.text, now=now)
            self.session.add(business)
            self.session.flush()
            return business, IdentityResolution(
                business=business,
                method="created",
                conflict_reason=identity.conflict_reason,
                candidate_ids=identity.candidate_ids,
            )

        business.display_name = _prefer_existing(business.display_name, display_name)
        business.normalized_name = business.normalized_name or normalized_name
        business.website_url = business.website_url or normalized_url
        business.domain = business.domain or domain
        business.phone = business.phone or phone
        business.address = business.address or observed_address
        business.geography = business.geography or normalized_geography
        business.category_key = business.category_key or profile.category_key
        business.market_key = business.market_key or profile.market_key
        apply_business_attributes(business, attributes)
        if profile.text:
            previous_semantic_text = business.semantic_text
            business.semantic_text = profile.text
            if (
                not business.embedding
                or previous_semantic_text != profile.text
                or business.embedding_model != self.embedding.model
            ):
                self._refresh_embedding_if_needed(business, profile.text, now=now)
        business.last_seen_at = now
        self.session.flush()
        return business, identity

    def _find_business(
        self,
        *,
        source: str,
        external_id: str | None,
        normalized_name: str,
        domain: str | None,
        phone: str | None,
        geography: str | None,
        address: str | None,
        latitude: float | None,
        longitude: float | None,
    ) -> IdentityResolution:
        if external_id:
            observations = self.session.scalars(
                select(BusinessAttributeModel)
                .where(
                    BusinessAttributeModel.attribute_key.startswith(SOURCE_PAYLOAD_PREFIX),
                    BusinessAttributeModel.source == source,
                    BusinessAttributeModel.external_id == external_id,
                )
                .order_by(BusinessAttributeModel.observed_at.desc())
            )
            for observation in observations:
                if (
                    observation.business.status == "active"
                    and not observation_is_quarantined(self.session, observation)
                ):
                    return IdentityResolution(observation.business, "provider_external_id")

        strong_candidates: dict[str, tuple[BusinessModel, set[str]]] = {}
        incompatible_candidates: dict[str, BusinessModel] = {}
        if domain:
            businesses = list(self.session.scalars(
                select(BusinessModel)
                .where(BusinessModel.domain == domain)
                .order_by(BusinessModel.created_at)
            ))
            for business in businesses:
                if _business_names_are_compatible(normalized_name, business.normalized_name):
                    candidate, methods = strong_candidates.setdefault(
                        business.id, (business, set())
                    )
                    methods.add("domain")
                else:
                    incompatible_candidates[business.id] = business

        if phone:
            businesses = list(self.session.scalars(
                select(BusinessModel)
                .where(BusinessModel.phone == phone)
                .order_by(BusinessModel.created_at)
            ))
            for business in businesses:
                if _business_names_are_compatible(normalized_name, business.normalized_name):
                    candidate, methods = strong_candidates.setdefault(
                        business.id, (business, set())
                    )
                    methods.add("phone")
                else:
                    incompatible_candidates[business.id] = business

        if len(strong_candidates) == 1:
            business, methods = next(iter(strong_candidates.values()))
            return IdentityResolution(business, "+".join(sorted(methods)))
        if len(strong_candidates) > 1:
            return IdentityResolution(
                None,
                "created",
                conflict_reason="domain and phone identify different canonical businesses",
                candidate_ids=tuple(sorted(strong_candidates)),
            )

        if normalized_name:
            same_name = list(
                self.session.scalars(
                    select(BusinessModel)
                    .where(BusinessModel.normalized_name == normalized_name)
                    .order_by(BusinessModel.created_at)
                    .limit(10)
                )
            )
            address_key = _normalized_address(address)
            location_matches = [
                business
                for business in same_name
                if (
                    address_key
                    and address_key == _normalized_address(business.address)
                )
                or (
                    latitude is not None
                    and longitude is not None
                    and business.latitude is not None
                    and business.longitude is not None
                    and haversine_distance_km(
                        latitude,
                        longitude,
                        business.latitude,
                        business.longitude,
                    )
                    <= 0.25
                )
            ]
            if len(location_matches) == 1:
                method = (
                    "name_and_address"
                    if address_key
                    and address_key == _normalized_address(location_matches[0].address)
                    else "name_and_coordinates"
                )
                return IdentityResolution(location_matches[0], method)
            if len(location_matches) > 1:
                return IdentityResolution(
                    None,
                    "created",
                    conflict_reason="name and location match multiple canonical businesses",
                    candidate_ids=tuple(sorted(item.id for item in location_matches)),
                )

        if normalized_name and geography:
            business = self.session.scalar(
                select(BusinessModel)
                .where(
                    BusinessModel.normalized_name == normalized_name,
                    BusinessModel.geography == geography,
                )
                .order_by(BusinessModel.created_at)
                .limit(1)
            )
            if business:
                return IdentityResolution(business, "name_and_geography")

        if normalized_name:
            same_name = list(
                self.session.scalars(
                    select(BusinessModel)
                    .where(BusinessModel.normalized_name == normalized_name)
                    .order_by(BusinessModel.created_at)
                    .limit(10)
                )
            )
            incompatible_candidates.update({item.id: item for item in same_name})
        if incompatible_candidates:
            return IdentityResolution(
                None,
                "created",
                conflict_reason=(
                    "strong identifier conflicts with the business name"
                    if domain or phone
                    else "business name exists without enough location evidence to merge"
                ),
                candidate_ids=tuple(sorted(incompatible_candidates)),
            )
        return IdentityResolution(None, "created")

    def _upsert_contact(
        self,
        *,
        business: BusinessModel,
        email: str | None,
        raw: dict[str, Any],
        allow_raw_email: bool = True,
    ) -> ContactModel | None:
        normalized_email = normalize_email(email)
        if not normalized_email and allow_raw_email:
            normalized_email = email_from_raw(raw)
        phone = phone_from_raw(raw)
        name = contact_name_from_raw(raw)
        if not any([normalized_email, phone, name]):
            return None

        now = utcnow()
        contact = self._find_contact(business_id=business.id, email=normalized_email, phone=phone)
        if contact is None:
            contact = ContactModel(
                id=new_id("contact"),
                business_id=business.id,
                name=name,
                role=_role_from_raw(raw),
                email=normalized_email,
                phone=phone,
                verification_status="unverified",
                first_seen_at=now,
                last_seen_at=now,
            )
            self.session.add(contact)
            self.session.flush()
            return contact

        contact.name = contact.name or name
        contact.role = contact.role or _role_from_raw(raw)
        contact.email = contact.email or normalized_email
        contact.phone = contact.phone or phone
        contact.last_seen_at = now
        self.session.flush()
        return contact

    def _find_contact(
        self,
        *,
        business_id: str,
        email: str | None,
        phone: str | None,
    ) -> ContactModel | None:
        if email:
            contact = self.session.scalar(
                select(ContactModel)
                .where(ContactModel.business_id == business_id, ContactModel.email == email)
                .order_by(ContactModel.created_at)
                .limit(1)
            )
            if contact:
                return contact
        if phone:
            return self.session.scalar(
                select(ContactModel)
                .where(ContactModel.business_id == business_id, ContactModel.phone == phone)
                .order_by(ContactModel.created_at)
                .limit(1)
            )
        return None

    def _record_evidence(
        self,
        *,
        business: BusinessModel,
        source: str,
        query: str | None,
        raw: dict[str, Any],
        append: bool = False,
    ) -> BusinessAttributeModel:
        now = utcnow()
        # Keep one latest provider snapshot per business/source inside the
        # existing attributes table. Derived attributes store only their typed
        # values and compact provenance columns.
        snapshot = deepcopy(raw)
        external_id = external_id_from_raw(snapshot)
        signature = query_signature(source=source, query=query)
        content_hash = stable_content_hash(snapshot)

        if not append:
            candidates = self.session.scalars(
                select(BusinessAttributeModel)
                .where(
                    BusinessAttributeModel.business_id == business.id,
                    BusinessAttributeModel.attribute_key
                    == source_payload_attribute_key(source),
                    BusinessAttributeModel.source == source,
                    BusinessAttributeModel.evidence_hash == content_hash,
                )
                .order_by(BusinessAttributeModel.observed_at.desc())
                .limit(25)
            )
            fingerprint = meaningful_observation_hash(snapshot)
            for existing in candidates:
                if meaningful_observation_hash(existing.raw_payload or {}) == fingerprint:
                    return existing

        observation = BusinessAttributeRepository(self.session).upsert(
            business.id,
            BusinessAttributeValue(
                key=source_payload_attribute_key(source),
                value=business.display_name,
                observed_at=now,
                source_provider=source,
                source_external_id=external_id,
                source_query_signature=signature,
                evidence_hash=content_hash,
                source_url=source_url_from_raw(snapshot),
                evidence=snapshot,
                confidence=100,
            ),
        )
        return observation

    def _niche_embedding_matches(
        self,
        *,
        query_embedding: list[float],
        niche_id: str,
        market_key: str | None,
        limit: int,
        min_score: float,
    ) -> list[NicheBusinessMatch]:
        statement = (
            select(BusinessModel, BusinessNicheMembershipModel)
            .join(
                BusinessNicheMembershipModel,
                BusinessNicheMembershipModel.business_id == BusinessModel.id,
            )
            .where(BusinessModel.embedding.is_not(None))
            .where(BusinessNicheMembershipModel.niche_id == niche_id)
            .where(active_membership_condition())
            .order_by(BusinessNicheMembershipModel.last_seen_at.desc())
            .limit(max(limit * 20, 200))
        )
        if self.session.info.get("google_places_paused"):
            statement = statement.where(without_google_inventory())
        matches: list[NicheBusinessMatch] = []
        for business, membership in self.session.execute(statement).all():
            if not market_is_compatible(market_key, membership.market_key):
                continue
            if business.status != "active" or not business_is_publishable(
                self.session,
                business_id=business.id,
                niche_id=membership.niche_id,
                market_key=membership.market_key,
            ):
                continue
            score = cosine_similarity(query_embedding, business.embedding)
            if score >= min_score:
                matches.append(NicheBusinessMatch(score, business, membership))
        matches.sort(
            key=lambda item: (
                item.similarity or 0,
                item.membership.confidence,
                item.membership.last_seen_at,
            ),
            reverse=True,
        )
        return matches[:limit]

    def _niche_membership_matches(
        self,
        *,
        niche_id: str,
        market_key: str | None,
        limit: int,
    ) -> list[NicheBusinessMatch]:
        statement = (
            select(BusinessModel, BusinessNicheMembershipModel)
            .join(
                BusinessNicheMembershipModel,
                BusinessNicheMembershipModel.business_id == BusinessModel.id,
            )
            .where(BusinessNicheMembershipModel.niche_id == niche_id)
            .where(active_membership_condition())
            .order_by(
                BusinessNicheMembershipModel.confidence.desc(),
                BusinessNicheMembershipModel.last_seen_at.desc(),
            )
            .limit(max(limit * 5, 50))
        )
        if self.session.info.get("google_places_paused"):
            statement = statement.where(without_google_inventory())
        matches = [
            NicheBusinessMatch(None, business, membership)
            for business, membership in self.session.execute(statement).all()
            if market_is_compatible(market_key, membership.market_key)
            and business.status == "active"
            and business_is_publishable(
                self.session,
                business_id=business.id,
                niche_id=membership.niche_id,
                market_key=membership.market_key,
            )
        ]
        return matches[:limit]

    def _latest_observation_for_business(self, business_id: str) -> BusinessAttributeModel | None:
        return next(
            (
                observation
                for observation in self.session.scalars(
                    select(BusinessAttributeModel)
                    .where(
                        BusinessAttributeModel.business_id == business_id,
                        BusinessAttributeModel.attribute_key.startswith(
                            SOURCE_PAYLOAD_PREFIX
                        ),
                    )
                    .order_by(BusinessAttributeModel.observed_at.desc())
                )
                if not observation_is_quarantined(self.session, observation)
            ),
            None,
        )

    def _backfill_niche_semantic_fields(
        self,
        *,
        niche_id: str,
        request_market_key: str | None,
        limit: int,
    ) -> None:
        statement = (
            select(BusinessModel, BusinessNicheMembershipModel)
            .join(
                BusinessNicheMembershipModel,
                BusinessNicheMembershipModel.business_id == BusinessModel.id,
            )
            .where(BusinessNicheMembershipModel.niche_id == niche_id)
            .where(active_membership_condition())
            .where(or_(BusinessModel.semantic_text.is_(None), BusinessModel.embedding.is_(None)))
            .order_by(BusinessNicheMembershipModel.last_seen_at.desc())
            .limit(limit)
        )
        if self.session.info.get("google_places_paused"):
            statement = statement.where(without_google_inventory())
        now = utcnow()
        changed = False
        for business, membership in self.session.execute(statement).all():
            if not market_is_compatible(request_market_key, membership.market_key):
                continue
            observation = self._membership_observation(membership)
            raw = observation.raw_payload if observation is not None else {}
            profile = business_semantic_profile(
                company_name=business.display_name,
                website_url=business.website_url,
                geography=business.geography,
                description=_description_from_raw(raw) or business.semantic_text,
                source=observation.source if observation is not None else "canonical_cache",
                raw=raw,
            )
            previous_semantic_text = business.semantic_text
            if profile.text:
                business.semantic_text = profile.text
                changed = True
                if (
                    not business.embedding
                    or previous_semantic_text != profile.text
                    or business.embedding_model != self.embedding.model
                ):
                    self._refresh_embedding_if_needed(business, profile.text, now=now)
        if changed:
            self.session.flush()

    def _membership_observation(
        self,
        membership: BusinessNicheMembershipModel,
    ) -> BusinessAttributeModel | None:
        for evidence in reversed(membership.evidence or []):
            evidence_id = evidence.get("source_evidence_id")
            if evidence_id:
                observation = self.session.get(BusinessAttributeModel, evidence_id)
                if observation is not None:
                    return observation
        return self._latest_observation_for_business(membership.business_id)

    def _record_discovered_membership(
        self,
        *,
        business: BusinessModel,
        observation: BusinessAttributeModel,
        source: str,
        raw: dict[str, Any],
    ) -> None:
        source_inputs, source_input = source_inputs_from_raw(raw)
        if not source_inputs:
            return
        resolution = resolve_niche(
            self.session,
            source_inputs=source_inputs,
            source_input=source_input,
        )
        if resolution is None:
            return
        if resolution.match_type == "lexical" and not lexical_resolution_has_taxonomy_evidence(
            self.session,
            resolution,
            source_inputs=source_inputs,
            source_input=source_input,
        ):
            return
        market = resolution.market_key or business.geography
        market_key = canonical_market_key(market) or "unknown"
        membership = self.session.scalar(
            select(BusinessNicheMembershipModel)
            .where(
                BusinessNicheMembershipModel.business_id == business.id,
                BusinessNicheMembershipModel.niche_id == resolution.niche_id,
                BusinessNicheMembershipModel.market_key.in_(market_key_aliases(market) or (market_key,)),
            )
            .order_by(
                (BusinessNicheMembershipModel.market_key == market_key).desc(),
                BusinessNicheMembershipModel.id,
            )
            .limit(1)
        )
        evidence = {
            "type": "discovery_association",
            "source": source,
            "query": source_input,
            "source_evidence_id": observation.id,
            "resolution_type": resolution.match_type,
            "resolution_score": resolution.score,
        }
        now = utcnow()
        if membership is None:
            self.session.add(
                BusinessNicheMembershipModel(
                    id=new_id("bizniche"),
                    business_id=business.id,
                    niche_id=resolution.niche_id,
                    market_key=market_key,
                    confidence=resolution.score,
                    evidence=[evidence],
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
            self.session.flush()
            return
        membership.confidence = max(membership.confidence, resolution.score)
        membership.evidence = _append_unique_membership_evidence(membership.evidence, evidence)
        membership.last_seen_at = now
        self.session.flush()

    def _refresh_embedding_if_needed(
        self,
        business: BusinessModel,
        semantic_text: str,
        *,
        now,
    ) -> None:
        if not semantic_text:
            return
        embedding = self.embedding.embed_text(semantic_text)
        if not embedding:
            return
        business.embedding = embedding
        business.embedding_model = self.embedding.model
        business.embedding_updated_at = now


def _query_from_raw(raw: dict[str, Any]) -> str | None:
    for layer in iter_raw_layers(raw):
        source_input = layer.get("source_input")
        if isinstance(source_input, dict):
            query = query_from_source_input(source_input)
            if query:
                return query
    for layer in iter_raw_layers(raw):
        for key in ("discovery_query", "query", "search_query"):
            value = layer.get(key)
            if isinstance(value, str) and value.strip():
                geography = layer.get("discovery_geography")
                if (
                    isinstance(geography, str)
                    and geography.strip()
                    and geography.lower() not in value.lower()
                ):
                    return f"{normalize_text(value)} {normalize_text(geography)}"
                return normalize_text(value)
    return None


def _address_from_raw(raw: dict[str, Any]) -> str | None:
    for layer in iter_raw_layers(raw):
        for key in ("formattedAddress", "address", "fullAddress", "location"):
            value = layer.get(key)
            if isinstance(value, str) and value.strip():
                return normalize_text(value)
    return None


def _normalized_address(value: str | None) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).split())


def _description_from_raw(raw: dict[str, Any]) -> str | None:
    for layer in iter_raw_layers(raw):
        for key in ("snippet", "description", "summary", "editorialSummary"):
            value = layer.get(key)
            if isinstance(value, str) and value.strip():
                return normalize_text(value)
            if isinstance(value, dict):
                text = value.get("text")
                if isinstance(text, str) and text.strip():
                    return normalize_text(text)
    return None


def _role_from_raw(raw: dict[str, Any]) -> str | None:
    for layer in iter_raw_layers(raw):
        for key in ("contact_role", "contactRole", "role", "job_title", "jobTitle"):
            value = layer.get(key)
            if isinstance(value, str) and value.strip():
                return normalize_text(value)
    return None


def _prefer_existing(existing: str | None, candidate: str | None) -> str:
    if existing and existing.strip():
        return existing
    return candidate or ""


def _business_names_are_compatible(first: str, second: str) -> bool:
    if not first or not second:
        return True
    if first == second:
        return True
    first_tokens = set(first.split())
    second_tokens = set(second.split())
    if min(len(first_tokens), len(second_tokens)) >= 2 and (
        first_tokens <= second_tokens or second_tokens <= first_tokens
    ):
        return True
    overlap = len(first_tokens & second_tokens)
    return overlap / max(len(first_tokens | second_tokens), 1) >= 0.6


def _observation_to_search_result(
    observation: BusinessAttributeModel,
    business: BusinessModel,
) -> dict[str, Any]:
    raw = observation.raw_payload or {}
    nested = raw.get("raw") if isinstance(raw.get("raw"), dict) else {}
    title = (
        _first_cached_text(raw, nested, ("title", "company_name", "name"))
        or business.display_name
    )
    url = (
        _first_cached_text(
            raw,
            nested,
            ("url", "website_url", "websiteUri"),
        )
        or business.website_url
    )
    snippet = _first_cached_text(raw, nested, ("snippet", "description", "summary"))
    geography = (
        _first_cached_text(raw, nested, ("geography", "formattedAddress", "address"))
        or business.geography
    )
    contact_email = _first_cached_text(raw, nested, ("contact_email", "contactEmail", "email"))
    contact_email = contact_email or _first_contact_email(business)
    result_source = _first_cached_text(raw, nested, ("source",)) or observation.source
    return {
        "title": title,
        "url": url,
        "snippet": snippet,
        "geography": geography,
        "contact_email": contact_email,
        "source": result_source,
        "raw": {
            **raw,
            "match_origin": "business_index",
            "canonical_business_id": business.id,
            "source_evidence_id": observation.id,
        },
    }


def _business_to_search_result(business: BusinessModel) -> dict[str, Any]:
    return {
        "title": business.display_name,
        "url": business.website_url,
        "snippet": business.semantic_text,
        "geography": business.geography,
        "contact_email": _first_contact_email(business),
        "source": "business_index",
        "raw": {
            "match_origin": "business_index",
            "canonical_business_id": business.id,
        },
    }


def _first_contact_email(business: BusinessModel) -> str | None:
    for contact in business.contacts:
        if contact.email:
            return contact.email
    return None


def _first_cached_text(
    raw: dict[str, Any],
    nested: dict[str, Any],
    keys: tuple[str, ...],
) -> str | None:
    for source in (raw, nested):
        for key in keys:
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return normalize_text(value)
            if isinstance(value, (int, float)):
                return str(value)
    return None


def _append_unique_membership_evidence(
    existing: list[dict[str, Any]] | None,
    evidence: dict[str, Any],
) -> list[dict[str, Any]]:
    rows = list(existing or [])
    evidence_key = (
        evidence.get("type"),
        evidence.get("source"),
        evidence.get("source_evidence_id"),
    )
    for row in rows:
        row_key = (
            row.get("type"),
            row.get("source"),
            row.get("source_evidence_id"),
        )
        if row_key == evidence_key:
            return rows
    return [*rows, evidence]


def _membership_batch_id(evidence: list[dict[str, Any]] | None) -> str | None:
    """Read legacy batch provenance from evidence without a batch table/column."""
    for row in reversed(list(evidence or [])):
        value = row.get("batch_id")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None
