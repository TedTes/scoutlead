from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
import math
import re
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from canonical.business_entity import google_place_is_business_profile
from canonical.normalization import normalize_business_name, normalize_domain
from canonical.repository import CanonicalLeadLink, CanonicalRepository
from canonical.website_evidence import trusted_website_evidence
from canonical.website_enrichment import (
    SOURCE_NAME,
    BusinessTarget,
    EnrichmentSummary,
    WebsiteEnrichmentClient,
    enrich_business_pool,
)
from business_attributes.core_attributes import sync_branch_page_attributes
from business_attributes.source_payloads import SOURCE_PAYLOAD_PREFIX
from business_index.eligibility import searchable_business_conditions
from db.models import (
    BusinessModel,
    CampaignModel,
    ContactModel,
    LeadModel,
    BusinessAttributeModel,
)
from shared.utils import normalize_url, utcnow
from tools.discovery.google_places import GooglePlacesDiscoveryAdapter
from tools.google_places_budget import GooglePlacesRequestLimitReached
from tools.search import SearchResult, SearchTool
from tools.verify import EmailVerificationTool


WEBSITE_PRESENCE_SOURCE = "website_presence_check"
BLOCKED_CONFIRMATION_HOSTS = (
    "bbb.",
    "birdeye.com",
    "callupcontact.com",
    "chamberofcommerce.",
    "cylex.",
    "facebook.com",
    "firmania.",
    "instagram.com",
    "linkedin.com",
    "mapquest.",
    "profilecanada.com",
    "cbinsights.com",
    "leadiq.com",
    "trustedpros.ca",
    "wheree.com",
    "yelp.",
    "yellowpages.",
    "google.com",
    "google.ca",
    "homestars.com",
    "houzz.",
    "yahoo.com",
)

GENERIC_BUSINESS_NAME_TOKENS = {
    "and",
    "best",
    "company",
    "contracting",
    "contractor",
    "decor",
    "decorating",
    "exterior",
    "home",
    "house",
    "inc",
    "interior",
    "local",
    "ltd",
    "north",
    "painting",
    "painter",
    "painters",
    "professional",
    "scarborough",
    "service",
    "services",
    "the",
    "toronto",
    "york",
}

PUBLIC_EMAIL_DOMAINS = {
    "aol.com",
    "gmail.com",
    "hotmail.com",
    "icloud.com",
    "live.com",
    "msn.com",
    "outlook.com",
    "proton.me",
    "protonmail.com",
    "yahoo.ca",
    "yahoo.com",
}


@dataclass
class MissingWebsiteAudit:
    confirmed_absent: int = 0


@dataclass
class WebsiteConfirmation:
    website_url: str | None
    query: str
    completed: bool = False
    negative_supported: bool = False
    google_profile_matched: bool = False
    google_website_listed: bool | None = None
    google_result: SearchResult | None = None
    checks: list[dict] | None = None
    failures: list[str] | None = None

    def __post_init__(self) -> None:
        self.checks = list(self.checks or [])
        self.failures = list(self.failures or [])


