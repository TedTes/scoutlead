from typing import Annotated

from fastapi import APIRouter, Depends

from ai_controls.service import WorkspaceAIModelsUpdate
from app.dependencies import (
    AIControls, AppServices, CurrentAuth, CurrentWorkspaceId, DbSession, get_services,
)
from demo_sites.connection import AnthropicConnection, AnthropicConnectionInput, AnthropicConnectionRead
from workspaces.repository import WorkspaceRepository
from workspaces.schemas import SenderProfileRead, SenderProfileUpdate


router = APIRouter(prefix="/workspace", tags=["workspace"])
Services = Annotated[AppServices, Depends(get_services)]


@router.get("/anthropic", response_model=AnthropicConnectionRead)
def read_anthropic_connection(session: DbSession, auth: CurrentAuth, services: Services):
    return AnthropicConnection(session, services.settings, auth.user_id).read()


@router.put("/anthropic", response_model=AnthropicConnectionRead)
def save_anthropic_connection(data: AnthropicConnectionInput, session: DbSession, auth: CurrentAuth, services: Services):
    return AnthropicConnection(session, services.settings, auth.user_id).save(data)


@router.delete("/anthropic", response_model=AnthropicConnectionRead)
def disconnect_anthropic(session: DbSession, auth: CurrentAuth, services: Services):
    return AnthropicConnection(session, services.settings, auth.user_id).disconnect()


@router.get("/ai-models")
def read_ai_models(workspace_id: CurrentWorkspaceId, control: AIControls):
    return control.read_workspace(workspace_id)


@router.put("/ai-models")
def update_ai_models(data: WorkspaceAIModelsUpdate, workspace_id: CurrentWorkspaceId, control: AIControls):
    return control.save_workspace(workspace_id, data)


@router.get("/sender-profile", response_model=SenderProfileRead)
def get_sender_profile(session: DbSession, auth: CurrentAuth):
    return WorkspaceRepository(session, workspace_id=auth.workspace_id).sender_profile()


@router.patch("/sender-profile", response_model=SenderProfileRead)
def update_sender_profile(
    update: SenderProfileUpdate,
    session: DbSession,
    auth: CurrentAuth,
):
    return WorkspaceRepository(session, workspace_id=auth.workspace_id).update_sender_profile(
        update
    )
