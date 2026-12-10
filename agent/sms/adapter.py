from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol


DeliveryStatus = Literal["queued", "sent", "delivered", "failed"]


@dataclass(frozen=True, slots=True)
class SmsSubmission:
    message_id: str
    recipient: str
    body: str
    callback_url: str


@dataclass(frozen=True, slots=True)
class SmsDelivery:
    provider_message_id: str
    status: DeliveryStatus
    occurred_at: datetime | None = None
    message_id: str | None = None


@dataclass(frozen=True, slots=True)
class IncomingSms:
    provider_message_id: str
    sender: str
    recipient: str
    body: str
    occurred_at: datetime | None = None
    opted_out: bool = False


class SmsRejected(Exception):
    """The provider definitively rejected the submission."""


class SmsSubmissionUncertain(Exception):
    """The provider may have received the request, for example after a timeout."""


class InvalidSmsWebhook(Exception):
    """The webhook could not be authenticated."""


class SmsAdapter(Protocol):
    provider: str
    sender: str

    def send(self, message: SmsSubmission) -> SmsDelivery:
        """Submit from the configured sender. Use message_id for idempotency where supported."""
        ...

    def verify_webhook(
        self, *, url: str, headers: Mapping[str, str], body: bytes,
    ) -> SmsDelivery | IncomingSms | None:
        """Authenticate payload and correlation data before decoding. Return None to ignore."""
        ...
