from datetime import timedelta

from fastapi import APIRouter

from app.dependencies import CurrentAuth, DbSession
from outcomes.follow_ups import aware
from outcomes.schemas import FollowUpAction, LeadOutcome, LeadOutcomeCreate, LeadOutcomeRead, OutcomeSource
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
        LeadOutcome.SMS_OPT_OUT, LeadOutcome.SMS_STATUS,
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


@router.post("/leads/{lead_id}/follow-up")
def change_follow_up(lead_id: str, action: FollowUpAction, session: DbSession, auth: CurrentAuth):
    return OutcomeService(session, workspace_id=auth.workspace_id, recorded_by=auth.user_id).change_follow_up(lead_id, action)
