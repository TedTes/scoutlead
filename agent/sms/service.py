from hashlib import sha256
import re
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from canonical.normalization import normalize_phone
from db.models import LeadModel, LeadOutcomeModel, ProductModel, SmsMessageModel, WorkspaceModel
from demo_sites.attribution import find_tracked_demo_link
from leads.schemas import ContactPolicyStatus, SuppressionScope
from outcomes.schemas import LeadOutcome, LeadOutcomeCreate, OutcomeChannel, OutcomeSource, TouchDetails
from outcomes.service import OutcomeService
from products.integrations import integration_enabled
from shared.errors import ConflictError, NotFoundError, ValidationError
from shared.utils import new_id, utcnow
from sms.adapter import IncomingSms, SmsAdapter, SmsDelivery, SmsRejected, SmsSubmission, SmsSubmissionUncertain
from sms.settings import sms_sending_paused
from suppressions.repository import ContactSuppressionRepository


STATUS_ORDER = {"submitting": 0, "unknown": 0, "queued": 1, "sent": 2, "delivered": 3, "failed": 3}
OPT_OUT_WORDS = {"stop", "stopall", "unsubscribe", "cancel", "end", "quit", "revoke", "optout"}


class SmsSendInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    request_id: UUID
    recipient: str = Field(min_length=1, max_length=40)
    body: str = Field(min_length=1, max_length=1600)
    consent_confirmed: Literal[True]


class SmsMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    lead_id: str
    provider: str
    sender: str
    recipient: str
    body: str
    status: Literal["submitting", "unknown", "queued", "sent", "delivered", "failed"]


def sms_callback_url(base: str, workspace_id: str, provider: str) -> str:
    return f"{base.rstrip('/')}/sms/webhooks/{quote(workspace_id, safe='')}/{quote(provider, safe='')}"


def sms_number(value: str) -> str | None:
    if not re.fullmatch(r"\+?[0-9 ().\-]+", value.strip()):
        return None
    number = normalize_phone(value)
    if number and not number.startswith("+"):
        # Existing Canadian and US business records often omit the country code.
        if len(number) == 10:
            number = "+1" + number
        elif len(number) == 11 and number.startswith("1"):
            number = "+" + number
        else:
            return None
    if number and number.startswith("+1") and len(number) != 12:
        return None
    return number if number and re.fullmatch(r"\+[1-9][0-9]{7,14}", number) else None


