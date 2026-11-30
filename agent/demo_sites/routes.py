from typing import Annotated

from fastapi import APIRouter, Depends

from app.dependencies import AppServices, CurrentAuth, DbSession, get_services
from demo_sites.service import DemoAttachment, DemoRead, DemoVisit, LeadDemoService


router = APIRouter(prefix="/lead-demos", tags=["lead-demos"])
Services = Annotated[AppServices, Depends(get_services)]


@router.get("/{lead_id}", response_model=DemoRead)
def get_demo(lead_id: str, session: DbSession, auth: CurrentAuth, services: Services):
    return LeadDemoService(session, services.settings, auth.workspace_id).get(lead_id)


@router.put("/{lead_id}", response_model=DemoRead)
def attach_demo(
    lead_id: str, data: DemoAttachment, session: DbSession, auth: CurrentAuth, services: Services,
):
    return LeadDemoService(session, services.settings, auth.workspace_id).attach(lead_id, data)


@router.post("/{lead_id}/build", response_model=DemoRead, status_code=202)
def queue_demo(lead_id: str, session: DbSession, auth: CurrentAuth, services: Services):
    return LeadDemoService(session, services.settings, auth.workspace_id).queue_build(lead_id, llm=services.llm)


@router.post("/{lead_id}/approve", response_model=DemoRead)
def approve_demo(lead_id: str, session: DbSession, auth: CurrentAuth, services: Services):
    return LeadDemoService(session, services.settings, auth.workspace_id).approve(lead_id)


@router.get("/{lead_id}/visits", response_model=list[DemoVisit])
def demo_visits(lead_id: str, session: DbSession, auth: CurrentAuth, services: Services):
    return LeadDemoService(session, services.settings, auth.workspace_id).visits(lead_id)
