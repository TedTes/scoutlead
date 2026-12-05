from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from outcomes.schemas import FollowUpAction, LeadOutcome, OutcomeChannel
from shared.errors import ConflictError, ValidationError
from shared.utils import new_id

OUTREACH_ZONE = ZoneInfo("America/Toronto")
CADENCE = (3, 7, 14)
REPLYABLE = {LeadOutcome.MESSAGE_SENT, LeadOutcome.VOICEMAIL, LeadOutcome.CONTACTED, LeadOutcome.REACHED}
STAGES = {
    LeadOutcome.AWAITING_REPLY: "awaiting_reply",
    LeadOutcome.REPLIED: "replied",
    LeadOutcome.REPLIED_POSITIVE: "replied",
    LeadOutcome.MEETING_BOOKED: "call_booked",
    LeadOutcome.WON: "won",
    LeadOutcome.LOST: "lost",
    LeadOutcome.REPLIED_NEGATIVE: "lost",
    LeadOutcome.NOT_A_FIT: "lost",
    LeadOutcome.BUSINESS_CLOSED: "lost",
    LeadOutcome.UNSUBSCRIBED: "lost",
    LeadOutcome.NO_RESPONSE: "no_reply",
}
CLOSED_STAGES = {"replied", "call_booked", "won", "lost"}
# Shown for contacted leads only; never stored on the lead.
NOT_REACHED = "not_reached"
DETAILS_MISSING = "details_missing"


def display_stage(
    stored: str | None,
    latest_outcome: str | None,
    *,
    contacted: bool,
    has_reply_touch: bool,
    has_attempt: bool,
) -> str | None:
    """Status to show for a lead.

    "Awaiting reply" needs a logged message, voicemail or conversation. A contacted
    lead with only unanswered calls is "not reached", and one with no logged touch
    at all (older one-click "contacted" records) is missing its outreach details.
    """
    stage = stored or STAGES.get(latest_outcome)
    if not contacted or has_reply_touch or stage not in {None, "awaiting_reply"}:
        return stage
    return NOT_REACHED if has_attempt else DETAILS_MISSING


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def follow_up_suggestion(lead, now, *, has_phone: bool, last_channel: str | None):
    reminder = lead.follow_up or {}
    step = reminder.get("step", -1) + 1
    if step >= len(CADENCE) or not lead.last_contacted_at:
        return None
    first = aware(lead.last_contacted_at).astimezone(OUTREACH_ZONE).date()
    today = aware(now).astimezone(OUTREACH_ZONE).date()
    channel = (
        "email" if step and lead.contact_email and lead.verification_status != "invalid"
        else "phone" if has_phone
        else "email" if lead.contact_email and lead.verification_status != "invalid"
        else last_channel
    )
    if not channel:
        return None
    return {"date": max(first + timedelta(days=CADENCE[step]), today).isoformat(), "channel": channel, "step": step}


def apply_follow_up(lead, data: FollowUpAction, now: datetime) -> None:
    active = lead.next_follow_up_at is not None
    prior = lead.follow_up or {}
    due_at = None
    if data.action in {"schedule", "snooze"}:
        if not data.date:
            raise ValidationError("Choose a follow-up date.")
        if data.date < aware(now).astimezone(OUTREACH_ZONE).date():
            raise ValidationError("Choose today or a future date.")
        if lead.outreach_stage in {"won", "lost"} or lead.contact_policy_status != "allowed":
            raise ValidationError("This lead is closed or blocked from outreach.")
        due_at = datetime.combine(data.date, time(9), OUTREACH_ZONE).astimezone(timezone.utc)
    if data.action == "schedule":
        if active:
            raise ConflictError("A follow-up is already scheduled.")
        if not data.channel or data.channel == OutcomeChannel.OTHER:
            raise ValidationError("Choose a follow-up channel.")
        lead.follow_up = {
            "id": new_id("follow_up"), "step": prior.get("step", -1) + 1, "channel": data.channel.value,
            "status": "scheduled",
        }
    else:
        if not active or data.reminder_id != prior.get("id"):
            raise ConflictError("The follow-up has already changed.")
        lead.follow_up = {**prior, "status": data.action}
    lead.next_follow_up_at = due_at
