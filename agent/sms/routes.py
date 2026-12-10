from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.dependencies import AppServices, CurrentAuth, CurrentWorkspaceId, DbSession, get_services
from shared.errors import ConfigurationError, NotFoundError
from sms.adapter import IncomingSms, InvalidSmsWebhook, SmsDelivery
from sms.service import SmsMessageRead, SmsSendInput, SmsService, sms_callback_url
from sms.settings import sms_sending_paused


router = APIRouter(tags=["sms"])
Services = Annotated[AppServices, Depends(get_services)]


@dataclass(frozen=True, slots=True)
class SmsAvailability:
    enabled: bool
    sender: str | None = None


@router.get("/sms/status", response_model=SmsAvailability)
def sms_status(workspace_id: CurrentWorkspaceId, services: Services, session: DbSession) -> SmsAvailability:
    adapter = services.sms_adapters.get(workspace_id)
    if adapter and services.settings.public_api_base and not sms_sending_paused(session):
        return SmsAvailability(enabled=True, sender=adapter.sender)
    return SmsAvailability(enabled=False)


@router.post("/leads/{lead_id}/sms", response_model=SmsMessageRead)
def send_sms(
    lead_id: str, data: SmsSendInput, workspace_id: CurrentWorkspaceId,
    auth: CurrentAuth, session: DbSession, services: Services,
):
    adapter = services.sms_adapters.get(workspace_id)
    if not adapter or not (base := services.settings.public_api_base):
        raise ConfigurationError("SMS sending is unavailable for this workspace.")
    return SmsService(session, workspace_id, user_id=auth.user_id).send(
        lead_id, data, adapter, callback_url=sms_callback_url(base, workspace_id, adapter.provider),
    )


@router.get("/leads/{lead_id}/sms/{message_id}", response_model=SmsMessageRead)
def get_sms(lead_id: str, message_id: str, workspace_id: CurrentWorkspaceId, session: DbSession):
    return SmsService(session, workspace_id).get(lead_id, message_id)


@router.post("/sms/webhooks/{workspace_id}/{provider}", status_code=204)
async def sms_webhook(workspace_id: str, provider: str, request: Request, services: Services):
    adapter = services.sms_adapters.get(workspace_id)
    base = services.settings.public_api_base
    if not base or not adapter or adapter.provider != provider:
        raise NotFoundError("SMS webhook is unavailable.")
    url = sms_callback_url(base, workspace_id, provider)
    if request.url.query:
        url = f"{url}?{request.url.query}"
    try:
        event = adapter.verify_webhook(url=url, headers=request.headers, body=await request.body())
    except InvalidSmsWebhook as exc:
        raise HTTPException(status_code=403, detail="Invalid SMS webhook signature.") from exc

    def record_event() -> None:
        with services.db.session_factory() as session:
            sms = SmsService(session, workspace_id)
            if isinstance(event, SmsDelivery):
                sms.delivery(provider, event)
            elif isinstance(event, IncomingSms):
                sms.receive(adapter, event)

    if event is not None:
        await run_in_threadpool(record_event)
    return Response(status_code=204)
