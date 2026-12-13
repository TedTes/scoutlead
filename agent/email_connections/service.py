from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import Settings
from db.models import WorkspaceModel
from email_connections.crypto import TokenCipher
from email_connections.gmail_sync import SYNC_SCOPE
from email_connections.repository import EmailConnectionRepository
from email_connections.schemas import EmailConnectionRead, EmailProvider
from products.repository import ProductRepository
from shared.errors import ConfigurationError, ValidationError

GMAIL_OAUTH_SCOPES = ("openid", "email", SYNC_SCOPE)
GMAIL_GRANTED_SCOPES = {*GMAIL_OAUTH_SCOPES, "https://www.googleapis.com/auth/userinfo.email"}
DRAFT_SCOPE = "https://www.googleapis.com/auth/gmail.drafts.create"
DRAFT_GRANTED_SCOPES = {"openid", "email", DRAFT_SCOPE, "https://www.googleapis.com/auth/userinfo.email"}


class GmailAuthorizationUrl(BaseModel):
    authorization_url: str


class GmailDraftConnectionStatus(BaseModel):
    configured: bool
    connected: bool = False
    email_address: str | None = None
    error: str | None = None


class GmailConnectionStatus(BaseModel):
    product_id: str | None = None
    workspace_id: str | None = None
    provider: EmailProvider = EmailProvider.GMAIL
    connected: bool
    email_sending_available: bool = False
    email_address: str | None = None
    scopes: list[str] = Field(default_factory=list)
    last_error: str | None = None
    sync_enabled: bool = False
    sync_paused: bool = False
    last_synced_at: str | None = None
    sync_error: str | None = None
    unmatched_messages: list[dict] = Field(default_factory=list)
    drafts: GmailDraftConnectionStatus


