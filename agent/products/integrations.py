from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictBool

from db.models import ProductModel


ProductIntegration = Literal["gmail_activity", "gmail_drafts", "anthropic_drafts", "sms"]


class ProductIntegrationPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gmail_activity: StrictBool = True
    gmail_drafts: StrictBool = True
    anthropic_drafts: StrictBool = True
    sms: StrictBool = True


def integration_enabled(product: ProductModel | None, name: ProductIntegration) -> bool:
    return bool(product and not product.archived_at and (product.integration_preferences or {}).get(name, True))