class BusinessOpportunityAuditor:
    """Audit the exact businesses selected for a search or recurring delivery."""

    def __init__(
        self,
        *,
        session: Session,
        verifier: EmailVerificationTool | None,
        timeout_seconds: float,
        search: SearchTool | None = None,
        google_places: GooglePlacesDiscoveryAdapter | None = None,
        workers: int = 4,
        browser_render_endpoint: str | None = None,
        browser_render_api_key: str | None = None,
    ) -> None:
        self.session = session
        self.verifier = verifier
        self.search = search
        self.google_places = google_places
        self.timeout_seconds = timeout_seconds
        self.workers = max(1, workers)
        self.browser_render_endpoint = browser_render_endpoint
        self.browser_render_api_key = browser_render_api_key
        self.website_inspector = WebsiteEnrichmentClient(
            timeout_seconds=timeout_seconds,
            max_pages_per_business=1,
            page_delay_seconds=0,
            browser_render_endpoint=browser_render_endpoint,
            browser_render_api_key=browser_render_api_key,
        )

    def audit_campaign(
        self,
        campaign_id: str,
        *,
        category: str | None,
        market: str | None,
    ) -> EnrichmentSummary:
        leads = list(
            self.session.scalars(
                select(LeadModel).where(LeadModel.campaign_id == campaign_id)
            )
        )
        business_ids = list(
            dict.fromkeys(lead.business_id for lead in leads if lead.business_id)
        )
        website_policy = self._campaign_website_policy(campaign_id)
        missing_website_audit = self._audit_missing_websites(leads)
        website_business_ids = business_ids
        if website_policy == "missing":
            website_business_ids = []
        summary = enrich_business_pool(
            self.session,
            category=category,
            market=market,
            limit=len(website_business_ids),
            include_with_email=True,
            refresh=True,
            verify=self.verifier is not None,
            timeout_seconds=self.timeout_seconds,
            max_pages_per_business=5,
            page_delay_seconds=0,
            commit_every=max(1, len(business_ids)),
            verifier=self.verifier,
            mark_attempted=True,
            workers=self.workers,
            business_ids=website_business_ids,
            opportunity_policy=website_policy,
            browser_render_endpoint=self.browser_render_endpoint,
            browser_render_api_key=self.browser_render_api_key,
        )
        summary.selected += missing_website_audit.confirmed_absent
        summary.inspected += missing_website_audit.confirmed_absent
        summary.with_digital_opportunity += missing_website_audit.confirmed_absent
        summary.high_digital_opportunity += missing_website_audit.confirmed_absent
        summary.written += missing_website_audit.confirmed_absent
        self._synchronize_leads(leads, business_ids)
        return summary

    def audit_businesses(
        self,
        business_ids: list[str],
        *,
        category: str | None,
        market: str | None,
        opportunity_policy: str = "any",
    ) -> EnrichmentSummary:
        """Audit canonical businesses after live discovery has stored them."""
        unique_ids = list(dict.fromkeys(business_ids))
        businesses = list(
            self.session.scalars(
                select(BusinessModel).where(
                    BusinessModel.id.in_(unique_ids),
                    *searchable_business_conditions(),
                )
            )
        )
        observations: dict[str, list[dict]] = defaultdict(list)
        for observation in self.session.scalars(
            select(BusinessAttributeModel)
            .where(
                BusinessAttributeModel.business_id.in_(unique_ids),
                BusinessAttributeModel.attribute_key.startswith(SOURCE_PAYLOAD_PREFIX),
            )
            .order_by(BusinessAttributeModel.observed_at.desc())
        ):
            observations[observation.business_id].append(
                {
                    **observation.raw_payload,
                    "_observation_source": observation.source,
                    "_observed_at": observation.observed_at.isoformat(),
                }
            )

        missing = self._audit_missing_business_websites(businesses, observations)
        website_ids = [business.id for business in businesses if business.website_url]
        if opportunity_policy == "missing":
            website_ids = []
        summary = enrich_business_pool(
            self.session,
            category=category,
            market=market,
            limit=len(website_ids),
            include_with_email=True,
            refresh=True,
            verify=False,
            timeout_seconds=self.timeout_seconds,
            max_pages_per_business=2,
            page_delay_seconds=0,
            commit_every=max(1, len(unique_ids)),
            verifier=self.verifier,
            mark_attempted=True,
            workers=self.workers,
            business_ids=website_ids,
            opportunity_policy=opportunity_policy,
            browser_render_endpoint=self.browser_render_endpoint,
            browser_render_api_key=self.browser_render_api_key,
        )
        summary.selected += missing.confirmed_absent
        summary.inspected += missing.confirmed_absent
        summary.with_digital_opportunity += missing.confirmed_absent
        summary.high_digital_opportunity += missing.confirmed_absent
        summary.written += missing.confirmed_absent
        return summary

    def _audit_missing_business_websites(
        self,
        businesses: list[BusinessModel],
        observations: dict[str, list[dict]],
    ) -> MissingWebsiteAudit:
        canonical = CanonicalRepository(self.session)
        audit = MissingWebsiteAudit()
        for business in businesses:
            raw_sources = observations.get(business.id, [])
            google_website_url = _google_listed_website(raw_sources)
            google_lists_no_website = _google_lists_no_website(raw_sources)
            phone = business.phone or _raw_text(raw_sources, "nationalPhoneNumber")
            source_url = _raw_text(raw_sources, "googleMapsUri") or _raw_text(
                raw_sources, "source_url"
            )
            if google_website_url:
                business = canonical.business_for_website_evidence(
                    business=business,
                    website_url=google_website_url,
                )
                business.website_url = google_website_url
                business.domain = normalize_domain(google_website_url)
                canonical.record_business_evidence(
                    business=business,
                    source=WEBSITE_PRESENCE_SOURCE,
                    raw=_website_presence_evidence(
                        business=business,
                        phone=phone,
                        maps_url=source_url,
                        confirmation_query="Google Business Profile website",
                        status="website_found_during_confirmation",
                        label="Website found",
                        message="Google Business Profile lists a business website.",
                        score=0,
                        level="none",
                        confirmation_attempted=True,
                        website_url=google_website_url,
                        google_website_listed=True,
                        confirmation_checks=[
                            {"provider": "google_places", "status": "matched"}
                        ],
                    ),
                )
                continue
            if business.website_url:
                if not google_lists_no_website:
                    continue
                trusted = next(
                    (
                        evidence
                        for raw in raw_sources
                        if (
                            evidence := trusted_website_evidence(
                                source=str(raw.get("_observation_source") or ""),
                                payload=raw,
                                business_name=business.display_name,
                                business_phone=business.phone,
                            )
                        )
                        is not None
                    ),
                    None,
                )
                if trusted is not None:
                    business = canonical.business_for_website_evidence(
                        business=business,
                        website_url=trusted.url,
                    )
                    business.website_url = trusted.url
                    business.domain = normalize_domain(trusted.url)
                    sync_branch_page_attributes(self.session, business)
                    continue
                business.website_url = None
                business.domain = None
                sync_branch_page_attributes(self.session, business)
            if not phone and not source_url:
                continue
            confirmation = self._confirm_website(
                business,
                google_already_checked=google_lists_no_website,
            )
            if confirmation.google_result is not None:
                google_link = self._record_google_confirmation(
                    canonical,
                    business,
                    confirmation.google_result,
                    confirmation.query,
                )
                if google_link.business_id and google_link.business_id != business.id:
                    continue
            if confirmation.website_url:
                business = canonical.business_for_website_evidence(
                    business=business,
                    website_url=confirmation.website_url,
                )
                business.website_url = confirmation.website_url
                business.domain = normalize_domain(confirmation.website_url)
                canonical.record_business_evidence(
                    business=business,
                    source=WEBSITE_PRESENCE_SOURCE,
                    raw=_website_presence_evidence(
                        business=business,
                        phone=phone,
                        maps_url=source_url,
                        confirmation_query=confirmation.query,
                        status="website_found_during_confirmation",
                        label="Website found",
                        message="A credible business website was found during confirmation.",
                        score=0,
                        level="none",
                        confirmation_attempted=True,
                        website_url=confirmation.website_url,
                        google_website_listed=confirmation.google_website_listed,
                        confirmation_checks=confirmation.checks,
                        confirmation_failures=confirmation.failures,
                    ),
                )
                continue
            confirmed_missing = confirmation.negative_supported
            web_confirmation_completed = any(
                check.get("provider") == "configured_search"
                and check.get("status") == "completed"
                for check in confirmation.checks or []
            )
            google_confirmed_omission = (
                confirmation.google_profile_matched
                and confirmation.google_website_listed is False
                and not web_confirmation_completed
            )
            canonical.record_business_evidence(
                business=business,
                source=WEBSITE_PRESENCE_SOURCE,
                raw=_website_presence_evidence(
                    business=business,
                    phone=phone,
                    maps_url=source_url,
                    confirmation_query=confirmation.query,
                    status=(
                        "no_website_listed"
                        if google_confirmed_omission
                        else "no_website_found"
                        if confirmed_missing
                        else "verification_incomplete"
                    ),
                    label=(
                        "No website listed"
                        if google_confirmed_omission
                        else "Website not confirmed"
                        if confirmed_missing
                        else "Website verification incomplete"
                    ),
                    message=(
                        "A matching Google Business Profile has no website listed."
                        if google_confirmed_omission
                        else "The source profile has no website listed, and completed "
                        "verification did not identify a matching active website."
                        if confirmed_missing
                        else "The source omitted a website, but verification did not "
                        "complete; website status remains unknown."
                    ),
                    score=35 if confirmed_missing else 0,
                    level="moderate" if confirmed_missing else "none",
                    confirmation_attempted=confirmation.completed,
                    google_website_listed=confirmation.google_website_listed,
                    confirmation_checks=confirmation.checks,
                    confirmation_failures=confirmation.failures,
                ),
            )
        self.session.commit()
        return audit

    def _campaign_website_policy(self, campaign_id: str) -> str:
        if not hasattr(self.session, "get"):
            return "any"
        campaign = self.session.get(CampaignModel, campaign_id)
        if campaign is None:
            return "any"
        return str((campaign.source_inputs or {}).get("website_policy") or "any")

    def _audit_missing_websites(self, leads: list[LeadModel]) -> MissingWebsiteAudit:
        canonical = CanonicalRepository(self.session)
        audit = MissingWebsiteAudit()
        changed = False
        seen_business_ids: set[str] = set()
        for lead in leads:
            if not lead.business_id or lead.business_id in seen_business_ids:
                continue
            seen_business_ids.add(lead.business_id)
            business = self.session.get(BusinessModel, lead.business_id)
            if business is None or business.website_url or lead.website_url:
                continue
            if _raw_text(lead.raw_sources, "businessStatus") != "OPERATIONAL":
                continue
            phone = business.phone or _raw_text(lead.raw_sources, "nationalPhoneNumber")
            maps_url = _raw_text(lead.raw_sources, "googleMapsUri") or _raw_text(
                lead.raw_sources, "source_url"
            )
            if not phone and not maps_url:
                continue

            confirmation = self._confirm_website(
                business,
                google_already_checked=_sources_include_google(lead.raw_sources),
            )
            if confirmation.google_result is not None:
                google_link = self._record_google_confirmation(
                    canonical,
                    business,
                    confirmation.google_result,
                    confirmation.query,
                )
                if google_link.business_id and google_link.business_id != business.id:
                    continue
            if confirmation.website_url:
                business = canonical.business_for_website_evidence(
                    business=business,
                    website_url=confirmation.website_url,
                )
                business.website_url = confirmation.website_url
                business.domain = normalize_domain(confirmation.website_url)
                lead.website_url = confirmation.website_url
                raw = _website_presence_evidence(
                    business=business,
                    phone=phone,
                    maps_url=maps_url,
                    confirmation_query=confirmation.query,
                    status="website_found_during_confirmation",
                    label="Website found",
                    message="A credible business website was found during confirmation.",
                    score=0,
                    level="none",
                    confirmation_attempted=True,
                    website_url=confirmation.website_url,
                    google_website_listed=confirmation.google_website_listed,
                    confirmation_checks=confirmation.checks,
                    confirmation_failures=confirmation.failures,
                )
                canonical.record_business_evidence(
                    business=business,
                    source=WEBSITE_PRESENCE_SOURCE,
                    raw=raw,
                )
                changed = True
                continue

            web_confirmation_completed = any(
                check.get("provider") == "configured_search"
                and check.get("status") == "completed"
                for check in confirmation.checks or []
            )
            google_confirmed_omission = (
                confirmation.google_profile_matched
                and confirmation.google_website_listed is False
                and not web_confirmation_completed
            )
            status = (
                "no_website_listed"
                if google_confirmed_omission
                else "no_website_found"
                if confirmation.negative_supported
                else "verification_incomplete"
            )
            label = (
                "No website listed"
                if google_confirmed_omission
                else "Website not confirmed"
                if confirmation.negative_supported
                else "Website verification incomplete"
            )
            message = (
                "Google Business Profile has no website listed."
                if google_confirmed_omission
                else "The source profile has no website listed, and completed verification "
                "did not identify a matching active website."
                if confirmation.negative_supported
                else "The source omitted a website, but verification did not complete; "
                "website status remains unknown."
            )
            raw = _website_presence_evidence(
                business=business,
                phone=phone,
                maps_url=maps_url,
                confirmation_query=confirmation.query,
                status=status,
                label=label,
                message=message,
                score=35 if confirmation.negative_supported else 0,
                level="moderate" if confirmation.negative_supported else "none",
                confirmation_attempted=confirmation.completed,
                google_website_listed=confirmation.google_website_listed,
                confirmation_checks=confirmation.checks,
                confirmation_failures=confirmation.failures,
            )
            canonical.record_business_evidence(
                business=business,
                source=WEBSITE_PRESENCE_SOURCE,
                raw=raw,
            )
            changed = True
        if changed:
            self.session.commit()
        return audit

    def _confirm_website(
        self,
        business: BusinessModel,
        *,
        google_already_checked: bool = False,
    ) -> WebsiteConfirmation:
        queries = _website_confirmation_queries(business)
        default_query = queries[0]
        checks: list[dict] = []
        failures: list[str] = []
        for website_url in self._contact_domain_candidates(business):
            resolved_url = self._inspect_active_website(business, website_url)
            checks.append(
                {
                    "provider": "contact_domain",
                    "status": "matched" if resolved_url else "not_active",
                    "query": website_url,
                }
            )
            if resolved_url:
                return WebsiteConfirmation(
                    website_url=resolved_url,
                    query=f"first-party email domain: {website_url}",
                    completed=True,
                    checks=checks,
                )

        google_profile_matched = google_already_checked
        google_website_listed: bool | None = False if google_already_checked else None
        google_result: SearchResult | None = None
        negative_supported = google_already_checked
        completed = google_already_checked
        if google_already_checked:
            checks.append(
                {
                    "provider": "google_places",
                    "status": "cached_match_without_website",
                }
            )
        elif self.google_places is not None and self.google_places.is_configured:
            google_query = _google_place_confirmation_query(business)
            try:
                google_results = self.google_places.lookup(google_query, limit=5)
                completed = True
                google_result = next(
                    (
                        result
                        for result in google_results
                        if _google_place_matches_business(result, business)
                    ),
                    None,
                )
                google_profile_matched = google_result is not None
                checks.append(
                    {
                        "provider": "google_places",
                        "status": "matched" if google_result else "no_identity_match",
                        "query": google_query,
                        "result_count": len(google_results),
                    }
                )
                if google_result is not None:
                    google_website_listed = bool(normalize_url(google_result.url))
                    if google_website_listed:
                        return WebsiteConfirmation(
                            website_url=normalize_url(google_result.url),
                            query=google_query,
                            completed=True,
                            google_profile_matched=True,
                            google_website_listed=True,
                            google_result=google_result,
                            checks=checks,
                        )
                    negative_supported = True
            except GooglePlacesRequestLimitReached:
                raise
            except Exception as exc:
                failure = f"google_places: {exc}"
                failures.append(failure)
                checks.append(
                    {
                        "provider": "google_places",
                        "status": "failed",
                        "query": google_query,
                        "error": str(exc),
                    }
                )

        if self.search is None or not self.search.is_configured:
            return WebsiteConfirmation(
                website_url=None,
                query=default_query,
                completed=completed,
                negative_supported=negative_supported,
                google_profile_matched=google_profile_matched,
                google_website_listed=google_website_listed,
                google_result=google_result,
                checks=checks,
                failures=failures,
            )
        attempted_queries: list[str] = []
        seen_urls: set[str] = set()
        for query in queries[:2]:
            try:
                results = self.search.lookup(query, limit=8)
            except Exception as exc:
                failures.append(f"configured_search: {exc}")
                checks.append(
                    {
                        "provider": "configured_search",
                        "status": "failed",
                        "query": query,
                        "error": str(exc),
                    }
                )
                continue
            completed = True
            attempted_queries.append(query)
            checks.append(
                {
                    "provider": "configured_search",
                    "status": "completed",
                    "query": query,
                    "result_count": len(results),
                }
            )
            for result in results:
                normalized_result_url = normalize_url(result.url)
                if normalized_result_url in seen_urls:
                    continue
                if normalized_result_url:
                    seen_urls.add(normalized_result_url)
                website_url = _credible_business_website(
                    result.url,
                    result.title,
                    business.display_name,
                    result.snippet,
                    business.phone,
                    business.address or business.geography,
                )
                if not website_url:
                    continue
                resolved_url = self._inspect_active_website(business, website_url)
                if resolved_url:
                    return WebsiteConfirmation(
                        website_url=resolved_url,
                        query=query,
                        completed=True,
                        negative_supported=negative_supported,
                        google_profile_matched=google_profile_matched,
                        google_website_listed=google_website_listed,
                        google_result=google_result,
                        checks=checks,
                        failures=failures,
                    )
        negative_supported = negative_supported or bool(attempted_queries)
        return WebsiteConfirmation(
            website_url=None,
            query=" | ".join(attempted_queries) or default_query,
            completed=completed,
            negative_supported=negative_supported,
            google_profile_matched=google_profile_matched,
            google_website_listed=google_website_listed,
            google_result=google_result,
            checks=checks,
            failures=failures,
        )

    @staticmethod
    def _record_google_confirmation(
        canonical: CanonicalRepository,
        business: BusinessModel,
        result: SearchResult,
        query: str,
    ) -> CanonicalLeadLink:
        raw = {
            **result.raw,
            "query": query,
            "external_id": result.raw.get("id"),
            "provider_id": "google_places",
            "source_url": result.raw.get("googleMapsUri") or result.url,
            "website_url": result.url,
            "verification_scope": "entity",
            "verification_target_business_id": business.id,
            "fetched_at": utcnow().isoformat(),
        }
        return canonical.record_business_evidence(
            business=business,
            source="google_places",
            raw=raw,
        )

    def _contact_domain_candidates(self, business: BusinessModel) -> list[str]:
        candidates: list[str] = []
        contacts = self.session.scalars(
            select(ContactModel).where(ContactModel.business_id == business.id)
        )
        for contact in contacts:
            email = (contact.email or "").strip().casefold()
            if "@" not in email:
                continue
            domain = email.rsplit("@", 1)[-1].strip(". ")
            if domain in PUBLIC_EMAIL_DOMAINS or not _business_domain_matches(
                business.display_name, domain
            ):
                continue
            candidates.append(f"https://{domain}")
        return list(dict.fromkeys(candidates))

    def _inspect_active_website(
        self,
        business: BusinessModel,
        website_url: str,
    ) -> str | None:
        inspected = self.website_inspector.inspect(
            BusinessTarget(
                id=business.id,
                display_name=business.display_name,
                website_url=website_url,
                phone=business.phone,
                address=business.address,
                geography=business.geography,
                semantic_text=business.semantic_text,
            )
        )
        if inspected.availability_status != "active":
            return None
        resolved_url = next(iter(inspected.inspected_urls), website_url)
        return normalize_url(resolved_url)

    def _synchronize_leads(
        self,
        leads: list[LeadModel],
        business_ids: list[str],
    ) -> None:
        if not business_ids:
            return
        observations = list(
            self.session.scalars(
                select(BusinessAttributeModel)
                .where(
                    BusinessAttributeModel.business_id.in_(business_ids),
                    BusinessAttributeModel.attribute_key.startswith(SOURCE_PAYLOAD_PREFIX),
                    BusinessAttributeModel.source.in_(
                        [SOURCE_NAME, WEBSITE_PRESENCE_SOURCE]
                    ),
                )
                .order_by(BusinessAttributeModel.observed_at.desc())
            )
        )
        latest_observation = {}
        for observation in observations:
            latest_observation.setdefault(observation.business_id, observation)

        contacts_by_business: dict[str, list[ContactModel]] = defaultdict(list)
        for contact in self.session.scalars(
            select(ContactModel).where(ContactModel.business_id.in_(business_ids))
        ):
            contacts_by_business[contact.business_id].append(contact)

        for lead in leads:
            if not lead.business_id:
                continue
            observation = latest_observation.get(lead.business_id)
            if observation is not None and not _has_observation(lead, observation.id):
                lead.raw_sources = [
                    *list(lead.raw_sources or []),
                    {
                        "source": observation.source,
                        "source_url": observation.source_url,
                        "source_evidence_id": observation.id,
                        "raw": observation.raw_payload,
                    },
                ]
                flag_modified(lead, "raw_sources")

            contact = _best_contact(contacts_by_business.get(lead.business_id, []))
            if contact is None:
                continue
            lead.contact_id = contact.id
            lead.contact_email = contact.email
            lead.verification_status = contact.verification_status
            lead.verification_provider = contact.verification_provider
            lead.verification_checked_at = contact.verification_checked_at
            lead.verification_reason = contact.verification_reason
            lead.verification_score = contact.verification_score
            lead.verification_details = contact.verification_details
        self.session.commit()


