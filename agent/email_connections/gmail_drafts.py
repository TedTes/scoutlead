from datetime import timedelta
from email.errors import HeaderParseError
from email.headerregistry import Address
from hashlib import sha256
import json
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import Settings
from db.models import EmailConnectionModel, LeadModel, MessageModel, ProductModel
from email_connections.crypto import TokenCipher
from email_connections.schemas import EmailProvider
from email_connections.service import DRAFT_GRANTED_SCOPES, DRAFT_SCOPE, GmailOAuthService
from outreach_packages.schemas import EmailDraft
from products.integrations import integration_enabled
from shared.errors import ConfigurationError, WorkflowBoundaryError
from shared.utils import utcnow
from suppressions.repository import ContactSuppressionRepository

GMAIL_MCP_URL = "https://gmailmcp.googleapis.com/mcp/v1self"
REUSE_WINDOW = timedelta(minutes=5)


class GmailSavedDraft(BaseModel):
    id: str
    view_url: str


def create_gmail_draft(
    session: Session, settings: Settings, workspace_id: str,
    package: MessageModel, lead: LeadModel, draft: EmailDraft,
) -> GmailSavedDraft:
    product = session.get(ProductModel, lead.product_id)
    if not product or not integration_enabled(product, "gmail_drafts"):
        raise WorkflowBoundaryError("Gmail drafts are turned off for this product.")
    if (lead.contact_policy_status != "allowed" or lead.verification_status == "invalid"
            or ContactSuppressionRepository(session).find_match_for_lead(lead)):
        raise WorkflowBoundaryError("This business does not have an eligible email address for outreach.")
    recipient = (lead.contact_email or "").strip().lower()
    try:
        address = Address(addr_spec=recipient)
    except (ValueError, IndexError, HeaderParseError) as exc:
        raise WorkflowBoundaryError("Save a valid email address for this business first.") from exc
    if not address.domain or address.addr_spec != recipient:
        raise WorkflowBoundaryError("Save a valid email address for this business first.")

    oauth = GmailOAuthService(session=session, settings=settings, provider=EmailProvider.GMAIL_DRAFTS)
    if not oauth.configured:
        raise ConfigurationError("Gmail draft creation is not configured.")
    connection = oauth.connections.get_active_for_workspace(workspace_id, EmailProvider.GMAIL_DRAFTS)
    if connection is None:
        raise WorkflowBoundaryError("Connect Gmail drafts in Integrations first.")
    connection = session.get(
        EmailConnectionModel, connection.id, with_for_update=True, populate_existing=True,
    )
    if (not connection or connection.disconnected_at or not connection.encrypted_refresh_token
            or not _is_draft_grant(connection.scopes)):
        raise WorkflowBoundaryError("Reconnect Gmail drafts in Integrations.")
    mailbox = connection.email_address.casefold()
    sync = oauth.connections.get_active_for_workspace(workspace_id)
    if sync and sync.email_address.casefold() != mailbox:
        raise WorkflowBoundaryError("Use the same Gmail account for drafts and activity sync.")

    subject = draft.subject
    body = draft.body
    context = package.generation_context or {}
    fingerprint = sha256(json.dumps([mailbox, recipient, subject, body]).encode()).hexdigest()
    previous = context.get("gmail_draft") or {}
    now = utcnow()
    if (previous.get("fingerprint") == fingerprint
            and previous.get("saved_at", 0) >= (now - REUSE_WINDOW).timestamp()):
        return GmailSavedDraft(id=previous["id"], view_url=previous["view_url"])

    token = _draft_access_token(oauth, connection)
    saved = _call_create_draft(
        token, settings.request_timeout_seconds, recipient=recipient, subject=subject, body=body,
    )
    result = GmailSavedDraft(id=saved["id"], view_url=saved["viewUrl"])
    package.generation_context = {
        **context,
        "gmail_draft": {
            **result.model_dump(), "mailbox": mailbox, "recipient": recipient,
            "thread_id": saved.get("threadId"), "fingerprint": fingerprint,
            "saved_at": now.timestamp(),
        },
    }
    connection.last_error = None
    session.commit()
    return result


def _is_draft_grant(scopes: list[str]) -> bool:
    return DRAFT_SCOPE in scopes and set(scopes).issubset(DRAFT_GRANTED_SCOPES)


def _draft_access_token(oauth: GmailOAuthService, connection: EmailConnectionModel) -> str:
    settings = oauth.settings
    refresh_token = TokenCipher(settings.google_token_encryption_key).decrypt(connection.encrypted_refresh_token)
    try:
        response = httpx.post(
            settings.google_oauth_token_url,
            data={
                "client_id": oauth.client_id, "client_secret": oauth.client_secret,
                "grant_type": "refresh_token", "refresh_token": refresh_token,
            },
            timeout=settings.request_timeout_seconds,
        )
        payload = response.json()
        if response.status_code in {401, 403} or payload.get("error") == "invalid_grant":
            message = "Gmail draft access expired. Reconnect in Integrations."
            oauth.connections.set_last_error(connection.id, message)
            raise ConfigurationError(message)
        response.raise_for_status()
        if not _is_draft_grant(payload.get("scope", " ".join(connection.scopes)).split()):
            raise ConfigurationError("Reconnect Gmail with draft creation access.")
        token = payload["access_token"]
        if not isinstance(token, str) or not token:
            raise ValueError("Empty Gmail access token")
        return token
    except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError) as exc:
        raise ConfigurationError("Could not authorize Gmail draft creation. Try again.") from exc


def _call_create_draft(
    token: str, timeout: float, *, recipient: str, subject: str, body: str,
) -> dict:
    try:
        response = httpx.post(
            GMAIL_MCP_URL,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {
                    "name": "create_draft",
                    "arguments": {"to": [recipient], "subject": subject, "body": body},
                },
            },
            timeout=timeout,
        )
        response.raise_for_status()
        envelope = _rpc_response(response)
        result = envelope.get("result") or {}
        if not result or result.get("isError"):
            raise ConfigurationError("Gmail declined draft creation. Check the Gmail drafts connection in Integrations.")
        draft = result.get("structuredContent")
        if not draft:
            draft = next(
                (json.loads(item["text"]) for item in result.get("content", [])
                 if item.get("type") == "text" and item.get("text")), {},
            )
        url = urlsplit(draft["viewUrl"])
        if (not draft["id"] or url.scheme != "https" or url.netloc != "mail.google.com"
                or not url.path.startswith("/mail/")):
            raise ValueError("Invalid Gmail draft response")
        return draft
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ConfigurationError(
            "Could not confirm the draft was saved. Check Gmail Drafts before trying again."
        ) from exc


def _rpc_response(response: httpx.Response) -> dict:
    if "text/event-stream" not in response.headers.get("content-type", ""):
        return response.json()
    for event in response.text.replace("\r\n", "\n").split("\n\n"):
        raw = "\n".join(line[5:].lstrip(" ") for line in event.splitlines() if line.startswith("data:"))
        if raw:
            message = json.loads(raw)
            if message.get("id") == 1:
                return message
    raise ValueError("Missing Gmail MCP response")
