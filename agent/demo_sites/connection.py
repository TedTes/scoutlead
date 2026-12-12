"""User-owned Anthropic credentials for private demo drafts."""

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, SecretStr
from sqlalchemy.orm import Session

from ai_controls.service import MODELS
from app.config import Settings
from db.models import AnthropicConnectionModel, UserModel
from shared.errors import ConfigurationError, ConflictError, ValidationError, WorkflowBoundaryError
from shared.utils import new_id


DEFAULT_MODEL = "claude-sonnet-4-6"


class AnthropicConnectionInput(BaseModel):
    api_key: SecretStr | None = None
    model: str = DEFAULT_MODEL


class AnthropicModelOption(BaseModel):
    id: str
    label: str
    input_usd_per_million: float
    output_usd_per_million: float


class AnthropicConnectionRead(BaseModel):
    configured: bool
    connected: bool
    model: str
    models: list[AnthropicModelOption]


class AnthropicConnection:
    def __init__(self, session: Session, settings: Settings, user_id: str | None) -> None:
        self.session = session
        self.settings = settings
        self.user_id = user_id

    @property
    def encryption_key(self) -> str | None:
        return self.settings.anthropic_key_encryption_key or self.settings.google_token_encryption_key

    def read(self) -> AnthropicConnectionRead:
        row = self.current()
        return AnthropicConnectionRead(
            configured=bool(self.user_id and self.encryption_key),
            connected=row is not None,
            model=row.model if row else DEFAULT_MODEL,
            models=[
                AnthropicModelOption(
                    id=model, label=rate.label, input_usd_per_million=float(rate.input_rate),
                    output_usd_per_million=float(rate.output_rate),
                )
                for model, rate in MODELS.items() if rate.provider == "anthropic"
            ],
        )

    def current(self) -> AnthropicConnectionModel | None:
        return self.session.get(AnthropicConnectionModel, self.user_id) if self.user_id else None

    def save(self, data: AnthropicConnectionInput) -> AnthropicConnectionRead:
        user_id = self._require_user()
        cipher = self._cipher()
        model = data.model
        if model not in MODELS or MODELS[model].provider != "anthropic":
            raise ValidationError("Choose an Anthropic model.")
        current = self.current()
        revision = current.revision if current else None
        api_key = data.api_key.get_secret_value().strip() if data.api_key else (
            self.decrypt(current) if current else ""
        )
        if not api_key or len(api_key) > 512 or any(not 33 <= ord(char) <= 126 for char in api_key):
            raise ValidationError("Enter a valid Anthropic API key.")
        self.session.rollback()
        self._verify(api_key, model)

        self.session.get(UserModel, user_id, with_for_update=True)
        current = self.current()
        if (current.revision if current else None) != revision:
            raise ConflictError("The Anthropic connection changed. Refresh and try again.")
        if current is None:
            current = AnthropicConnectionModel(user_id=user_id)
            self.session.add(current)
        current.encrypted_api_key = cipher.encrypt(api_key.encode()).decode()
        current.model = model
        current.revision = new_id("anthropic")
        self.session.commit()
        return self.read()

    def disconnect(self) -> AnthropicConnectionRead:
        user_id = self._require_user()
        self.session.get(UserModel, user_id, with_for_update=True)
        if row := self.current():
            self.session.delete(row)
            self.session.commit()
        return self.read()

    def decrypt(self, row: AnthropicConnectionModel) -> str:
        try:
            return self._cipher().decrypt(row.encrypted_api_key.encode()).decode()
        except InvalidToken as exc:
            raise ConfigurationError("Reconnect your Anthropic API key in Settings.") from exc

    def _require_user(self) -> str:
        if not self.user_id:
            raise WorkflowBoundaryError("Sign in to connect an Anthropic API key.")
        return self.user_id

    def _cipher(self) -> Fernet:
        if not self.encryption_key:
            raise ConfigurationError("Secure storage for Anthropic API keys is unavailable.")
        try:
            return Fernet(self.encryption_key.encode())
        except ValueError as exc:
            raise ConfigurationError("Secure storage for Anthropic API keys is unavailable.") from exc

    def _verify(self, api_key: str, model: str) -> None:
        # Model lookup validates access without generating a message.
        try:
            response = httpx.get(
                f"https://api.anthropic.com/v1/models/{model}",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                timeout=self.settings.request_timeout_seconds,
            )
        except httpx.RequestError as exc:
            raise ConfigurationError("Anthropic could not be reached. Try connecting again.") from exc
        if response.status_code in {401, 403}:
            raise ValidationError("Anthropic rejected this API key. Check the key and its permissions.")
        if response.status_code == 404:
            raise ValidationError("This model is unavailable with the connected Anthropic API key.")
        if response.status_code != 200:
            raise ConfigurationError("Anthropic could not verify this connection. Check the account and try again.")
