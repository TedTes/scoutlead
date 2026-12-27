"""Preview and remove Google-derived discovery data across all products."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from canonical.normalization import (
    first_raw_text, iter_raw_layers, nested_raw, normalize_business_name, normalize_domain,
    normalize_phone, observed_phones_from_raw, phone_from_raw,
)
from canonical.website_evidence import trusted_website_evidence
from db import models as db
from source_providers.places_retirement import (
    BUSINESS_DETAILS_UNAVAILABLE as PLACEHOLDER,
    GOOGLE_ONLY_FILTERS, contains_google_places_content, existing_place_id,
    google_source, strip_google_places_content,
)

HISTORY = (db.LeadModel, db.MessageModel, db.ConversationModel, db.LeadOutcomeModel, db.SmsMessageModel,
           db.ContactSuppressionModel, db.CampaignModel, db.TerritoryModel, db.ProductSearchSpecModel)
DERIVED_OBSERVATIONS = {"business_index", "canonical_cache", "website_presence_check", "company_website_seed",
                        "company_website_signal", "website_enrichment"}
WEBSITE_PHONE_SOURCES = {"company_website_seed", "website_enrichment"}


@dataclass
class ResetPlan:
    report: dict
    updates: list[tuple[object, dict]]
    removals: list[object]
    history: str


def _digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _history(session: Session) -> str:
    lead = db.LeadModel
    lead_state = list(map(tuple, session.execute(select(
        lead.id, lead.product_id, lead.business_id, lead.territory_id, lead.campaign_id, lead.contact_id,
        lead.status, lead.review_status, lead.review_note, lead.reviewed_at, lead.shortlisted_at,
        lead.last_contacted_at, lead.outreach_stage, lead.follow_up, lead.next_follow_up_at,
        lead.contact_policy_status, lead.contact_policy_reason,
    ).order_by(lead.id))))
    messages = list(map(tuple, session.execute(select(
        db.MessageModel.id, db.MessageModel.lead_id, db.MessageModel.subject, db.MessageModel.body,
        db.MessageModel.status, db.MessageModel.sent_at,
    ).order_by(db.MessageModel.id))))
    relations = []
    for model in (*HISTORY[2:], db.AudienceResultModel):
        columns = list(model.__table__.primary_key.columns)
        if hasattr(model, "lead_id"):
            columns.append(model.lead_id)
        if model is db.AudienceResultModel:
            columns.extend((model.audience_id, model.business_id, model.outreach_lead_id, model.rank_position))
        relations.append(list(map(tuple, session.execute(select(*columns).order_by(columns[0])))))
    return _digest([lead_state, messages, relations])


def _profiles(observations: list[tuple[str, dict]]) -> dict:
    """Rebuild each field from observed independent data, never from canonical scalar guesses."""
    values = {}
    for source, raw in observations:
        if source in DERIVED_OBSERVATIONS:
            continue
        merged = nested_raw(raw)
        tags = merged.get("tags")
        tags = tags if isinstance(tags, dict) else {}
        name = first_raw_text(raw, ("company_name", "title", "business_name", "name")) or first_raw_text(tags, ("name",))
        street = first_raw_text(tags, ("addr:street",))
        osm_address = " ".join(filter(None, (first_raw_text(tags, ("addr:housenumber",)), street))) if street else ""
        for field, value in {
            "display_name": name,
            "address": first_raw_text(raw, ("address", "street_address", "formatted_address", "formattedAddress")) or osm_address,
            "phone": phone_from_raw(raw) or normalize_phone(first_raw_text(tags, ("contact:phone", "phone"))),
            "geography": first_raw_text(raw, ("geography", "city", "market")) or first_raw_text(tags, ("addr:city",)),
        }.items():
            if value and field not in values:
                values[field] = value
        for key, alias, maximum in (("latitude", "lat", 90), ("longitude", "lon", 180)):
            position = merged.get(key, merged.get(alias))
            if type(position) in {int, float} and isfinite(position) and -maximum <= position <= maximum:
                values.setdefault(key, position)
        kind = merged.get("customer_kind")
        if isinstance(kind, str) and kind in {"residential", "commercial", "both"}:
            values.setdefault("customer_kind", kind)
        website = trusted_website_evidence(
            source=source, payload=raw, business_name=name or values.get("display_name", ""),
            business_phone=phone_from_raw(raw),
        )
        if website:
            values.setdefault("website_url", website.url)
    return values


def build_reset_plan(session: Session) -> ResetPlan:
    updates = []
    removals = []
    google_businesses = set()
    google_ids = defaultdict(set)
    candidates = defaultdict(list)
    google_phones = defaultdict(set)
    independent_phones = defaultdict(set)
    non_google_phone_facts = defaultdict(set)

    def update(row, **fields):
        changed = {key: value for key, value in fields.items() if getattr(row, key) != value}
        if changed:
            updates.append((row, changed))

    def remember(business_id, payload, fallback=None, *, source=None):
        if business_id:
            google_businesses.add(business_id)
            identifier = existing_place_id(fallback, payload, source=source)
            if identifier:
                google_ids[business_id].add(identifier)

    for model, source_field, payload_field, id_field in (
        (db.BusinessAttributeModel, "source_provider", "evidence", "source_external_id"),
        (db.SourceItemModel, "provider_id", "raw_payload", "external_id"),
    ):
        for row in session.scalars(select(model).order_by(model.id)):
            source = getattr(row, source_field)
            payload = getattr(row, payload_field) or {}
            attribute = getattr(row, "attribute_key", None)
            direct = google_source(source) or google_source(attribute)
            observation = model is db.SourceItemModel or (attribute or "").startswith("__source_payload__:")
            if direct and observation:
                google_phones[row.business_id].update(observed_phones_from_raw(payload))
            if source and attribute == "phone" and (number := normalize_phone(row.value_text)):
                facts = google_phones if direct else non_google_phone_facts
                facts[row.business_id].add(number.lstrip("+"))
            if direct or attribute in GOOGLE_ONLY_FILTERS:
                remember(row.business_id, payload, getattr(row, id_field) if direct else None, source=source)
                removals.append(row)
                continue
            clean = strip_google_places_content(payload)
            if clean is None:
                remember(row.business_id, payload)
                removals.append(row)
                continue
            if clean != payload:
                remember(row.business_id, payload)
                update(row, **{payload_field: clean})
            if source in WEBSITE_PHONE_SOURCES and observation:
                # Top-level phones can be copied from the canonical record. Use only extracted numbers.
                for layer in iter_raw_layers(clean):
                    enrichment = layer.get("website_enrichment")
                    numbers = enrichment.get("phones") if isinstance(enrichment, dict) else None
                    if isinstance(numbers, list):
                        independent_phones[row.business_id].update(
                            phone.lstrip("+") for value in numbers
                            if isinstance(value, str) and (phone := normalize_phone(value))
                        )
            if model is db.BusinessAttributeModel:
                clean_value = strip_google_places_content(row.value_json)
                if clean_value != row.value_json:
                    remember(row.business_id, row.value_json)
                    update(row, value_json=clean_value)
            if source and row.business_id and clean == payload and observation:
                # Only explicit observation payloads support identity fields. Derived facts may copy old canonical data.
                candidates[row.business_id].append((row.observed_at if model is db.BusinessAttributeModel else row.fetched_at,
                                                    source, clean))
                if source not in DERIVED_OBSERVATIONS:
                    independent_phones[row.business_id].update(observed_phones_from_raw(clean))

    leads = list(session.scalars(select(db.LeadModel).order_by(db.LeadModel.id)))
    results = list(session.scalars(select(db.AudienceResultModel).order_by(db.AudienceResultModel.id)))
    for lead in leads:
        if google_source(lead.source) or contains_google_places_content(lead.raw_sources):
            remember(lead.business_id, lead.raw_sources, lead.google_place_id, source=lead.source)
    for result in results:
        if contains_google_places_content(result.match_snapshot):
            remember(result.business_id, result.match_snapshot)

    profiles = {}
    claimed = {(name, domain): business_id for business_id, name, domain in session.execute(
        select(db.BusinessModel.id, db.BusinessModel.normalized_name, db.BusinessModel.domain)
        .where(db.BusinessModel.domain.is_not(None))
    )}
    for business in session.scalars(select(db.BusinessModel).where(db.BusinessModel.id.in_(google_businesses)).order_by(db.BusinessModel.id)):
        observations = sorted(candidates[business.id], key=lambda item: item[0].isoformat(), reverse=True)
        profile = _profiles([(source, raw) for _, source, raw in observations])
        profiles[business.id] = profile
        name = profile.get("display_name")
        website = profile.get("website_url")
        normalized = normalize_business_name(name) if name else business.id
        domain = normalize_domain(website)
        if domain and claimed.get((normalized, domain), business.id) != business.id:
            # Keep both lead identities. A shared website must not cause the reset to merge them.
            normalized = business.id
        if domain:
            claimed[normalized, domain] = business.id
        update(
            business, display_name=name or PLACEHOLDER, normalized_name=normalized, website_url=website, domain=domain,
            address=profile.get("address"), phone=profile.get("phone"), geography=profile.get("geography"),
            latitude=profile.get("latitude"), longitude=profile.get("longitude"),
            semantic_text=None, embedding=None, embedding_model=None,
            embedding_updated_at=None, is_chain=None, is_franchise=None, is_directory=None, is_agency=None,
            category_key=None, market_key=None, customer_kind=profile.get("customer_kind", "unknown"),
            status=business.status if name else "archived",
        )

    def shared_id(business_id):
        values = google_ids[business_id]
        return next(iter(values)) if len(values) == 1 else None

    maps_only = 0
    links = 0
    for lead in leads:
        from_google = google_source(lead.source)
        if not (from_google or lead.business_id in profiles or contains_google_places_content(lead.raw_sources)):
            continue
        profile = profiles.get(lead.business_id, {})
        identifier = existing_place_id(lead.google_place_id, lead.raw_sources, source=lead.source) or shared_id(lead.business_id)
        links += bool(identifier)
        clean_sources = strip_google_places_content(lead.raw_sources) or []
        fields = {"raw_sources": clean_sources, "google_place_id": identifier}
        if from_google or lead.business_id in profiles or not clean_sources:
            independent_name = profile.get("display_name")
            fields.update(
                company_name=independent_name or PLACEHOLDER, business_details_unavailable=not independent_name,
                source="business_index" if independent_name else "google_places",
                website_url=profile.get("website_url"), geography=profile.get("geography"),
                description=None if from_google else lead.description,
            )
            maps_only += not independent_name
        for key in ("research", "qualification", "approach", "verification_details"):
            fields[key] = strip_google_places_content(getattr(lead, key))
        update(lead, **fields)
    for result in results:
        snapshot = result.match_snapshot or {}
        if result.business_id not in profiles and not contains_google_places_content(snapshot):
            continue
        clean = strip_google_places_content(snapshot) or {}
        if google_source(snapshot.get("source")) or result.business_id in profiles:
            profile = profiles.get(result.business_id, {})
            name = profile.get("display_name")
            for key in ("raw", "title", "url", "snippet", "geography", "lead_match", "evidence"):
                clean.pop(key, None)
            clean.update(
                title=name or PLACEHOLDER, url=profile.get("website_url"),
                geography=profile.get("geography"), source="business_index",
                business_details_unavailable=not name, places_history_retained=True,
            )
            for key in ("criteria_version", "lead_workflow_version"):
                if key in snapshot:
                    clean[key] = snapshot[key]
        identifier = existing_place_id(snapshot.get("google_place_id"), snapshot) or shared_id(result.business_id)
        if identifier:
            clean["google_place_id"] = identifier
        update(result, match_snapshot=clean)

    contact_phones = Counter()
    contacts = select(db.ContactModel).where(
        db.ContactModel.business_id.in_(google_businesses), db.ContactModel.phone.is_not(None),
    )
    for row in session.scalars(contacts):
        phone = (normalize_phone(row.phone) or "").lstrip("+")
        if phone in independent_phones[row.business_id]:
            contact_phones["retained_independent"] += 1
        elif phone in google_phones[row.business_id] and phone not in non_google_phone_facts[row.business_id]:
            update(row, phone=None)
            contact_phones["cleared_google_only"] += 1
        else:
            contact_phones["retained_uncertain"] += 1
    for row in session.scalars(select(db.RunPipelineEventModel).order_by(db.RunPipelineEventModel.id)):
        if google_source(row.provider_id):
            removals.append(row)
        else:
            request = strip_google_places_content(row.request_payload)
            response = strip_google_places_content(row.response_payload)
            if (request, response) != (row.request_payload, row.response_payload):
                update(row, request_payload=request, response_payload=response, item_key=None, reason=None)
    for row in session.scalars(select(db.LeadEvaluationModel).order_by(db.LeadEvaluationModel.workspace_id, db.LeadEvaluationModel.business_id)):
        if contains_google_places_content(row.review):
            removals.append(row)
    for row in session.scalars(select(db.BusinessNicheMembershipModel).order_by(db.BusinessNicheMembershipModel.id)):
        clean = strip_google_places_content(row.evidence) or []
        if clean != row.evidence:
            if clean:
                update(row, evidence=clean)
            else:
                removals.append(row)
    removed_source_items = {row.id for row in removals if isinstance(row, db.SourceItemModel)}
    for model, fields in (
        (db.CampaignModel, ("discovery_seeds",)),
        (db.QueueJobModel, ("payload",)),
    ):
        for row in session.scalars(select(model).order_by(model.id)):
            for field in fields:
                original = getattr(row, field)
                clean = strip_google_places_content(original)
                references_removed_source = (
                    model is db.QueueJobModel and original.get("source_item_id") in removed_source_items
                )
                if clean != original or references_removed_source:
                    values = {field: clean or type(original)()}
                    if model is db.QueueJobModel:
                        task = original.get("task")
                        if references_removed_source:
                            values[field] = {key: value for key, value in values[field].items() if key != "source_item_id"}
                        if row.status == "queued" and (
                            references_removed_source or (isinstance(task, dict) and google_source(task.get("provider_id")))
                        ):
                            values["status"] = "canceled"
                    update(row, **values)
    blockers = []
    if any(row.status == "running" for row, _ in updates if isinstance(row, db.QueueJobModel)):
        blockers.append("A job with Google content is running. Stop writers and preview again.")
    history = _history(session)
    statuses = defaultdict(Counter)
    for lead in leads:
        tab = ("dismissed" if lead.review_status == "not_fit" or lead.contact_policy_status != "allowed"
               else "contacted" if lead.last_contacted_at else "shortlisted" if lead.shortlisted_at else "leads")
        statuses[lead.product_id][tab] += 1
    report = {
        "scope": "all_products", "keep_leads": len(leads), "clear_leads": 0,
        "leads_by_status": dict(sum(statuses.values(), Counter())),
        "leads_by_product": {product_id: dict(counts) for product_id, counts in sorted(statuses.items())},
        "updated_rows": dict(sorted(Counter(row.__tablename__ for row, _ in updates).items())),
        "remove_google_rows": dict(sorted(Counter(row.__tablename__ for row in removals).items())),
        "contact_phones": dict(contact_phones),
        "maps_only_leads": maps_only, "retained_place_links": links, "blockers": blockers,
    }
    def identity(row):
        return (row.__tablename__, inspect(row).identity)

    report["preview_id"] = _digest([
        report, history, sorted((identity(row), _digest(fields)) for row, fields in updates),
        sorted(identity(row) for row in removals),
    ])
    return ResetPlan(report, updates, removals, history)


def apply_reset(session: Session, *, preview_id: str) -> dict:
    plan = build_reset_plan(session)
    if plan.report["preview_id"] != preview_id:
        raise ValueError("The cleanup preview no longer matches. Generate a new read-only preview.")
    if plan.report["blockers"]:
        raise ValueError(" ".join(plan.report["blockers"]))
    for row in plan.removals:
        session.delete(row)
    for row, fields in plan.updates:
        for field, value in fields.items():
            setattr(row, field, value)
    session.flush()
    if _history(session) != plan.history:
        raise ValueError("The cleanup changed lead history. The transaction must be rolled back.")
    return plan.report