def _best_contact(contacts: list[ContactModel]) -> ContactModel | None:
    candidates = [contact for contact in contacts if contact.email]
    if not candidates:
        return None
    status_rank = {
        "valid": 4,
        "risky": 3,
        "unverified": 2,
        "unknown": 1,
        "invalid": 0,
    }
    return max(
        candidates,
        key=lambda contact: (
            status_rank.get(contact.verification_status, 0),
            contact.verification_score or 0,
            contact.last_seen_at,
        ),
    )


def _has_observation(lead: LeadModel, observation_id: str) -> bool:
    return any(
        isinstance(source, dict)
        and source.get("source_evidence_id") == observation_id
        for source in lead.raw_sources or []
    )


def _website_presence_evidence(
    *,
    business: BusinessModel,
    phone: str | None,
    maps_url: str | None,
    confirmation_query: str,
    status: str,
    label: str,
    message: str,
    score: int,
    level: str,
    confirmation_attempted: bool,
    website_url: str | None = None,
    google_website_listed: bool | None = None,
    confirmation_checks: list[dict] | None = None,
    confirmation_failures: list[str] | None = None,
) -> dict:
    assessed_at = utcnow().isoformat()
    return {
        "external_id": f"{business.id}:website-presence",
        "query": confirmation_query,
        "source_url": website_url or maps_url,
        "website_presence": {
            "status": status,
            "label": label,
            "google_website_listed": google_website_listed,
            "confirmation_attempted": confirmation_attempted,
            "confirmation_checks": list(confirmation_checks or []),
            "confirmation_failures": list(confirmation_failures or []),
            "confirmed_at": assessed_at,
            "phone": phone,
            "google_maps_url": maps_url,
            "website_url": website_url,
        },
        "digital_opportunity": {
            "version": 1,
            "score": score,
            "level": level,
            "assessed_at": assessed_at,
            "signals": (
                []
                if status == "verification_incomplete"
                else [
                    {
                        "key": status,
                        "message": message,
                        "points": score,
                        "source_url": website_url or maps_url,
                        "value": label,
                    }
                ]
            ),
        },
    }


