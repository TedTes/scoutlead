from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.dependencies import AppServices, CurrentAuth, DbSession, get_services
from email_connections.service import GmailAuthorizationUrl, GmailConnectionStatus, GmailOAuthService
from email_connections.gmail_sync import enqueue_mailbox, link_mailbox_message
from email_connections.repository import EmailConnectionRepository
from email_connections.schemas import EmailProvider
from products.repository import ProductRepository
from shared.errors import NotFoundError, SoutleadError

router = APIRouter(tags=["email-connections"])


def _service(
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
) -> GmailOAuthService:
    return GmailOAuthService(session=session, settings=services.settings)


def _scoped_service(
    session: DbSession, services: AppServices, auth: CurrentAuth,
    provider: EmailProvider = EmailProvider.GMAIL,
) -> GmailOAuthService:
    return GmailOAuthService(
        session=session,
        settings=services.settings,
        workspace_id=auth.workspace_id,
        email_sending_available=services.email.is_configured,
        provider=provider,
    )


@router.get(
    "/products/{product_id}/email/gmail/status",
    response_model=GmailConnectionStatus,
)
def gmail_status(
    product_id: str,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    ProductRepository(session, workspace_id=auth.workspace_id).get(product_id)
    return _scoped_service(session, services, auth).status(product_id)


@router.get(
    "/products/{product_id}/email/gmail/connect",
    response_model=GmailAuthorizationUrl,
)
def gmail_connect(
    product_id: str,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    ProductRepository(session, workspace_id=auth.workspace_id).get(product_id)
    return _scoped_service(session, services, auth).authorization_url(product_id)


@router.post("/products/{product_id}/email/gmail/draft-connection", response_model=GmailAuthorizationUrl)
def gmail_drafts_connect(
    product_id: str, session: DbSession, auth: CurrentAuth,
    services: Annotated[AppServices, Depends(get_services)],
):
    return _scoped_service(session, services, auth, EmailProvider.GMAIL_DRAFTS).authorization_url(product_id)


@router.delete("/products/{product_id}/email/gmail/draft-connection", response_model=GmailConnectionStatus)
def gmail_drafts_disconnect(
    product_id: str, session: DbSession, auth: CurrentAuth,
    services: Annotated[AppServices, Depends(get_services)],
):
    return _scoped_service(session, services, auth, EmailProvider.GMAIL_DRAFTS).disconnect(product_id)


@router.post("/products/{product_id}/email/gmail/sync", status_code=202)
def gmail_sync_now(product_id: str, session: DbSession, auth: CurrentAuth):
    product = ProductRepository(session, workspace_id=auth.workspace_id).get(product_id)
    connection = EmailConnectionRepository(session).get_active_for_workspace(product.workspace_id)
    if not connection:
        raise NotFoundError("Connect Gmail to sync outreach.")
    enqueue_mailbox(session, connection)
    return {"queued": True}


class GmailMessageLink(BaseModel):
    lead_id: str


class GmailSyncSettings(BaseModel):
    paused: bool


@router.put("/products/{product_id}/email/gmail/sync", response_model=GmailConnectionStatus)
def gmail_sync_settings(
    product_id: str, data: GmailSyncSettings, session: DbSession, auth: CurrentAuth,
    services: Annotated[AppServices, Depends(get_services)],
):
    product = ProductRepository(session, workspace_id=auth.workspace_id).get(product_id)
    connection = EmailConnectionRepository(session).get_active_for_workspace(product.workspace_id)
    if not connection:
        raise NotFoundError("Connect Gmail to change sync settings.")
    connection = session.get(type(connection), connection.id, with_for_update=True, populate_existing=True)
    if not connection or connection.disconnected_at:
        raise NotFoundError("Connect Gmail to change sync settings.")
    connection.sync_state = {**(connection.sync_state or {}), "paused": data.paused}
    session.commit()
    return _scoped_service(session, services, auth).status(product_id)


@router.post("/products/{product_id}/email/gmail/messages/{message_id}/link", response_model=GmailConnectionStatus)
def gmail_link_message(
    product_id: str, message_id: str, data: GmailMessageLink, session: DbSession, auth: CurrentAuth,
    services: Annotated[AppServices, Depends(get_services)],
):
    product = ProductRepository(session, workspace_id=auth.workspace_id).get(product_id)
    connection = EmailConnectionRepository(session).get_active_for_workspace(product.workspace_id)
    if not connection:
        raise NotFoundError("Connect Gmail to link outreach.")
    link_mailbox_message(session, services.settings, connection.id, message_id, data.lead_id)
    return _scoped_service(session, services, auth).status(product_id)


@router.delete(
    "/products/{product_id}/email/gmail",
    response_model=GmailConnectionStatus,
)
def gmail_disconnect(
    product_id: str,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    ProductRepository(session, workspace_id=auth.workspace_id).get(product_id)
    return _scoped_service(session, services, auth).disconnect(product_id)


@router.get("/email/gmail/callback", response_class=HTMLResponse)
def gmail_callback(
    service: Annotated[GmailOAuthService, Depends(_service)],
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
):
    return _finish_gmail_callback(service, code, state, error)


@router.get("/email/gmail/drafts/callback", response_class=HTMLResponse)
def gmail_drafts_callback(
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
):
    service = GmailOAuthService(
        session=session, settings=services.settings, provider=EmailProvider.GMAIL_DRAFTS,
    )
    return _finish_gmail_callback(service, code, state, error)


def _finish_gmail_callback(
    service: GmailOAuthService, code: str | None, state: str | None, error: str | None,
) -> HTMLResponse:
    if error:
        return HTMLResponse(
            _callback_html(False, f"Gmail connection failed: {error}"),
            status_code=400,
        )
    if not code or not state:
        return HTMLResponse(_callback_html(False, "Gmail connection is missing OAuth data."), status_code=400)
    try:
        connection = service.complete_oauth(code=code, state=state)
    except SoutleadError as exc:
        return HTMLResponse(_callback_html(False, exc.message), status_code=exc.status_code)
    label = "Gmail drafts" if service.is_draft_connection else "Gmail"
    return HTMLResponse(_callback_html(True, f"{label} connected for {connection.email_address}."))


def _callback_html(success: bool, message: str) -> str:
    status = "connected" if success else "failed"
    escaped_message = (
        message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )
    return f"""<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <title>Gmail {status}</title>
    <style>
      body {{
        font: 14px/1.5 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        margin: 0;
        min-height: 100vh;
        display: grid;
        place-items: center;
        background: #f6f7f8;
        color: #1a1d21;
      }}
      main {{
        width: min(420px, calc(100vw - 40px));
        border: 1px solid #d9dde3;
        border-radius: 14px;
        background: #fff;
        padding: 24px;
        box-shadow: 0 20px 60px rgba(15, 23, 42, .10);
      }}
      h1 {{ font-size: 18px; margin: 0 0 8px; }}
      p {{ color: #56606b; margin: 0; }}
    </style>
  </head>
  <body>
    <main>
      <h1>Gmail {status}</h1>
      <p>{escaped_message}</p>
    </main>
    <script>
      if (window.opener) {{
        window.opener.postMessage({{ type: "scoutlead:gmail:{status}" }}, "*");
        window.setTimeout(() => window.close(), 600);
      }}
    </script>
  </body>
</html>"""
