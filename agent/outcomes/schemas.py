from datetime import date as CalendarDate, datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class LeadOutcome(StrEnum):
    CONTACTED = "contacted"
    NO_ANSWER = "no_answer"
    VOICEMAIL = "voicemail"
    MESSAGE_SENT = "message_sent"
    REACHED = "reached"
    NO_RESPONSE = "no_response"
    REPLIED_POSITIVE = "replied_positive"
    REPLIED_NEGATIVE = "replied_negative"
    REPLIED = "replied"
    MEETING_BOOKED = "meeting_booked"
    WON = "won"
    NOT_A_FIT = "not_a_fit"
    WRONG_CONTACT = "wrong_contact"
    BUSINESS_CLOSED = "business_closed"
    BOUNCED = "bounced"
    UNSUBSCRIBED = "unsubscribed"
    LOST = "lost"
    REMINDER = "reminder"
    DEMO_VISIT = "demo_visit"
    AUTO_REPLY = "auto_reply"
    SMS_OPT_OUT = "sms_opt_out"
    SMS_STATUS = "sms_status"
    AWAITING_REPLY = "awaiting_reply"
    DRAFT_SAVED = "draft_saved"


class OutcomeChannel(StrEnum):
    EMAIL = "email"
    PHONE = "phone"
    TEXT = "text"
    INSTAGRAM = "instagram"
    VISIT = "visit"
    CONTACT_FORM = "contact_form"
    OTHER = "other"


class OutcomeSource(StrEnum):
    MANUAL = "manual"
    EMAIL_SEND = "email_send"
    SMS_SEND = "sms_send"
    REPLY_SYNC = "reply_sync"
    UNSUBSCRIBE_LINK = "unsubscribe_link"
    BOUNCE = "bounce"
    SYSTEM = "system"


DraftChannel = Literal["email", "phone", "text", "instagram", "visit", "contact_form"]


class ContactedDraftContent(BaseModel):
    subject: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20000)]


class ContactedDraftSave(ContactedDraftContent):
    channel: DraftChannel
    request_id: UUID


class ContactedDraftGenerate(BaseModel):
    channel: DraftChannel
    instructions: str | None = Field(default=None, max_length=1500)


class TouchDetails(BaseModel):
    sender: str | None = Field(default=None, max_length=320)
    recipient: str | None = Field(default=None, max_length=320)
    subject: str | None = Field(default=None, max_length=500)
    body: str | None = Field(default=None, max_length=20000)
    demo_url: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=500)
    message_id: str | None = None
    provider_message_id: str | None = None
    thread_id: str | None = None
    rfc_message_id: str | None = None
    reminder_action: str | None = None
    visit_class: str | None = None
    duration_seconds: float | None = None
    touch_token: str | None = None
    sms_status: str | None = None


class LeadOutcomeCreate(BaseModel):
    outcome: LeadOutcome
    channel: OutcomeChannel = OutcomeChannel.OTHER
    source: OutcomeSource = OutcomeSource.MANUAL
    note: str | None = Field(default=None, max_length=2000)
    occurred_at: datetime | None = None
    follow_up_at: datetime | None = None
    mark_contacted: bool = False
    close_lead: bool = False
    backfill: bool = False
    event_key: str | None = Field(default=None, max_length=160)
    details: TouchDetails | None = None


class FollowUpAction(BaseModel):
    action: Literal["schedule", "done", "snooze", "skip"]
    reminder_id: str | None = None
    date: CalendarDate | None = None
    channel: OutcomeChannel | None = None


class LeadOutcomeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    product_id: str
    lead_id: str
    business_id: str | None = None
    territory_id: str | None = None
    niche_id: str | None = None
    market_key: str | None = None
    outcome: LeadOutcome
    channel: OutcomeChannel
    source: OutcomeSource
    note: str | None = None
    occurred_at: datetime
    follow_up_at: datetime | None = None
    recorded_by: str | None = None
    details: dict | None = None
    created_at: datetime
    updated_at: datetime