def _sources_include_google(value: object) -> bool:
    if isinstance(value, dict):
        source = str(
            value.get("_observation_source")
            or value.get("provider_id")
            or value.get("source")
            or ""
        ).strip().lower()
        if source in {"google_places", "google_places_seed"}:
            return True
        return any(_sources_include_google(item) for item in value.values())
    if isinstance(value, list):
        return any(_sources_include_google(item) for item in value)
    return False


def _google_place_confirmation_query(business: BusinessModel) -> str:
    location = business.address or business.geography or ""
    return " ".join(f"{business.display_name} {location}".split())


def _google_place_matches_business(
    result: SearchResult,
    business: BusinessModel,
) -> bool:
    if not google_place_is_business_profile(result.raw or {}):
        return False
    expected_name = normalize_business_name(business.display_name)
    result_name = normalize_business_name(result.title)
    if not expected_name or not result_name:
        return False
    name_similarity = SequenceMatcher(None, expected_name, result_name).ratio()
    if not (
        name_similarity >= 0.82
        or expected_name in result_name
        or result_name in expected_name
    ):
        return False

    expected_phone = re.sub(r"\D+", "", business.phone or "")[-10:]
    result_phone = re.sub(
        r"\D+", "", str(result.raw.get("nationalPhoneNumber") or "")
    )[-10:]
    if expected_phone and result_phone:
        return expected_phone == result_phone

    location = result.raw.get("location")
    if (
        business.latitude is not None
        and business.longitude is not None
        and isinstance(location, dict)
        and isinstance(location.get("latitude"), int | float)
        and isinstance(location.get("longitude"), int | float)
    ):
        return _distance_km(
            business.latitude,
            business.longitude,
            float(location["latitude"]),
            float(location["longitude"]),
        ) <= 3.0

    expected_location = business.address or business.geography or ""
    result_location = result.geography or str(result.raw.get("formattedAddress") or "")
    expected_postal = _postal_code(expected_location)
    result_postal = _postal_code(result_location)
    if expected_postal and result_postal:
        return expected_postal == result_postal

    expected_number = _street_number(expected_location)
    result_number = _street_number(result_location)
    expected_tokens = _confirmation_location_tokens(expected_location)
    result_tokens = set(normalize_business_name(result_location).split())
    if expected_number and result_number and expected_number == result_number:
        return not expected_tokens or bool(expected_tokens & result_tokens)
    return name_similarity >= 0.96 and bool(expected_tokens & result_tokens)


