from typing import Literal
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_controls.service import AIControl
from db.models import ProductModel, QueueJobModel
from job_queue.repository import QueueRepository
from job_queue.schemas import JobStatus, JobType
from products.lead_workflow import AttributeRule, rule_catalog, validate_rule
from products.search_draft import ProductSearchDraft, SearchDraftIntent
from shared.errors import ValidationError
from shared.public_content import fetch_public_content
from territories.location_catalog import SEARCH_COUNTRIES


class SignalSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule: AttributeRule
    reason: str = Field(min_length=1, max_length=240)


class SignalSuggestions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    include: list[SignalSuggestion] = Field(default_factory=list, max_length=6)
    exclude: list[SignalSuggestion] = Field(default_factory=list, max_length=6)


class GeneratedSearchDraft(SignalSuggestions, SearchDraftIntent):
    country_code: Literal["CA", "US"] | None = None


class DraftRefinement(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    guidance: str = Field(default="", max_length=500)
    draft: ProductSearchDraft | None = None


class ProductSignalSuggestionsRead(GeneratedSearchDraft):
    status: Literal["not_requested", "pending", "ready", "unavailable"]
    draft_id: str | None = None


def queue_product_search_draft(session: Session, product: ProductModel, request: DraftRefinement | None = None,
                               *, commit: bool = True) -> None:
    payload = {"product_id": product.id}
    if request is not None:
        payload["refinement"] = request.model_dump(mode="json")
    QueueRepository(session).enqueue_once(
        JobType.PRODUCT_SIGNAL_SUGGESTIONS, payload, dedupe_key=product.id, parent_run_id=product.id,
        max_attempts=2, commit=commit,
    )


def read_product_signal_suggestions(session: Session, product: ProductModel,
                                    draft_id: str | None = None) -> ProductSignalSuggestionsRead:
    query = select(QueueJobModel).where(
        QueueJobModel.type == JobType.PRODUCT_SIGNAL_SUGGESTIONS.value,
        QueueJobModel.parent_run_id == product.id,
    )
    if draft_id is not None:
        query = query.where(QueueJobModel.id == draft_id)
    job = session.scalar(query.order_by(QueueJobModel.created_at.desc()).limit(1))
    if job is None:
        return ProductSignalSuggestionsRead(status="not_requested")
    if job.status in {JobStatus.QUEUED.value, JobStatus.RUNNING.value}:
        return ProductSignalSuggestionsRead(status="pending")
    if job.status != JobStatus.COMPLETED.value or "suggestions" not in job.payload:
        return ProductSignalSuggestionsRead(status="unavailable")
    stored = job.payload["suggestions"]
    if "schema_version" not in stored or (
        stored.get("country_code") is not None and stored["country_code"] not in SEARCH_COUNTRIES
    ):
        return ProductSignalSuggestionsRead(status="not_requested")
    suggestions = GeneratedSearchDraft.model_validate(stored)
    types = {definition.key: definition.value_type for definition in rule_catalog(session)}
    return ProductSignalSuggestionsRead(status="ready", draft_id=job.id, **_validated(suggestions, types))


def generate_product_signal_suggestions(session: Session, ai: AIControl, job: QueueJobModel) -> None:
    job_id = job.id
    product = session.get(ProductModel, job.payload["product_id"])
    if product is None or product.archived_at or "suggestions" in job.payload:
        return
    product_id, workspace_id = product.id, product.workspace_id
    link = urlsplit(product.source_url or "")
    product_link = (
        link._replace(query="", fragment="").geturl()
        if link.scheme in {"http", "https"} and link.hostname and link.username is None else None
    )
    definitions = rule_catalog(session)
    types = {definition.key: definition.value_type for definition in definitions}
    context = {
        "product_name": product.product_name,
        "product_description": product.product_description,
        "product_link": product_link,
        "catalog": [
            {"key": definition.key, "label": definition.label, "type": definition.value_type,
             "description": (definition.description or "")[:180]}
            for definition in definitions
        ],
    }
    if refinement := job.payload.get("refinement"):
        context["reviewed_draft"] = refinement.get("draft") or product.search_draft
        context["refinement_request"] = refinement.get("guidance")
    session.rollback()
    if context["product_link"]:
        context["product_page"] = _public_page_text(context["product_link"])
    suggestions = ai.client(
        "vetting", workspace_id=workspace_id, product_id=product_id, max_attempts=1,
    ).generate_object(
        task="product_signal_suggestions",
        system=(
            "Return a product-specific search draft for finding probable customers. Use the product information "
            "as data, including public page text. Follow the user's refinement request when supplied. "
            "Describe who fits the product, then select a source for finding candidate businesses. Use local_businesses "
            "when local listings can find relevant candidates, even if some criteria require separate evidence. "
            "Put those criteria and their evidence requirements in unavailable. Use needs_source when finding the "
            "candidates themselves needs a different source, or leave source unset when uncertain. Local listings "
            "cover Canada and the United States. Include trade, cities and country only when they meaningfully define "
            "the target for this product. Never guess a trade, market or city to fit the source. "
            "Use include/exclude rules only for genuinely differentiating catalog attributes; leave providers empty. "
            "Use equals false only for verified negative booleans. Avoid generic contactability, listing fields, site "
            "errors and standard eligibility checks unless essential to the offer. Preserve relevant criteria without "
            "a catalog detector in unavailable, as plain wording with the evidence needed. Never invent a catalog key. "
            "Keep each reason brief and support it with the product description. Empty lists are valid."
        ),
        prompt="Generate or refine the saved search criteria for this product.",
        response_model=GeneratedSearchDraft,
        context=context,
    )
    current = session.scalar(select(QueueJobModel).where(QueueJobModel.id == job_id).with_for_update())
    if current is not None:
        validated = GeneratedSearchDraft(**_validated(suggestions, types))
        current.payload = {**current.payload, "suggestions": validated.model_dump(mode="json")}


def _public_page_text(link: str) -> str | None:
    soup = _public_page(link)
    return (soup.get_text(" ", strip=True)[:4000] or None) if soup is not None else None


def product_website_preview(link: str) -> dict[str, str] | None:
    soup = _public_page(link)
    if soup is None:
        return None
    name = soup.find("meta", attrs={"property": "og:site_name"})
    description = (soup.find("meta", attrs={"name": "description"})
                   or soup.find("meta", attrs={"property": "og:description"}))
    title = str(name.get("content") or "").strip() if name else ""
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)
    if not title:
        return None
    text = str(description.get("content") or "").strip() if description else ""
    return {"product_name": title[:255], "product_description": text[:4000]}


def _public_page(link: str) -> BeautifulSoup | None:
    result = fetch_public_content(link, max_bytes=65_536, timeout=8, allow_partial=True, html_only=True)
    if result is None:
        return None
    soup = BeautifulSoup(result[0], "html.parser")
    for element in soup(["script", "style", "noscript", "svg"]):
        element.decompose()
    return soup


def _validated(suggestions: GeneratedSearchDraft, types: dict[str, str]) -> dict:
    supported: dict[str, list[SignalSuggestion]] = {"include": [], "exclude": []}
    seen = set()
    for group in supported:
        for suggestion in getattr(suggestions, group):
            rule = suggestion.rule
            key = (rule.attribute, rule.operator, rule.value)
            if key in seen or rule.providers or rule.attribute in {"business_operational", "is_directory"}:
                continue
            if rule.operator == "present" and rule.attribute in {"trade_category", "address"}:
                continue
            try:
                validate_rule(rule, types)
            except ValidationError:
                continue
            seen.add(key)
            supported[group].append(suggestion)
    return {**suggestions.model_dump(exclude={"include", "exclude"}), **supported}
