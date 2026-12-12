from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response

from app.dependencies import AIControls, AppServices, CurrentAuth, CurrentWorkspaceId, DbSession, get_services
from demo_sites.service import DemoAttachment, DemoRead, DemoVisit, LeadDemoService
from demo_sites.vetting import VetReview, recent_reviews
from db.models import TerritoryModel
from shared.errors import NotFoundError


router = APIRouter(prefix="/lead-demos", tags=["lead-demos"])
Services = Annotated[AppServices, Depends(get_services)]


@router.get("/ai-estimates")
def ai_estimates(workspace_id: CurrentWorkspaceId, control: AIControls):
    return {
        "outreach": control.estimate("outreach", workspace_id=workspace_id),
    }


@router.get("/vetting/{audience_id}", response_model=list[VetReview])
def list_vetting(audience_id: str, session: DbSession, auth: CurrentAuth, services: Services):
    settings = services.settings
    if audience_id != settings.demo_vetting_audience_id:
        return []
    audience = session.get(TerritoryModel, audience_id)
    if not audience or not auth.workspace_id or audience.workspace_id != auth.workspace_id:
        raise NotFoundError("Saved search not found.")
    return recent_reviews(session, audience_id)


@router.get("/{lead_id}", response_model=DemoRead)
def get_demo(lead_id: str, response: Response, session: DbSession, auth: CurrentAuth, services: Services):
    response.headers["Cache-Control"] = "no-store"
    return LeadDemoService(session, services.settings, auth.workspace_id).get(lead_id)


@router.put("/{lead_id}", response_model=DemoRead)
def attach_demo(
    lead_id: str, data: DemoAttachment, session: DbSession, auth: CurrentAuth, services: Services,
):
    return LeadDemoService(session, services.settings, auth.workspace_id).attach(lead_id, data)


@router.post("/{lead_id}/draft", response_model=DemoRead, status_code=202)
def request_demo_draft(
    lead_id: str, session: DbSession, auth: CurrentAuth, services: Services,
):
    return LeadDemoService(session, services.settings, auth.workspace_id).request_draft(lead_id, user_id=auth.user_id)


@router.post("/{lead_id}/approve", response_model=DemoRead)
def approve_demo(lead_id: str, session: DbSession, auth: CurrentAuth, services: Services):
    return LeadDemoService(session, services.settings, auth.workspace_id).approve(lead_id)


@router.get("/{lead_id}/visits", response_model=list[DemoVisit])
def demo_visits(lead_id: str, session: DbSession, auth: CurrentAuth, services: Services):
    return LeadDemoService(session, services.settings, auth.workspace_id).visits(lead_id)


@router.post("/{lead_id}/tracking-link")
def demo_tracking_link(
    lead_id: str, channel: Literal["email", "text", "instagram"], session: DbSession,
    auth: CurrentAuth, services: Services,
):
    url = LeadDemoService(session, services.settings, auth.workspace_id).tracking_link(lead_id, channel)
    return {"url": url}