def _postal_code(value: str) -> str | None:
    match = re.search(r"\b([A-Z]\d[A-Z])\s*(\d[A-Z]\d)\b", value, re.IGNORECASE)
    return "".join(match.groups()).upper() if match else None


def _street_number(value: str) -> str | None:
    match = re.search(r"\b(\d+[A-Za-z]?)\b", value)
    return match.group(1).lower() if match else None


def _distance_km(
    latitude_a: float,
    longitude_a: float,
    latitude_b: float,
    longitude_b: float,
) -> float:
    radius_km = 6371.0088
    phi_a = math.radians(latitude_a)
    phi_b = math.radians(latitude_b)
    delta_phi = math.radians(latitude_b - latitude_a)
    delta_lambda = math.radians(longitude_b - longitude_a)
    haversine = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi_a) * math.cos(phi_b) * math.sin(delta_lambda / 2) ** 2
    )
    return radius_km * 2 * math.atan2(math.sqrt(haversine), math.sqrt(1 - haversine))


def _credible_business_website(
    value: str | None,
    result_title: str,
    business_name: str,
    result_snippet: str | None = None,
    business_phone: str | None = None,
    business_location: str | None = None,
) -> str | None:
    url = normalize_url(value)
    if not url:
        return None
    host = urlparse(url).netloc.casefold().removeprefix("www.")
    if not host or any(blocked in host for blocked in BLOCKED_CONFIRMATION_HOSTS):
        return None
    business_tokens = {
        token
        for token in normalize_business_name(business_name).split()
        if len(token) >= 3 and token not in GENERIC_BUSINESS_NAME_TOKENS
    }
    result_text = f"{result_title} {result_snippet or ''}".casefold()
    phone = re.sub(r"\D+", "", business_phone or "")[-10:]
    result_phone_text = re.sub(r"\D+", "", result_text)
    if phone and len(phone) == 10 and phone in result_phone_text:
        return url
    host_text = re.sub(r"[^a-z0-9]+", "", host)
    title_tokens = set(normalize_business_name(result_title).split())
    token_identity = bool(business_tokens) and all(
        token in host_text for token in business_tokens
    ) and business_tokens.issubset(title_tokens)
    domain_identity = _business_domain_matches(business_name, host)
    normalized_name = normalize_business_name(business_name)
    normalized_title = normalize_business_name(result_title)
    title_identity = (
        normalized_name in normalized_title
        or normalized_title in normalized_name
        or SequenceMatcher(None, normalized_name, normalized_title).ratio() >= 0.65
    )
    if not token_identity and not (domain_identity and title_identity):
        return None
    location_tokens = _confirmation_location_tokens(business_location)
    if location_tokens and not any(token in result_text for token in location_tokens):
        return None
    return url


