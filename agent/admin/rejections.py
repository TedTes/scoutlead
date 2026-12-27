from typing import Literal
from urllib.parse import urlsplit

from sqlalchemy import JSON, String, and_, case, cast, func, literal, null, select, union_all
from sqlalchemy.orm import Session

from business_attributes.source_payloads import source_payload_attribute_key
from canonical.business_entity import GOOGLE_PLACES_SOURCES
from canonical.normalization import first_raw_text, nested_raw
from db.models import BusinessAttributeModel, BusinessModel, LeadEvaluationModel, LeadModel, ProductModel, WorkspaceModel
from leads.assessment import normalize_review
from leads.evaluated import current_evaluation_conditions


RejectionState = Literal["not_qualified", "medium_fit", "insufficient_evidence", "dismissed", "closed"]


def list_rejected_businesses(
    session: Session, *, query: str | None, state: RejectionState | None, page: int, page_size: int,
) -> dict:
    evaluation = LeadEvaluationModel
    manual = LeadModel
    business = BusinessModel
    records = union_all(
        select(
            evaluation.job_id.label("id"), business.id.label("business_id"),
            business.display_name.label("business_name"), func.coalesce(business.geography, business.market_key).label("market"),
            business.website_url.label("website_url"), business.address.label("address"), business.phone.label("phone"),
            WorkspaceModel.name.label("workspace"), evaluation.verdict.label("state"),
            evaluation.review["reason"].as_string().label("reason"),
            evaluation.review.label("website_review"),
            evaluation.review["assessment"]["review_count"].as_integer().label("review_count"),
            evaluation.review["assessment"]["minimum_reviews"].as_integer().label("minimum_reviews"),
            evaluation.updated_at.label("decided_at"),
            case((and_(*current_evaluation_conditions(independent=bool(session.info.get("google_places_paused")))), True),
                 else_=False).label("current"),
        ).select_from(evaluation).join(business, business.id == evaluation.business_id)
        .join(WorkspaceModel, WorkspaceModel.id == evaluation.workspace_id)
        .where(evaluation.verdict.in_(("not_qualified", "medium_fit", "insufficient_evidence"))),
        select(
            manual.id, business.id, func.coalesce(business.display_name, manual.company_name),
            func.coalesce(business.geography, business.market_key, manual.geography),
            func.coalesce(business.website_url, manual.website_url), business.address, business.phone, WorkspaceModel.name,
            literal("dismissed"), manual.review_note, cast(null(), JSON), null(), null(),
            func.coalesce(manual.reviewed_at, manual.updated_at), literal(True),
        ).select_from(manual).outerjoin(business, business.id == manual.business_id)
        .join(ProductModel, ProductModel.id == manual.product_id)
        .join(WorkspaceModel, WorkspaceModel.id == ProductModel.workspace_id)
        .where(manual.review_status == "not_fit"),
        select(
            business.id, business.id, business.display_name,
            func.coalesce(business.geography, business.market_key), business.website_url, business.address, business.phone,
            cast(null(), String),
            literal("closed"), literal("The business record is marked closed."),
            cast(null(), JSON), null(), null(), business.updated_at, literal(True),
        ).where(business.status == "closed"),
    ).subquery()
    statement = select(records)
    if state:
        statement = statement.where(records.c.state == state)
    if query and (term := query.strip()):
        statement = statement.where(records.c.business_name.icontains(term, autoescape=True))
    total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
    rows = [dict(row) for row in session.execute(
        statement.order_by(records.c.decided_at.desc(), records.c.state, records.c.id)
        .offset((page - 1) * page_size).limit(page_size)
    ).mappings()]
    places = _saved_google_places(session, {row["business_id"] for row in rows if row["business_id"]})
    for row in rows:
        review = row.pop("website_review")
        row["website_findings"] = normalize_review(review, stored_url=row["website_url"])["findings"] if review else []
        row["google_places"] = places.get(row["business_id"])
        row["website_url"] = _http_url(row["website_url"])
    return {"items": rows, "total": total, "page": page, "page_size": page_size}


def _saved_google_places(session: Session, business_ids: set[str]) -> dict[str, dict]:
    if not business_ids:
        return {}
    observation = BusinessAttributeModel
    rows = session.scalars(
        select(observation).where(
            observation.business_id.in_(business_ids),
            observation.source_provider.in_(GOOGLE_PLACES_SOURCES),
            observation.attribute_key.in_([source_payload_attribute_key(source) for source in GOOGLE_PLACES_SOURCES]),
        ).order_by(observation.observed_at.desc(), observation.updated_at.desc(), observation.id)
    )
    places: dict[str, dict] = {}
    for row in rows:
        if row.business_id in places:
            continue
        raw = nested_raw(row.raw_payload)
        target_id = raw.get("verification_target_business_id")
        if target_id and target_id != row.business_id:
            continue
        places[row.business_id] = _google_place_details(raw, row)
    return places


def _google_place_details(raw: dict, row: BusinessAttributeModel) -> dict:
    # Seed results wrap the original Google response. Direct results store it in the source payload.
    place = raw["google_places"] if isinstance(raw.get("google_places"), dict) else raw
    display_name = place.get("displayName")
    rating = place.get("rating")
    review_count = place.get("userRatingCount", place.get("user_ratings_total"))
    types = place.get("types")
    return {
        "name": first_raw_text(display_name, ("text",)) if isinstance(display_name, dict) else None,
        "address": first_raw_text(place, ("formattedAddress", "formatted_address")),
        "phone": first_raw_text(place, ("nationalPhoneNumber", "internationalPhoneNumber", "formatted_phone_number")),
        "website_url": _http_url(first_raw_text(place, ("websiteUri", "website_url", "website"))),
        "maps_url": _http_url(first_raw_text(place, ("googleMapsUri", "google_maps_url"))),
        "business_status": first_raw_text(place, ("businessStatus", "business_status")),
        "rating": rating if type(rating) in (int, float) and 0 <= rating <= 5 else None,
        "review_count": review_count if type(review_count) is int and review_count >= 0 else None,
        "categories": [category for category in types if isinstance(category, str)] if isinstance(types, list) else [],
        "observed_at": row.observed_at,
    }


def _http_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = urlsplit(value.strip())
        return value.strip() if parsed.scheme in {"https", "http"} and parsed.hostname else None
    except ValueError:
        return None