class GmailOAuthService:
    def __init__(
        self,
        *,
        session: Session,
        settings: Settings,
        workspace_id: str | None = None,
        email_sending_available: bool = False,
        provider: EmailProvider = EmailProvider.GMAIL,
    ) -> None:
        self.session = session
        self.settings = settings
        self.workspace_id = workspace_id
        self.email_sending_available = email_sending_available
        self.connections = EmailConnectionRepository(session)
        self.products = ProductRepository(session, workspace_id=workspace_id)
        self.provider = provider
        self.is_draft_connection = provider == EmailProvider.GMAIL_DRAFTS
        if self.is_draft_connection:
            self.client_id = settings.google_gmail_drafts_client_id
            self.client_secret = settings.google_gmail_drafts_client_secret
            self.redirect_uri = settings.google_gmail_drafts_redirect_uri
        else:
            self.client_id = settings.google_oauth_client_id
            self.client_secret = settings.google_oauth_client_secret
            self.redirect_uri = settings.google_oauth_redirect_uri
        self.required_scope = DRAFT_SCOPE if self.is_draft_connection else SYNC_SCOPE
        self.allowed_scopes = DRAFT_GRANTED_SCOPES if self.is_draft_connection else GMAIL_GRANTED_SCOPES

    def status(self, product_id: str | None = None) -> GmailConnectionStatus:
        workspace_id = self._workspace_id_for_connection(product_id)
        connection = self.connections.get_active_for_workspace(workspace_id, EmailProvider.GMAIL)
        drafts = self._draft_status(workspace_id, connection.email_address if connection else None)
        if connection is None:
            return GmailConnectionStatus(
                product_id=product_id,
                workspace_id=workspace_id,
                connected=False,
                email_sending_available=self.email_sending_available,
                drafts=drafts,
            )
        return GmailConnectionStatus(
            product_id=product_id,
            workspace_id=workspace_id,
            connected=True,
            email_sending_available=self.email_sending_available,
            email_address=connection.email_address,
            scopes=connection.scopes,
            last_error=connection.last_error,
            sync_enabled=SYNC_SCOPE in connection.scopes,
            sync_paused=bool((connection.sync_state or {}).get("paused")),
            last_synced_at=(connection.sync_state or {}).get("last_synced_at"),
            sync_error=(connection.sync_state or {}).get("error"),
            unmatched_messages=(connection.sync_state or {}).get("pending", []),
            drafts=drafts,
        )

    def _draft_status(self, workspace_id: str, sync_email: str | None) -> GmailDraftConnectionStatus:
        configured = GmailOAuthService(
            session=self.session, settings=self.settings, provider=EmailProvider.GMAIL_DRAFTS,
        ).configured
        draft = self.connections.get_active_for_workspace(workspace_id, EmailProvider.GMAIL_DRAFTS)
        if not draft:
            return GmailDraftConnectionStatus(configured=configured)
        error = draft.last_error
        if sync_email and sync_email.casefold() != draft.email_address.casefold():
            error = "Reconnect Gmail drafts using the same account as activity sync."
        return GmailDraftConnectionStatus(
            configured=configured, connected=True, email_address=draft.email_address, error=error,
        )

    @property
    def configured(self) -> bool:
        return bool(
            self.client_id and self.client_secret and self.redirect_uri
            and self.settings.google_token_encryption_key
            and (not self.is_draft_connection or self.client_id != self.settings.google_oauth_client_id)
        )

    def authorization_url(self, product_id: str | None = None) -> GmailAuthorizationUrl:
        workspace_id = self._workspace_id_for_connection(product_id)
        self._assert_oauth_configured()
        state = self._encode_state(
            {
                "product_id": product_id, "workspace_id": workspace_id,
                "issued_at": int(time.time()), "provider": self.provider.value,
            }
        )
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": " ".join(("openid", "email", self.required_scope)),
            "state": state,
            "access_type": "offline",
            "include_granted_scopes": "false",
            "prompt": "consent",
        }
        if self.is_draft_connection:
            sync = self.connections.get_active_for_workspace(workspace_id)
            if sync:
                params["login_hint"] = sync.email_address
        return GmailAuthorizationUrl(
            authorization_url=f"{self.settings.google_oauth_auth_url}?{urlencode(params)}"
        )

    def complete_oauth(self, *, code: str, state: str) -> EmailConnectionRead:
        payload = self._decode_state(state)
        if payload.get("provider", EmailProvider.GMAIL.value) != self.provider.value:
            raise ValidationError("Gmail OAuth state is invalid for this connection")
        product_id = str(payload.get("product_id") or "")
        workspace_id = str(payload.get("workspace_id") or "")
        if product_id:
            product = self.products.get(product_id)
            workspace_id = workspace_id or product.workspace_id or ""
            if not workspace_id or product.workspace_id != workspace_id:
                raise ValidationError("Gmail OAuth state is invalid for this product")
        elif not workspace_id or self.session.get(WorkspaceModel, workspace_id) is None:
            raise ValidationError("Gmail OAuth state is invalid for this workspace")
        self._assert_oauth_configured()

        token_payload = self._exchange_code(code)
        scopes = str(token_payload.get("scope") or "").split()
        if self.required_scope not in scopes:
            if self.is_draft_connection:
                raise ValidationError("Gmail draft creation was not granted. Connect Gmail drafts again.")
            raise ValidationError("Gmail read access was not granted. Connect again to enable activity sync.")
        if not set(scopes).issubset(self.allowed_scopes):
            if self.is_draft_connection:
                raise ValidationError("Google returned additional permissions. Reconnect with draft creation access.")
            raise ValidationError(
                "Google returned additional permissions. Remove ScoutLead from your Google Account "
                "connections, then reconnect for read-only sync."
            )
        access_token = str(token_payload.get("access_token") or "")
        email_address = self._email_from_token_response(token_payload)
        if not email_address and access_token:
            email_address = self._fetch_userinfo_email(access_token)
        if not email_address:
            raise ConfigurationError(
                "Google did not return an email address for this Gmail connection",
                {"user_message": "Reconnect Gmail and grant the email identity permission."},
            )
        if self.is_draft_connection:
            sync = self.connections.get_active_for_workspace(workspace_id)
            if sync and sync.email_address.casefold() != email_address.casefold():
                raise ValidationError("Choose the same Gmail account used for ScoutLead activity sync.")

        refresh_token = str(token_payload.get("refresh_token") or "")
        if not refresh_token:
            existing = self.connections.get_active_for_workspace(workspace_id, self.provider)
            if (existing is None or not existing.encrypted_refresh_token
                    or existing.email_address.casefold() != email_address.casefold()
                    or self.required_scope not in existing.scopes
                    or not set(existing.scopes).issubset(self.allowed_scopes)):
                raise ConfigurationError(
                    "Google did not return a Gmail refresh token",
                    {"user_message": "Reconnect Gmail and approve offline access."},
                )
            refresh_token = TokenCipher(self.settings.google_token_encryption_key).decrypt(
                existing.encrypted_refresh_token
            )

        encrypted_refresh_token = TokenCipher(self.settings.google_token_encryption_key).encrypt(
            refresh_token
        )
        connection = self.connections.upsert(
            workspace_id=workspace_id,
            provider=self.provider,
            email_address=email_address,
            encrypted_refresh_token=encrypted_refresh_token,
            scopes=scopes,
        )
        return EmailConnectionRead.model_validate(connection)

    def disconnect(self, product_id: str | None = None) -> GmailConnectionStatus:
        workspace_id = self._workspace_id_for_connection(product_id)
        connection = self.connections.get_for_workspace(workspace_id, self.provider)
        if connection is not None and connection.disconnected_at is None:
            self.connections.disconnect(workspace_id=workspace_id, provider=self.provider)
        return self.status(product_id)

    def _workspace_id_for_connection(self, product_id: str | None) -> str:
        workspace_id = self.workspace_id
        if product_id:
            workspace_id = self.products.get(product_id).workspace_id or workspace_id
        if not workspace_id:
            raise ValidationError("Sign in to manage Gmail for this workspace.")
        return workspace_id

    def _assert_oauth_configured(self) -> None:
        if self.configured:
            return
        if self.is_draft_connection:
            raise ConfigurationError("Gmail draft creation is not configured.")
        missing = [
            key
            for key, value in {
                "GOOGLE_OAUTH_CLIENT_ID": self.settings.google_oauth_client_id,
                "GOOGLE_OAUTH_CLIENT_SECRET": self.settings.google_oauth_client_secret,
                "GOOGLE_OAUTH_REDIRECT_URI": self.settings.google_oauth_redirect_uri,
                "GOOGLE_TOKEN_ENCRYPTION_KEY": self.settings.google_token_encryption_key,
            }.items()
            if not value
        ]
        raise ConfigurationError(
            "Gmail OAuth is not configured",
            {
                "missing": missing,
                "user_message": "Configure Gmail OAuth before connecting an inbox.",
            },
        )

    def _exchange_code(self, code: str) -> dict[str, Any]:
        response = httpx.post(
            self.settings.google_oauth_token_url,
            headers={"accept": "application/json"},
            data={
                "code": code,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "redirect_uri": self.redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=self.settings.request_timeout_seconds,
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ConfigurationError(
                "Gmail OAuth token exchange failed",
                {
                    "status_code": response.status_code,
                    "response_body": response.text[:1000],
                    "user_message": "Gmail connection failed. Try connecting again.",
                },
            ) from exc
        data = response.json()
        if not isinstance(data, dict):
            raise ConfigurationError("Gmail OAuth token exchange returned an invalid response")
        return data

    def _fetch_userinfo_email(self, access_token: str) -> str | None:
        response = httpx.get(
            self.settings.google_userinfo_url,
            headers={"authorization": f"Bearer {access_token}", "accept": "application/json"},
            timeout=self.settings.request_timeout_seconds,
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError:
            return None
        data = response.json()
        if not isinstance(data, dict):
            return None
        email = data.get("email")
        return str(email) if email else None

    def _email_from_token_response(self, token_payload: dict[str, Any]) -> str | None:
        id_token = token_payload.get("id_token")
        if not isinstance(id_token, str):
            return None
        parts = id_token.split(".")
        if len(parts) < 2:
            return None
        try:
            claims = json.loads(_urlsafe_b64decode(parts[1]).decode("utf-8"))
        except (ValueError, json.JSONDecodeError):
            return None
        email = claims.get("email")
        return str(email) if email else None

    def _encode_state(self, payload: dict[str, Any]) -> str:
        encoded_payload = _urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode())
        signature = _urlsafe_b64encode(
            hmac.new(self._state_secret(), encoded_payload.encode(), hashlib.sha256).digest()
        )
        return f"{encoded_payload}.{signature}"

    def _decode_state(self, state: str) -> dict[str, Any]:
        try:
            encoded_payload, encoded_signature = state.split(".", 1)
        except ValueError as exc:
            raise ValidationError("Gmail OAuth state is invalid") from exc
        expected_signature = _urlsafe_b64encode(
            hmac.new(self._state_secret(), encoded_payload.encode(), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(encoded_signature, expected_signature):
            raise ValidationError("Gmail OAuth state is invalid")
        try:
            payload = json.loads(_urlsafe_b64decode(encoded_payload).decode("utf-8"))
        except (ValueError, json.JSONDecodeError) as exc:
            raise ValidationError("Gmail OAuth state is invalid") from exc
        issued_at = int(payload.get("issued_at") or 0)
        if issued_at < int(time.time()) - 600:
            raise ValidationError("Gmail OAuth state expired")
        if not isinstance(payload, dict):
            raise ValidationError("Gmail OAuth state is invalid")
        return payload

    def _state_secret(self) -> bytes:
        value = (
            self.settings.google_oauth_state_secret
            or self.settings.api_auth_token
            or self.settings.google_token_encryption_key
            or self.settings.google_oauth_client_secret
        )
        if not value:
            raise ConfigurationError("Gmail OAuth state signing is not configured")
        return value.encode("utf-8")


def _urlsafe_b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _urlsafe_b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(f"{value}{padding}")