def _business_domain_matches(business_name: str, domain: str) -> bool:
    host = normalize_domain(f"https://{domain}")
    if not host or host in PUBLIC_EMAIL_DOMAINS:
        return False
    if any(blocked in host for blocked in BLOCKED_CONFIRMATION_HOSTS):
        return False
    domain_label = host.split(".", 1)[0]
    business_compact = re.sub(
        r"[^a-z0-9]+", "", normalize_business_name(business_name)
    )
    domain_compact = re.sub(r"[^a-z0-9]+", "", domain_label)
    if not business_compact or not domain_compact:
        return False
    return SequenceMatcher(None, business_compact, domain_compact).ratio() >= 0.78


def _google_lists_no_website(sources: list[dict]) -> bool:
    for source in sources:
        if source.get("_observation_source") not in {
            "google_places",
            "google_places_seed",
        }:
            continue
        observed_at = source.get("_observed_at")
        if observed_at:
            try:
                observed = datetime.fromisoformat(str(observed_at).replace("Z", "+00:00"))
                if observed.tzinfo is None:
                    observed = observed.replace(tzinfo=UTC)
                if observed < utcnow() - timedelta(days=30):
                    continue
            except ValueError:
                continue
        return _google_listed_website([source]) is None
    return False


def _google_listed_website(sources: list[dict]) -> str | None:
    for source in sources:
        if source.get("_observation_source") not in {
            "google_places",
            "google_places_seed",
        }:
            continue
        listed_url = _raw_text([source], "website_url") or _raw_text(
            [source], "websiteUri"
        )
        return normalize_url(listed_url)
    return None


