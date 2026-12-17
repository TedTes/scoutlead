from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class JobType(StrEnum):
    MESSAGE_SEND = "message.send"
    PRODUCT_SIGNAL_SUGGESTIONS = "product.signal_suggestions"
    PRODUCT_SEARCH_PLAN = "product.search_plan"
    PRODUCT_SEARCH_RUN = "product.search_run"
    PRODUCT_SEARCH_SUGGEST = "product.search_suggest"
    PRODUCT_SEARCH_REFINE = "product.search_refine"
    AUDIENCE_RUN = "audience.run"
    BUSINESS_INDEX_REFRESH = "business_index.refresh"
    SOURCE_FETCH = "source.fetch"
    BUSINESS_IDENTITY_RESOLVE = "business.identity_resolve"
    BUSINESS_OPPORTUNITY_AUDIT = "business.opportunity_audit"
    SIGNAL_COLLECTION = "signal.collection"
    WEBSITE_CAPTURE = "website.capture"
    LEGACY_DEMO_BUILD = "demo.build"
    DEMO_GENERATE = "demo.generate"
    DEMO_VET = "demo.vet"
    LEAD_EVALUATION = "lead.evaluate"
    DEMO_VISIT_SYNC = "demo.visits.sync"
    GMAIL_SYNC = "gmail.sync"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"
    CANCELED = "canceled"


class QueueJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    type: JobType
    payload: dict = Field(default_factory=dict)
    status: JobStatus
    attempts: int
    max_attempts: int
    run_after: datetime
    idempotency_key: str | None = None
    parent_run_id: str | None = None
    locked_at: datetime | None = None
    dead_lettered_at: datetime | None = None
    last_error: str | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
