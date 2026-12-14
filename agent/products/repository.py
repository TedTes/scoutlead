from __future__ import annotations

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from db.models import (
    AudienceFolderModel,
    AudienceResultModel,
    CampaignModel,
    CampaignSourceModel,
    ContactSuppressionModel,
    ConversationEventModel,
    ConversationModel,
    EmailConnectionModel,
    LeadModel,
    LeadOutcomeModel,
    MessageModel,
    ProductModel,
    QueueJobModel,
    RunPipelineEventModel,
    SourceItemModel,
    TerritoryModel,
    WorkspaceModel,
)
from job_queue.service import QueueService
from products.lead_workflow import validate_workflow
from products.schemas import ProductCreate, ProductUpdate
from shared.errors import ConflictError, NotFoundError, ValidationError
from shared.utils import new_id, utcnow


DEFAULT_WORKSPACE_ID = "workspace_default"


class ProductRepository:
    def __init__(self, session: Session, *, workspace_id: str | None = None) -> None:
        self.session = session
        self.workspace_id = workspace_id

    def create(self, product: ProductCreate, *, commit: bool = True) -> ProductModel:
        data = product.model_dump(mode="python")
        validate_workflow(self.session, data["lead_workflow"])
        workspace_id = self.workspace_id or DEFAULT_WORKSPACE_ID
        self._ensure_workspace(workspace_id)
        self._ensure_criterion_ids(data)
        existing_name_match = self.find_any_active_by_product_name(data["product_name"])
        if existing_name_match is not None:
            raise ConflictError(
                "product already exists with this name",
                {
                    "product_id": existing_name_match.id,
                    "product_name": existing_name_match.product_name,
                },
            )
        source_fingerprint = data.get("source_fingerprint")
        if source_fingerprint:
            existing = self.find_by_source_fingerprint(source_fingerprint)
            if existing is not None:
                raise ConflictError(
                    "product already exists for this source",
                    {
                        "product_id": existing.id,
                        "product_name": existing.product_name,
                        "source_url": existing.source_url,
                    },
                )
        model = ProductModel(
            id=new_id("product"),
            workspace_id=workspace_id,
            **data,
        )
        self.session.add(model)
        if commit:
            self.session.commit()
            self.session.refresh(model)
        else:
            self.session.flush()
        return model

    def _ensure_workspace(self, workspace_id: str) -> None:
        if self.session.get(WorkspaceModel, workspace_id) is None:
            self.session.add(WorkspaceModel(id=workspace_id, name="Personal workspace"))
            self.session.flush()

    def list(self) -> list[ProductModel]:
        statement = self._scope(select(ProductModel).order_by(ProductModel.created_at.desc()))
        return list(self.session.scalars(statement))

    def get(self, product_id: str) -> ProductModel:
        model = self.session.get(ProductModel, product_id)
        if model is None or (self.workspace_id and model.workspace_id != self.workspace_id):
            raise NotFoundError("product not found", {"product_id": product_id})
        return model

    def find_by_source_fingerprint(self, source_fingerprint: str | None) -> ProductModel | None:
        if not source_fingerprint:
            return None
        statement = self._scope(
            select(ProductModel).where(ProductModel.source_fingerprint == source_fingerprint)
        )
        return self.session.scalar(statement)

    def find_active_by_product_name(self, product_name: str | None) -> ProductModel | None:
        if not product_name:
            return None
        normalized_name = product_name.strip().lower()
        results = list(
            self.session.scalars(
                self._scope(
                    select(ProductModel)
                    .where(func.lower(func.trim(ProductModel.product_name)) == normalized_name)
                    .where(ProductModel.archived_at.is_(None))
                    .order_by(ProductModel.created_at.desc())
                    .limit(2)
                )
            )
        )
        return results[0] if len(results) == 1 else None

    def find_any_active_by_product_name(
        self,
        product_name: str | None,
        *,
        exclude_product_id: str | None = None,
    ) -> ProductModel | None:
        if not product_name:
            return None
        normalized_name = product_name.strip().lower()
        statement = (
            select(ProductModel)
            .where(func.lower(func.trim(ProductModel.product_name)) == normalized_name)
            .where(ProductModel.archived_at.is_(None))
            .order_by(ProductModel.created_at.desc())
            .limit(1)
        )
        statement = self._scope(statement)
        if exclude_product_id:
            statement = statement.where(ProductModel.id != exclude_product_id)
        return self.session.scalar(statement)

    def attach_source_metadata(
        self,
        product_id: str,
        *,
        source_url: str,
        source_fingerprint: str,
    ) -> ProductModel:
        existing = self.find_by_source_fingerprint(source_fingerprint)
        if existing is not None and existing.id != product_id:
            raise ConflictError(
                "source is already attached to another product",
                {
                    "product_id": existing.id,
                    "product_name": existing.product_name,
                    "source_url": existing.source_url,
                },
            )
        model = self.get(product_id)
        model.source_url = source_url
        model.source_fingerprint = source_fingerprint
        model.source_last_checked_at = utcnow()
        self.session.commit()
        self.session.refresh(model)
        return model

    def update(self, product_id: str, update: ProductUpdate) -> ProductModel:
        data = update.model_dump(mode="python", exclude_unset=True)
        model = self.get(product_id)
        if "search_signal_defaults" in data:
            validate_workflow(self.session, data["search_signal_defaults"])
        if draft := data.get("search_draft"):
            validate_workflow(self.session, draft.get("workflow"))
        if "lead_workflow" in data:
            self.session.refresh(model, with_for_update=True)
            validate_workflow(self.session, data["lead_workflow"])
            if data["lead_workflow"] != model.lead_workflow:
                model.lead_workflow_version += 1
                audience_ids = self.session.scalars(
                    select(TerritoryModel.id).where(
                        TerritoryModel.product_id == model.id, TerritoryModel.status == "active",
                        TerritoryModel.search_contract["attribute_workflow"]["kind"].as_string().is_(None),
                    )
                ).all()
                queue = QueueService(self.session)
                for audience_id in audience_ids:
                    queue.enqueue_audience_run(
                        audience_id, workflow_version=model.lead_workflow_version, commit=False,
                    )
        if "product_name" in data:
            existing_name_match = self.find_any_active_by_product_name(
                data["product_name"],
                exclude_product_id=product_id,
            )
            if existing_name_match is not None:
                raise ConflictError(
                    "product already exists with this name",
                    {
                        "product_id": existing_name_match.id,
                        "product_name": existing_name_match.product_name,
                    },
                )
        if "qualification_criteria" in data:
            self._ensure_criterion_ids(data)
        for field, value in data.items():
            setattr(model, field, value)
        model.updated_at = utcnow()
        self.session.commit()
        self.session.refresh(model)
        return model

    def archive(self, product_id: str) -> ProductModel:
        model = self.get(product_id)
        self.session.refresh(model, with_for_update=True)
        if model.archived_at:
            return model
        model.archived_at = utcnow()
        self.session.execute(
            update(TerritoryModel)
            .where(TerritoryModel.product_id == product_id, TerritoryModel.status == "active")
            .values(status="paused", next_run_at=None)
        )
        self.session.commit()
        self.session.refresh(model)
        return model

    def duplicate(self, product_id: str, name: str) -> ProductModel:
        source = self.get(product_id)
        if not name.strip():
            raise ValidationError("Enter a product name.")
        fields_to_reset = {
            "product_name", "source_url", "source_fingerprint", "source_last_checked_at",
            "source_evidence", "webhook_url", "webhook_enabled",
        }
        fields = {
            key: getattr(source, key) for key in ProductCreate.model_fields if key not in fields_to_reset
        }
        return ProductRepository(self.session, workspace_id=source.workspace_id).create(
            ProductCreate(
                product_name=name.strip(),
                source_evidence=(
                    {"source": "basic_product"}
                    if (source.source_evidence or {}).get("source") == "basic_product" else None
                ),
                **fields,
            )
        )

    def delete(self, product_id: str) -> None:
        model = self.get(product_id)
        self.session.refresh(model, with_for_update=True)
        territory_ids = select(TerritoryModel.id).where(TerritoryModel.product_id == product_id)
        lead_ids = select(LeadModel.id).where(LeadModel.product_id == product_id)
        campaign_ids = list(
            self.session.scalars(select(CampaignModel.id).where(CampaignModel.product_id == product_id))
        )
        conversation_ids = list(
            self.session.scalars(
                select(ConversationModel.id).where(ConversationModel.product_id == product_id)
            )
        )
        message_ids = list(
            self.session.scalars(select(MessageModel.id).where(MessageModel.product_id == product_id))
        )

        if conversation_ids or message_ids:
            event_conditions = []
            if conversation_ids:
                event_conditions.append(ConversationEventModel.conversation_id.in_(conversation_ids))
            if message_ids:
                event_conditions.append(ConversationEventModel.message_id.in_(message_ids))
            self.session.execute(delete(ConversationEventModel).where(or_(*event_conditions)))

        jobs = or_(
            QueueJobModel.payload["product_id"].as_string() == product_id,
            QueueJobModel.payload["campaign_id"].as_string().in_(campaign_ids),
            QueueJobModel.payload["audience_run_id"].as_string().in_(territory_ids),
            QueueJobModel.payload["message_id"].as_string().in_(message_ids),
        )
        job_ids = select(QueueJobModel.id).where(jobs)
        self.session.execute(delete(RunPipelineEventModel).where(or_(
            RunPipelineEventModel.campaign_id.in_(campaign_ids),
            RunPipelineEventModel.lead_id.in_(lead_ids),
            RunPipelineEventModel.job_id.in_(job_ids),
        )))
        self.session.execute(delete(SourceItemModel).where(SourceItemModel.job_id.in_(job_ids)))
        self.session.execute(delete(QueueJobModel).where(jobs))
        self.session.execute(delete(CampaignSourceModel).where(CampaignSourceModel.campaign_id.in_(campaign_ids)))

        self.session.execute(delete(ConversationModel).where(ConversationModel.product_id == product_id))
        self.session.execute(delete(MessageModel).where(MessageModel.product_id == product_id))
        self.session.execute(delete(EmailConnectionModel).where(EmailConnectionModel.product_id == product_id))
        self.session.execute(delete(ContactSuppressionModel).where(ContactSuppressionModel.product_id == product_id))
        self.session.execute(update(ContactSuppressionModel).where(
            ContactSuppressionModel.lead_id.in_(lead_ids)
        ).values(lead_id=None))
        self.session.execute(delete(LeadOutcomeModel).where(LeadOutcomeModel.product_id == product_id))
        self.session.execute(delete(AudienceResultModel).where(AudienceResultModel.audience_id.in_(territory_ids)))
        self.session.execute(delete(LeadModel).where(LeadModel.product_id == product_id))
        self.session.execute(update(TerritoryModel).where(
            TerritoryModel.product_id == product_id
        ).values(outreach_campaign_id=None))
        self.session.execute(delete(CampaignModel).where(CampaignModel.product_id == product_id))
        self.session.execute(delete(TerritoryModel).where(TerritoryModel.product_id == product_id))
        self.session.execute(delete(AudienceFolderModel).where(AudienceFolderModel.product_id == product_id))
        self.session.execute(delete(ProductModel).where(ProductModel.id == model.id))
        self.session.commit()

    def _scope(self, statement):
        if not self.workspace_id:
            return statement
        return statement.where(ProductModel.workspace_id == self.workspace_id)

    @staticmethod
    def _ensure_criterion_ids(data: dict) -> None:
        for criterion in data.get("qualification_criteria", []):
            if not criterion.get("id"):
                criterion["id"] = new_id("criterion")