def _website_confirmation_queries(business: BusinessModel) -> list[str]:
    location = business.address or business.geography or ""
    locality = _locality_from_location(location)
    queries = [f'"{business.display_name}" {locality} official website'.strip()]
    if business.phone:
        queries.append(f'"{business.display_name}" "{business.phone}" website')
    queries.append(f'"{business.display_name}" official website')
    return list(dict.fromkeys(queries))


def _confirmation_location_tokens(value: str | None) -> set[str]:
    parts = [part.strip() for part in (value or "").split(",") if part.strip()]
    if parts and any(character.isdigit() for character in parts[0]):
        parts = parts[1:]
    locality = next(
        (
            part
            for part in parts
            if normalize_business_name(part)
            not in {"ca", "canada", "on", "ontario"}
            and not re.search(r"\b[A-Z]\d[A-Z]\s*\d[A-Z]\d\b", part, re.IGNORECASE)
        ),
        "",
    )
    return {
        token
        for token in normalize_business_name(locality).split()
        if len(token) >= 3 and token not in {"canada", "ontario"}
    }


def _locality_from_location(value: str) -> str:
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if len(parts) >= 2:
        return parts[1]
    return parts[0] if parts else ""


def _raw_text(sources: list[dict], key: str) -> str | None:
    stack: list[object] = list(sources)
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            for item_key, item in value.items():
                if item_key == key and isinstance(item, (str, int, float)):
                    text = str(item).strip()
                    if text:
                        return text
                stack.append(item)
        elif isinstance(value, list):
            stack.extend(value)
    return None


# Backward-compatible name for callers predating ordinary-search audits.
TerritoryOpportunityAuditor = BusinessOpportunityAuditor