class SmsService:
    def __init__(self, session: Session, workspace_id: str, *, user_id: str | None = None) -> None:
        self.session = session
        self.workspace_id = workspace_id
        self.user_id = user_id
        self.suppressions = ContactSuppressionRepository(session)

    def get(self, lead_id: str, message_id: str) -> SmsMessageModel:
        message = self.session.scalar(select(SmsMessageModel).where(
            SmsMessageModel.workspace_id == self.workspace_id,
            SmsMessageModel.lead_id == lead_id,
            SmsMessageModel.id == message_id,
        ))
        if message is None:
            raise NotFoundError("SMS message not found.")
        return message

    def send(
        self, lead_id: str, data: SmsSendInput, adapter: SmsAdapter, *, callback_url: str,
    ) -> SmsMessageModel:
        self._lock_workspace()
        recipient = sms_number(data.recipient)
        sender = sms_number(adapter.sender)
        if not recipient or not sender or sender == recipient:
            raise ValidationError("Choose a valid SMS recipient and a different sender number.")
        request_id = str(data.request_id)
        existing = self.session.scalar(select(SmsMessageModel).where(
            SmsMessageModel.workspace_id == self.workspace_id, SmsMessageModel.request_id == request_id,
        ))
        if existing:
            if (existing.lead_id, existing.recipient, existing.body) != (lead_id, recipient, data.body):
                raise ConflictError("That SMS request has already been used for a different message.")
            return existing

        if sms_sending_paused(self.session, for_send=True):
            raise ConflictError("Outbound SMS is paused by an administrator.")

        lead = self.session.scalar(select(LeadModel).join(ProductModel).where(
            LeadModel.id == lead_id, ProductModel.workspace_id == self.workspace_id,
        ).with_for_update(of=LeadModel))
        if lead is None:
            raise NotFoundError("Lead not found.")
        if not integration_enabled(self.session.get(ProductModel, lead.product_id), "sms"):
            raise ConflictError("SMS sending is turned off for this product.")
        if not (lead.shortlisted_at or lead.last_contacted_at):
            raise ConflictError("Shortlist the lead before sending a text.")
        identifiers = [("sms_phone", recipient), ("phone", recipient[1:])]
        if recipient.startswith("+1"):
            identifiers.append(("phone", recipient[2:]))
        if lead.contact_policy_status != ContactPolicyStatus.ALLOWED or self.suppressions.find_match(
            product_id=lead.product_id, workspace_id=self.workspace_id, identifiers=identifiers,
        ) or self.suppressions.find_match_for_lead(lead):
            raise ConflictError("This lead or phone number is blocked from outreach.")

        message_id = new_id("sms")
        message = SmsMessageModel(
            id=message_id, workspace_id=self.workspace_id, lead_id=lead.id, request_id=request_id,
            provider=adapter.provider, sender=sender, recipient=recipient, body=data.body,
            status="submitting", requested_by=self.user_id,
        )
        self.session.add(message)
        # Reserve the request before the network call. An ambiguous result must not be sent again.
        self.session.commit()
        try:
            receipt = adapter.send(SmsSubmission(message_id, recipient, data.body, callback_url))
        except (SmsRejected, SmsSubmissionUncertain) as exc:
            message = self._delivery_message(adapter.provider, message_id=message_id)
            if message and message.status == "submitting":
                message.status = "failed" if isinstance(exc, SmsRejected) else "unknown"
            self.session.commit()
        else:
            self.delivery(adapter.provider, receipt, message_id=message_id)
        return self.get(lead_id, message_id)

    def delivery(self, provider: str, event: SmsDelivery, *, message_id: str | None = None) -> None:
        message = self._delivery_message(
            provider, message_id=message_id or event.message_id,
            provider_message_id=event.provider_message_id,
        )
        if not message or message.provider_message_id not in {None, event.provider_message_id}:
            return
        message.provider_message_id = event.provider_message_id
        if STATUS_ORDER[event.status] > STATUS_ORDER[message.status]:
            message.status = event.status
            if event.status in {"sent", "delivered"}:
                OutcomeService(self.session, workspace_id=self.workspace_id, recorded_by=message.requested_by).record(
                    message.lead_id, LeadOutcomeCreate(
                        outcome=LeadOutcome.MESSAGE_SENT, channel=OutcomeChannel.TEXT, source=OutcomeSource.SMS_SEND,
                        occurred_at=event.occurred_at or utcnow(), mark_contacted=True, event_key=f"sms:out:{message.id}",
                        details=TouchDetails(
                            sender=message.sender, recipient=message.recipient, body=message.body,
                            message_id=message.id, provider_message_id=f"sms:{provider}:{event.provider_message_id}",
                            demo_url=find_tracked_demo_link(message.body),
                        ),
                    ), commit=False,
                )
        self.session.commit()

    def receive(self, adapter: SmsAdapter, event: IncomingSms) -> None:
        sender, recipient = sms_number(event.sender), sms_number(event.recipient)
        if not sender or not recipient or recipient != sms_number(adapter.sender):
            return
        self._lock_workspace()
        dedupe = sha256(event.provider_message_id.encode()).hexdigest()
        event_key = f"sms:{adapter.provider}:in:{dedupe}"
        if self.session.scalar(select(LeadOutcomeModel.id).where(
            LeadOutcomeModel.workspace_id == self.workspace_id, LeadOutcomeModel.event_key == event_key,
        )):
            return
        lead_ids = list(self.session.scalars(select(SmsMessageModel.lead_id).where(
            SmsMessageModel.workspace_id == self.workspace_id, SmsMessageModel.provider == adapter.provider,
            SmsMessageModel.sender == recipient, SmsMessageModel.recipient == sender,
            SmsMessageModel.provider_message_id.is_not(None),
        ).distinct()))
        opted_out = event.opted_out or event.body.strip().casefold() in OPT_OUT_WORDS
        if opted_out:
            self.suppressions.set_policy(
                product_id=None, workspace_id=self.workspace_id, identifiers=[("sms_phone", sender)],
                status=ContactPolicyStatus.UNSUBSCRIBED, reason="SMS opt-out", scope=SuppressionScope.WORKSPACE,
                source=adapter.provider, commit=False,
            )
            for lead in self.session.scalars(select(LeadModel).where(LeadModel.id.in_(lead_ids)).with_for_update()):
                if lead.next_follow_up_at and (lead.follow_up or {}).get("channel") == OutcomeChannel.TEXT:
                    lead.next_follow_up_at = None
                    lead.follow_up = {**lead.follow_up, "status": "closed"}
        if len(lead_ids) == 1:
            OutcomeService(self.session, workspace_id=self.workspace_id).record(lead_ids[0], LeadOutcomeCreate(
                outcome=LeadOutcome.SMS_OPT_OUT if opted_out else LeadOutcome.REPLIED,
                channel=OutcomeChannel.TEXT, source=OutcomeSource.REPLY_SYNC, event_key=event_key,
                occurred_at=event.occurred_at or utcnow(), details=TouchDetails(
                    sender=sender, recipient=recipient, body=event.body[:20000],
                    provider_message_id=f"sms:{adapter.provider}:{event.provider_message_id}",
                ),
            ), commit=False)
        self.session.commit()

    def _lock_workspace(self) -> None:
        if self.session.scalar(select(WorkspaceModel.id).where(
            WorkspaceModel.id == self.workspace_id,
        ).with_for_update()) is None:
            raise NotFoundError("Workspace not found.")

    def _delivery_message(
        self, provider: str, *, message_id: str | None = None, provider_message_id: str | None = None,
    ) -> SmsMessageModel | None:
        match = SmsMessageModel.id == message_id if message_id else SmsMessageModel.provider_message_id == provider_message_id
        return self.session.scalar(select(SmsMessageModel).where(
            SmsMessageModel.workspace_id == self.workspace_id, SmsMessageModel.provider == provider, match,
        ).with_for_update().execution_options(populate_existing=True))
