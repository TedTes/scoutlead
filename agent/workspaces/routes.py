from fastapi import APIRouter

from ai_controls.service import WorkspaceAIModelsUpdate
from app.dependencies import AIControls, CurrentAuth, CurrentWorkspaceId, DbSession
from workspaces.repository import WorkspaceRepository
from workspaces.schemas import SenderProfileRead, SenderProfileUpdate


router = APIRouter(prefix="/workspace", tags=["workspace"])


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
