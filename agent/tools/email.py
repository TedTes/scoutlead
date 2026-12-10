from __future__ import annotations

from typing import Protocol

import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from db.models import WorkspaceModel
from leads.schemas import LeadRead
from messages.schemas import MessageRead
from messages.state import assert_send_allowed
from products.schemas import ProductRead
from shared.errors import ConfigurationError, ValidationError
from shared.utils import utcnow
from unsubscribe.tokens import UnsubscribeClaims, sign_unsubscribe_token


class SendEmailResult(BaseModel):
    provider_message_id: str
    sent_at: str
    sender: str | None = None


class EmailToolProtocol(Protocol):
    def send(self, *, product: ProductRead, lead: LeadRead, message: MessageRead) -> SendEmailResult:
        raise NotImplementedError


class EmailTool:
    def __init__(
        self,
        *,
        provider: str = "console",
        endpoint: str | None = None,
        api_key: str | None = None,
        resend_api_key: str | None = None,
        from_address: str | None = None,
        from_name: str = "ScoutLead",
        reply_to: str | None = None,
        timeout_seconds: float = 20.0,
        allow_console: bool = True,
        compliance_enabled: bool = False,
        unsubscribe_signing_secret: str | None = None,
        public_api_base: str | None = None,
        daily_send_cap: int = 50,
        session: Session | None = None,
    ) -> None:
        self.provider = provider
        self.endpoint = endpoint
        self.api_key = api_key
        self.resend_api_key = resend_api_key
        self.from_address = from_address
        self.from_name = from_name
        self.reply_to = reply_to
        self.timeout_seconds = timeout_seconds
        self.allow_console = allow_console
        self.compliance_enabled = compliance_enabled
        self.unsubscribe_signing_secret = unsubscribe_signing_secret
        self.public_api_base = (public_api_base or "").rstrip("/")
        self.daily_send_cap = daily_send_cap
        self.session = session

    def bind_session(self, session: Session) -> EmailTool:
        return EmailTool(
            provider=self.provider,
            endpoint=self.endpoint,
            api_key=self.api_key,
            resend_api_key=self.resend_api_key,
            from_address=self.from_address,
            from_name=self.from_name,
            reply_to=self.reply_to,
            timeout_seconds=self.timeout_seconds,
            allow_console=self.allow_console,
            compliance_enabled=self.compliance_enabled,
            unsubscribe_signing_secret=self.unsubscribe_signing_secret,
            public_api_base=self.public_api_base,
            daily_send_cap=self.daily_send_cap,
            session=session,
        )

    @property
    def is_configured(self) -> bool:
        if self.provider == "console":
            return self.allow_console
        if self.provider == "http":
            return bool(self.endpoint)
        if self.provider == "resend":
            return bool(self.resend_api_key and self.from_address)
        return False

    def send(self, *, product: ProductRead, lead: LeadRead, message: MessageRead) -> SendEmailResult:
        assert_send_allowed(message.status)
        if self.provider == "gmail":
            raise ConfigurationError(
                "Gmail is configured for activity sync only",
                {"user_message": "Copy your draft and send it from your inbox."},
            )
        if not lead.contact_email:
            raise ValidationError("lead must have a contact email before outbound sending", {"lead_id": lead.id})
        body, unsubscribe_url = self._delivery_content(product=product, lead=lead, message=message)

        if self.provider == "console":
            if not self.allow_console:
                raise ConfigurationError("console email provider is disabled for this environment")
            return SendEmailResult(
                provider_message_id=f"console:{message.id}",
                sent_at=utcnow().isoformat(),
            )

        if self.provider == "resend":
            return self._send_resend(
                product=product,
                lead=lead,
                message=message,
                body=body,
                unsubscribe_url=unsubscribe_url,
            )

        if self.provider != "http":
            raise ConfigurationError("unknown email provider", {"provider": self.provider})

        if self.endpoint is None:
            raise ConfigurationError("HTTP email provider endpoint is required")

        headers = {"content-type": "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        response = httpx.post(
            self.endpoint,
            headers=headers,
            timeout=self.timeout_seconds,
            json={
                "product": product.model_dump(mode="json"),
                "lead": lead.model_dump(mode="json"),
                "message": message.model_copy(update={"body": body}).model_dump(mode="json"),
            },
        )
        response.raise_for_status()
        return SendEmailResult.model_validate(response.json())

    def _send_resend(
        self,
        *,
        product: ProductRead,
        lead: LeadRead,
        message: MessageRead,
        body: str,
        unsubscribe_url: str | None,
    ) -> SendEmailResult:
        if not self.resend_api_key or not self.from_address:
            raise ConfigurationError(
                "Resend email provider requires RESEND_API_KEY and EMAIL_FROM_ADDRESS"
            )

        payload: dict[str, object] = {
            "from": f"{self.from_name} <{self.from_address}>",
            "to": [lead.contact_email],
            "subject": message.subject or f"{product.product_name} question for {lead.company_name}",
            "text": body,
            "tags": [
                {"name": "product_id", "value": product.id},
                {"name": "campaign_id", "value": message.campaign_id},
                {"name": "lead_id", "value": lead.id},
                {"name": "message_id", "value": message.id},
            ],
        }
        if self.reply_to:
            payload["reply_to"] = self.reply_to
        if unsubscribe_url:
            payload["headers"] = {
                "List-Unsubscribe": f"<{unsubscribe_url}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            }

        response = httpx.post(
            str(self.endpoint or "https://api.resend.com/emails"),
            headers={
                "authorization": f"Bearer {self.resend_api_key}",
                "content-type": "application/json",
                "Idempotency-Key": message.id,
            },
            timeout=self.timeout_seconds,
            json=payload,
        )
        response.raise_for_status()
        payload = response.json()

        return SendEmailResult(
            provider_message_id=f"resend:{payload.get('id', message.id)}",
            sent_at=utcnow().isoformat(),
        )

    def _delivery_content(
        self,
        *,
        product: ProductRead,
        lead: LeadRead,
        message: MessageRead,
    ) -> tuple[str, str | None]:
        if not self.compliance_enabled:
            return message.body, None
        if self.session is None:
            raise ConfigurationError("compliant sending requires an active database session")
        if not self.unsubscribe_signing_secret or not self.public_api_base:
            raise ConfigurationError(
                "unsubscribe configuration is incomplete",
                {
                    "user_message": (
                        "Configure UNSUBSCRIBE_SIGNING_SECRET and PUBLIC_API_BASE before sending."
                    )
                },
            )
        if not product.workspace_id:
            raise ConfigurationError("outreach offer is not assigned to a workspace")
        workspace = self.session.get(WorkspaceModel, product.workspace_id)
        fields = (
            workspace.sender_legal_name if workspace else None,
            workspace.sender_mailing_address if workspace else None,
            workspace.sender_contact if workspace else None,
        )
        if not all(value and value.strip() for value in fields):
            raise ConfigurationError(
                "workspace sender profile is incomplete",
                {
                    "workspace_id": product.workspace_id,
                    "user_message": "Complete the sender identity in Settings before sending.",
                },
            )
        token = sign_unsubscribe_token(
            UnsubscribeClaims(
                workspace_id=product.workspace_id,
                lead_id=lead.id,
                email=lead.contact_email or "",
            ),
            self.unsubscribe_signing_secret,
        )
        unsubscribe_url = f"{self.public_api_base}/u/{token}"
        footer = (
            f"\n\n---\n{fields[0]}\n{fields[1]}\n{fields[2]}\n"
            f"Unsubscribe: {unsubscribe_url}"
        )
        return f"{message.body.rstrip()}{footer}", unsubscribe_url
