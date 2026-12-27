"""Enforce Places retention on all sessions created by ScoutLead's Database."""

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from db.models import (
    AudienceResultModel, BusinessAttributeModel, CampaignModel, LeadModel,
    QueueJobModel, RunPipelineEventModel, SourceItemModel,
)
from source_providers.places_retirement import (
    BUSINESS_DETAILS_UNAVAILABLE, GOOGLE_ONLY_FILTERS, GOOGLE_WRITE_ERROR,
    contains_google_places_content, google_source, place_id,
)


class ScoutLeadSession(Session):
    pass


@event.listens_for(ScoutLeadSession, "before_flush")
def block_google_places_content(session, _flush_context, _instances) -> None:
    deleted_rows = session.deleted
    for row in session.new | session.dirty:
        if row in deleted_rows:
            continue
        state = inspect(row)

        def changed(*fields: str) -> bool:
            return state.pending or any(state.attrs[field].history.has_changes() for field in fields)

        if isinstance(row, LeadModel) and state.pending:
            place_only = (
                row.business_details_unavailable and row.company_name == BUSINESS_DETAILS_UNAVAILABLE
                and (row.google_place_id is None or place_id(row.google_place_id) == row.google_place_id)
                and not any((row.website_url, row.geography, row.description, row.raw_sources))
            )
            if (google_source(row.source) and not place_only) or any(contains_google_places_content(value) for value in (
                row.raw_sources, row.research, row.qualification, row.approach, row.verification_details,
            )):
                raise ValueError(GOOGLE_WRITE_ERROR)
        elif isinstance(row, SourceItemModel):
            if changed("provider_id", "raw_payload", "source_url", "title", "decision_details") and (
                google_source(row.provider_id) or contains_google_places_content(row.raw_payload)
                or contains_google_places_content(row.decision_details)
            ):
                raise ValueError(GOOGLE_WRITE_ERROR)
        elif isinstance(row, BusinessAttributeModel):
            if changed("attribute_key", "source_provider", "value_json", "evidence", "observed_at",
                       "expires_at", "value_text", "value_number", "value_boolean") and (
                google_source(row.source_provider) or google_source(row.attribute_key)
                or row.attribute_key in GOOGLE_ONLY_FILTERS
                or contains_google_places_content(row.evidence) or contains_google_places_content(row.value_json)
            ):
                raise ValueError(GOOGLE_WRITE_ERROR)
        elif isinstance(row, RunPipelineEventModel):
            if changed("provider_id", "request_payload", "response_payload", "item_key", "reason") and (
                google_source(row.provider_id) or contains_google_places_content(row.request_payload)
                or contains_google_places_content(row.response_payload)
            ):
                raise ValueError(GOOGLE_WRITE_ERROR)
        elif isinstance(row, AudienceResultModel):
            if changed("match_snapshot") and contains_google_places_content(row.match_snapshot):
                raise ValueError(GOOGLE_WRITE_ERROR)
        elif isinstance(row, CampaignModel):
            if changed("discovery_seeds") and contains_google_places_content(row.discovery_seeds):
                raise ValueError(GOOGLE_WRITE_ERROR)
        elif isinstance(row, QueueJobModel):
            if changed("payload") and contains_google_places_content(row.payload):
                raise ValueError(GOOGLE_WRITE_ERROR)
