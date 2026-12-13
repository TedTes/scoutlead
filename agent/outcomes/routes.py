from datetime import timedelta

from fastapi import APIRouter

from app.dependencies import AIControls, CurrentAuth, CurrentWorkspaceId, DbSession
from leads.repository import LeadRepository
from outcomes.follow_ups import aware
from outcomes.schemas import (
    ContactedDraftContent,
    ContactedDraftGenerate,
    ContactedDraftSave,
    FollowUpAction,
    LeadOutcome,
    LeadOutcomeCreate,
    LeadOutcomeRead,
    OutcomeSource,
)
from outcomes.service import OutcomeService
from shared.errors import ValidationError
from shared.utils import utcnow


router = APIRouter(tags=["outcomes"])


@router.post("/leads/{lead_id}/outcomes", response_model=LeadOutcomeRead)
def record_lead_outcome(
    lead_id: str,
    outcome: LeadOutcomeCreate,
    session: DbSession,
    auth: CurrentAuth,
):
    if outcome.source != OutcomeSource.MANUAL or outcome.outcome in {
        LeadOutcome.REMINDER, LeadOutcome.DEMO_VISIT, LeadOutcome.AUTO_REPLY,
        LeadOutcome.SMS_OPT_OUT, LeadOutcome.SMS_STATUS, LeadOutcome.DRAFT_SAVED,
    }:
        raise ValidationError("This event can only be recorded by a connected service.")
    if outcome.event_key and not outcome.event_key.startswith("manual:"):
        raise ValidationError("Invalid manual outreach event key.")
    if outcome.occurred_at and aware(outcome.occurred_at) > utcnow() + timedelta(minutes=5):
        raise ValidationError("An outreach event cannot be dated in the future.")
    if outcome.details:
        outcome = outcome.model_copy(update={
            "details": outcome.details.model_copy(update={
                "provider_message_id": None, "message_id": None, "thread_id": None, "rfc_message_id": None, "touch_token": None,
                "visit_class": None, "reminder_action": None, "duration_seconds": None, "sms_status": None,
            }),
        })
    return OutcomeService(
        session,
        workspace_id=auth.workspace_id,
        recorded_by=auth.user_id,
    ).record(lead_id, outcome)


@router.get("/leads/{lead_id}/outcomes", response_model=list[LeadOutcomeRead])
def list_lead_outcomes(lead_id: str, session: DbSession, auth: CurrentAuth):
    return OutcomeService(session, workspace_id=auth.workspace_id).list_for_lead(lead_id)


@router.get("/leads/{lead_id}/outreach-status")
def outreach_status(lead_id: str, session: DbSession, auth: CurrentAuth):
    return OutcomeService(session, workspace_id=auth.workspace_id).summary(lead_id)


@router.post("/leads/{lead_id}/outreach-drafts/preview", response_model=ContactedDraftContent)
def preview_contacted_draft(
    lead_id: str, data: ContactedDraftGenerate, session: DbSession, auth: CurrentAuth,
    control: AIControls, workspace_id: CurrentWorkspaceId,
):
    service = OutcomeService(session, workspace_id=auth.workspace_id)
    product_id = LeadRepository(session, workspace_id=auth.workspace_id).get(lead_id).product_id
    return service.preview_draft(
        lead_id, data, llm=control.client("outreach", workspace_id=workspace_id, product_id=product_id),
    )


@router.post("/leads/{lead_id}/outreach-drafts", response_model=LeadOutcomeRead, status_code=201)
def save_contacted_draft(lead_id: str, data: ContactedDraftSave, session: DbSession, auth: CurrentAuth):
    return OutcomeService(
        session, workspace_id=auth.workspace_id, recorded_by=auth.user_id,
    ).save_draft(lead_id, data)


@router.post("/leads/{lead_id}/follow-up")
def change_follow_up(lead_id: str, action: FollowUpAction, session: DbSession, auth: CurrentAuth):
    return OutcomeService(session, workspace_id=auth.workspace_id, recorded_by=auth.user_id).change_follow_up(lead_id, action)
