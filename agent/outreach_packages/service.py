from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.llm import LLMClient, MissingLLMClient
from audience_runs.outreach import AudienceOutreachService
from campaigns.schemas import OutreachChannel
from demo_sites.attribution import find_tracked_demo_link

from db.models import (
    AudienceResultModel,
    BusinessModel,
    LeadModel,
    MessageModel,
    OutreachTemplateModel,
    ProductModel,
    TerritoryModel,
    WorkspaceModel,
)
from outreach_packages.schemas import (
    FollowUpDraftChannel,
    OutreachAnalyticsRead,
    OutreachEvidence,
    OutreachEventCreate,
    OutreachEventRead,
    OutreachGenerateRequest,
    OutreachMarkSentRequest,
    OutreachGenerationInput,
    OutreachPackageContent,
    OutreachMessageTemplate,
    OutreachProposal,
    OutreachPackageRead,
    OutreachPackageUpdate,
    OutreachResponseClassification,
    OutreachResponseClassifyRequest,
    OutreachTemplateCreate,
    OutreachTemplateRead,
    OutreachTemplateUpdate,
    CallDraft,
    EmailDraft,
    WrittenDraft,
)
from outcomes.schemas import LeadOutcome, LeadOutcomeCreate, OutcomeChannel, OutcomeSource
from outcomes.service import OutcomeService
from outreach_packages.ai import (
    ResponseClassifier,
    StructuredOutreachGenerator,
)
from outreach_packages.playbooks import PlaybookRepository
from outreach_packages.policy import OutreachPolicyValidator, validate_text_message
from outreach_packages.repository import OutreachEventRepository, OutreachPlaybookRepository
from outreach_packages.templates import OutreachTemplateContext, render_outreach
from messages.repository import MessageRepository
from messages.schemas import MessageRead, OutreachDraft
from shared.errors import NotFoundError, ValidationError, WorkflowBoundaryError
from shared.utils import new_id


TEMPLATE_VERSION = 12


class OutreachTemplateService:
    def __init__(self, session: Session, *, workspace_id: str | None) -> None:
        self.session = session
        self.workspace_id = workspace_id

    def list(self) -> list[OutreachTemplateRead]:
        rows = self.session.scalars(
            select(OutreachTemplateModel)
            .where(OutreachTemplateModel.workspace_id == self.workspace_id)
            .order_by(OutreachTemplateModel.updated_at.desc())
        ).all()
        return [self._read(row) for row in rows]

    def create(self, data: OutreachTemplateCreate) -> OutreachTemplateRead:
        name = data.name.strip()
        self._ensure_name_available(name)
        row = OutreachTemplateModel(
            id=new_id("outreach_template"),
            workspace_id=self.workspace_id,
            name=name,
            structure=data.structure.strip(),
            example=(data.example or "").strip() or None,
        )
        self.session.add(row)
        self.session.commit()
        self.session.refresh(row)
        return self._read(row)

    def update(
        self,
        template_id: str,
        data: OutreachTemplateUpdate,
    ) -> OutreachTemplateRead:
        row = self._owned(template_id)
        if "name" in data.model_fields_set and data.name is not None:
            name = data.name.strip()
            if name != row.name:
                self._ensure_name_available(name, exclude_id=row.id)
            row.name = name
        if "structure" in data.model_fields_set and data.structure is not None:
            row.structure = data.structure.strip()
        if "example" in data.model_fields_set:
            row.example = (data.example or "").strip() or None
        self.session.commit()
        self.session.refresh(row)
        return self._read(row)

    def delete(self, template_id: str) -> None:
        row = self._owned(template_id)
        self.session.delete(row)
        self.session.commit()

    def _owned(self, template_id: str) -> OutreachTemplateModel:
        row = self.session.scalar(
            select(OutreachTemplateModel).where(
                OutreachTemplateModel.id == template_id,
                OutreachTemplateModel.workspace_id == self.workspace_id,
            )
        )
        if row is None:
            raise NotFoundError(
                "outreach template not found",
                {"template_id": template_id},
            )
        return row

    def _ensure_name_available(
        self,
        name: str,
        *,
        exclude_id: str | None = None,
    ) -> None:
        query = select(OutreachTemplateModel.id).where(
            OutreachTemplateModel.workspace_id == self.workspace_id,
            OutreachTemplateModel.name == name,
        )
        if exclude_id:
            query = query.where(OutreachTemplateModel.id != exclude_id)
        if self.session.scalar(query) is not None:
            raise ValidationError("An outreach template with this name already exists.")

    @staticmethod
    def _read(row: OutreachTemplateModel) -> OutreachTemplateRead:
        return OutreachTemplateRead(
            id=row.id,
            name=row.name,
            structure=row.structure,
            example=row.example,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


class OutreachPackageService:
    def __init__(
        self,
        session: Session,
        *,
        workspace_id: str | None,
        llm: LLMClient | None = None,
    ) -> None:
        self.session = session
        self.workspace_id = workspace_id
        self.llm = llm or MissingLLMClient()

    def find_for_result(self, result_id: str) -> OutreachPackageRead | None:
        result, audience, product, business, workspace = self._context(result_id)
        row = self._package_for_result(result.id)
        if row is not None and (
            _should_refresh_template(row)
            or _needs_strategy_upgrade(row)
            or not _evidence_is_current(row, result)
        ):
            fresh = self._render_content(
                result, audience, product, business, workspace
            )
            row.content = _upgrade_content(row, fresh).model_dump()
            row.prompt_version = TEMPLATE_VERSION
            self.session.commit()
            self.session.refresh(row)
        return self._read(row, business, result) if row is not None else None

    def generate(
        self,
        result_id: str,
        data: OutreachGenerateRequest | None = None,
    ) -> OutreachPackageRead:
        result, audience, product, business, workspace = self._context(result_id)
        if self._shortlisted_lead(result) is None:
            raise WorkflowBoundaryError(
                "Shortlist this business before preparing outreach.",
                {"result_id": result_id},
            )
        existing = self._package_for_result(result.id)
        if existing is not None:
            if data is not None:
                generated = self._render_content(
                    result,
                    audience,
                    product,
                    business,
                    workspace,
                    outreach_input=data.outreach_input,
                    generate_channels=True,
                )
                self.session.refresh(existing, with_for_update=True)
                if existing.provider != "template":
                    generated = _merge_generated_channels(
                        OutreachPackageContent.model_validate(existing.content),
                        generated,
                    )
                existing.content = generated.model_dump()
                existing.provider = _llm_provider(self.llm)
                existing.model = _llm_model(self.llm)
                existing.usage = _llm_usage(self.llm)
                existing.prompt_version = TEMPLATE_VERSION
                self.session.commit()
                self.session.refresh(existing)
            elif (
                _should_refresh_template(existing)
                or _needs_strategy_upgrade(existing)
                or not _evidence_is_current(existing, result)
            ):
                fresh = self._render_content(
                    result, audience, product, business, workspace
                )
                existing.content = _upgrade_content(existing, fresh).model_dump()
                existing.prompt_version = TEMPLATE_VERSION
                self.session.commit()
                self.session.refresh(existing)
            return self._read(existing, business, result)

        content = self._render_content(
            result,
            audience,
            product,
            business,
            workspace,
            outreach_input=data.outreach_input if data else OutreachGenerationInput(),
            generate_channels=data is not None,
        )
        row = self._new_package(
            result=result,
            audience=audience,
            content=content,
            provider=_llm_provider(self.llm) if data is not None else "template",
            model=_llm_model(self.llm) if data is not None else None,
            usage=_llm_usage(self.llm) if data is not None else {},
        )
        self.session.add(row)
        self.session.commit()
        self.session.refresh(row)
        return self._read(row, business, result)

    def save_context(
        self,
        result_id: str,
        data: OutreachGenerateRequest,
    ) -> OutreachPackageRead:
        result, audience, product, business, workspace = self._context(result_id)
        if self._shortlisted_lead(result) is None:
            raise WorkflowBoundaryError(
                "Shortlist this business before saving outreach context.",
                {"result_id": result_id},
            )
        existing = self._package_for_result(result.id)
        if existing is not None:
            content = OutreachPackageContent.model_validate(existing.content)
            content.outreach_input = data.outreach_input
            existing.content = content.model_dump()
            self.session.commit()
            self.session.refresh(existing)
            return self._read(existing, business, result)

        content = self._render_content(
            result,
            audience,
            product,
            business,
            workspace,
            outreach_input=data.outreach_input,
            generate_channels=False,
        )
        row = self._new_package(
            result=result,
            audience=audience,
            content=content,
            provider="template",
            model=None,
            usage={},
        )
        self.session.add(row)
        self.session.commit()
        self.session.refresh(row)
        return self._read(row, business, result)

    def _render_content(
        self,
        result: AudienceResultModel,
        audience: TerritoryModel,
        product: ProductModel,
        business: BusinessModel,
        workspace: WorkspaceModel | None,
        outreach_input: OutreachGenerationInput | None = None,
        generate_channels: bool = False,
    ) -> OutreachPackageContent:

        snapshot = result.match_snapshot or {}
        profile_match = _profile_match(snapshot)
        matched = _outreach_eligible_matched_signals(profile_match)
        if not matched:
            matched = [_shortlisted_interest_signal()]

        evidence = [_evidence(item) for item in matched[:6]]
        matched_services = [
            item
            for item in profile_match.get("matched_services") or []
            if isinstance(item, dict)
        ]
        catalog = OutreachPlaybookRepository(self.session).catalog()
        playbooks = PlaybookRepository(catalog)
        playbook_match = playbooks.resolve(
            service_keys=list(audience.service_keys or []),
            matched_services=matched_services,
            evidence=evidence,
        )
        if playbook_match is None:
            evidence = [_evidence(_shortlisted_interest_signal())]
            playbook_match = playbooks.resolve(
                service_keys=["website_modernization"],
                matched_services=[],
                evidence=evidence,
            )
        if playbook_match is None:
            raise RuntimeError("shortlisted outreach playbook is not configured")
        stable_key = f"{result.id}:{business.id}"
        strategy = playbooks.strategy_for(
            playbook_match,
            stable_key=stable_key,
            trade_key=business.category_key or "default",
        )
        primary_evidence = playbook_match.evidence.model_copy(
            update={"statement": strategy.evidence_statement}
        )
        evidence = [
            primary_evidence,
            *(item for item in evidence if item is not playbook_match.evidence),
        ][:6]
        observation = strategy.evidence_statement
        raw = snapshot.get("raw") if isinstance(snapshot.get("raw"), dict) else {}
        contact_url = _find_string(raw, _CONTACT_URL_KEYS)
        email = _optional_string(snapshot.get("contact_email")) or _find_string(raw, _EMAIL_KEYS)
        signature = (
            (workspace.sender_legal_name if workspace else None)
            or (workspace.sender_contact if workspace else None)
            or product.product_name
        )
        template_context = OutreachTemplateContext(
            business_name=business.display_name,
            strategy=strategy,
            signature=signature,
        )
        rendered = render_outreach(template_context)
        OutreachPolicyValidator().validate(strategy=strategy, generation=rendered)
        generation_input = self._resolve_generation_input(
            outreach_input or OutreachGenerationInput()
        )
        lead = self._shortlisted_lead(result)
        demo = lead.demo if lead and lead.demo else {}
        demo_url = demo.get("url") if demo.get("approved_at") else None
        if generate_channels and demo.get("url"):
            generation_input = generation_input.model_copy(update={
                "concept_url": demo_url,
                "concept_features": demo.get("features", []) if demo_url else [],
            })
        fallback_proposal = OutreachProposal(
            positive_detail=(
                generation_input.personal_detail
                or _positive_business_detail(snapshot)
            ),
            observed_opportunity=primary_evidence.statement,
            proposal_angle=_proposal_angle(
                business.display_name,
                primary_evidence,
                strategy.value_hypothesis,
            ),
            proof_url=generation_input.concept_url,
        )
        generated_outreach = None
        generated_channels = None
        proposal = fallback_proposal
        if generate_channels:
            generated_outreach = StructuredOutreachGenerator(llm=self.llm).generate(
                business=_business_generation_context(business, snapshot),
                sender={
                    "identity": signature,
                    "offer_summary": product.offer_summary,
                },
                evidence=evidence,
                outreach_input=generation_input,
                fallback_proposal=fallback_proposal,
                demo_url=demo_url,
                track_touches=bool(demo.get("slug")),
            )
            generated_channels = generated_outreach.channels
            proposal = generated_outreach.proposal
        if generated_channels is not None and any(
            getattr(generated_channels, channel) is None
            for channel in generation_input.channels
        ):
            raise ValidationError(
                "The outreach provider did not return every selected channel draft."
            )
        generated_message_body = (
            generated_channels.sms.initial
            if generated_channels and generated_channels.sms
            else generated_channels.instagram.initial
            if generated_channels and generated_channels.instagram
            else generated_channels.email.body
            if generated_channels and generated_channels.email
            else " ".join(
                [
                    generated_channels.call.opener,
                    generated_channels.call.close,
                ]
            )
            if generated_channels and generated_channels.call
            else None
        )
        if generate_channels and generated_message_body is None:
            raise ValidationError("The outreach provider did not return a selected channel draft.")
        return OutreachPackageContent(
            evidence_fingerprint=_evidence_fingerprint(result),
            observation=observation,
            evidence=evidence,
            message_template=OutreachMessageTemplate(
                business_strength=proposal.positive_detail,
                lead_reason=proposal.observed_opportunity,
                opportunity=proposal.proposal_angle,
                proof_url=proposal.proof_url,
            ),
            outreach_input=generation_input,
            generated_outreach=generated_outreach if generate_channels else None,
            message=(
                WrittenDraft(body=generated_message_body)
                if generate_channels
                else rendered.message
            ),
            call=(
                (
                    CallDraft(
                        opener=generated_channels.call.opener,
                        observation=proposal.observed_opportunity,
                        ask=generated_channels.call.close,
                        branches=strategy.call_branches,
                    )
                    if generated_channels.call and business.phone
                    else None
                )
                if generate_channels
                else (rendered.call if business.phone else None)
            ),
            form=(
                (
                    WrittenDraft(body=generated_channels.instagram.initial)
                    if generated_channels.instagram and contact_url
                    else None
                )
                if generate_channels
                else (rendered.form if contact_url else None)
            ),
            email=(
                (
                    EmailDraft(
                        subject=generated_channels.email.subject,
                        body=generated_channels.email.body,
                    )
                    if generated_channels.email and email
                    else None
                )
                if generate_channels
                else (rendered.email if email else None)
            ),
            strategy=strategy,
            reply_paths=strategy.reply_paths,
        )

    def _resolve_generation_input(
        self,
        generation_input: OutreachGenerationInput,
    ) -> OutreachGenerationInput:
        template_id = generation_input.structure_template_id
        if not template_id:
            return generation_input
        row = self.session.scalar(
            select(OutreachTemplateModel).where(
                OutreachTemplateModel.id == template_id,
                OutreachTemplateModel.workspace_id == self.workspace_id,
            )
        )
        if row is None:
            raise NotFoundError(
                "outreach template not found",
                {"template_id": template_id},
            )
        message_structure = (
            generation_input.message_structure.strip()
            if generation_input.message_structure
            else row.structure
        )
        example_message = (
            generation_input.example_message
            if "example_message" in generation_input.model_fields_set
            else row.example
        )
        return generation_input.model_copy(
            update={
                "message_structure": message_structure,
                "example_message": example_message,
            }
        )

    def update(self, package_id: str, data: OutreachPackageUpdate) -> OutreachPackageRead:
        row = self._owned(package_id)
        result, _, _, business, _ = self._context(row.audience_result_id)
        original = OutreachPackageContent.model_validate(row.content)
        if original.evidence_fingerprint != _evidence_fingerprint(result):
            raise WorkflowBoundaryError(
                "The verified opportunity changed. Refresh outreach before using this draft.",
                {"result_id": result.id},
            )
        if (
            data.content.evidence_fingerprint != original.evidence_fingerprint
            or data.content.observation != original.observation
            or data.content.evidence != original.evidence
            or data.content.strategy != original.strategy
            or data.content.reply_paths != original.reply_paths
        ):
            raise ValidationError("Verified outreach evidence cannot be edited in a draft update.")
        if data.content.call and data.content.call.selected_branch:
            branch_keys = {branch.key for branch in data.content.call.branches}
            if data.content.call.selected_branch not in branch_keys:
                raise ValidationError(
                    "Selected call response is not part of this outreach playbook."
                )
        if data.content.generated_outreach is None:
            validate_text_message(data.content.message.body)
        row.content = data.content.model_dump()
        self.session.commit()
        self.session.refresh(row)
        return self._read(row, business, result)

    def generate_follow_up(
        self, package_id: str, channel: FollowUpDraftChannel,
    ) -> OutreachPackageRead:
        row = self._owned(package_id, write=True)
        result, _, _, business, _ = self._context(row.audience_result_id)
        lead = self.session.get(LeadModel, row.lead_id)
        if (
            not lead or not (lead.shortlisted_at or lead.last_contacted_at)
            or lead.review_status == "not_fit" or lead.contact_policy_status != "allowed"
            or lead.outreach_stage in {"won", "lost"}
        ):
            raise WorkflowBoundaryError("This business is unavailable for follow-up.")
        content = OutreachPackageContent.model_validate(row.content)
        outreach = content.generated_outreach
        channel_draft = getattr(outreach.channels, channel) if outreach else None
        if channel_draft is None:
            raise WorkflowBoundaryError("Generate an initial draft for this channel first.")
        follow_up_field = "follow_up_body" if channel == "email" else "follow_up"
        if getattr(channel_draft, follow_up_field):
            return self._read(row, business, result)

        prior_message = (
            {"subject": channel_draft.subject, "body": channel_draft.body}
            if channel == "email" else {"body": channel_draft.initial}
        )
        latest_sent = next(
            (
                event.details
                for event in OutcomeService(self.session, workspace_id=self.workspace_id).list_for_lead(lead.id)
                if event.channel == _outcome_channel(channel)
                and event.outcome in {LeadOutcome.MESSAGE_SENT, LeadOutcome.CONTACTED}
                and (event.details or {}).get("body")
            ),
            None,
        )
        if latest_sent:
            prior_message = {"subject": latest_sent.get("subject"), "body": latest_sent["body"]}
        follow_up = StructuredOutreachGenerator(llm=self.llm).generate_follow_up(channel, {
            "business_name": business.display_name,
            "previous_message": prior_message,
            "was_sent": latest_sent is not None,
        })
        merged = outreach.channels.model_copy(update={
            channel: channel_draft.model_copy(update=follow_up),
        })
        content.generated_outreach = outreach.model_copy(update={"channels": merged})
        row.content = content.model_dump()
        self.session.commit()
        self.session.refresh(row)
        return self._read(row, business, result)

    def classify_response(
        self,
        package_id: str,
        data: OutreachResponseClassifyRequest,
    ) -> OutreachResponseClassification:
        row = self._owned(package_id)
        content = OutreachPackageContent.model_validate(row.content)
        result = ResponseClassifier(
            llm=self.llm,
            use_ai=_llm_configured(self.llm),
        ).classify(
            response_text=data.response_text,
            channel=data.channel,
            paths=content.reply_paths,
        )
        self.record_event(
            package_id,
            OutreachEventCreate(
                channel=data.channel,
                event_type="response_classified",
                variant_id=content.strategy.selected_variant if content.strategy else None,
                metadata={
                    "category": result.category,
                    "confidence": result.confidence,
                    "source": result.source,
                },
            ),
        )
        return result

    def record_event(
        self,
        package_id: str,
        data: OutreachEventCreate,
    ) -> OutreachEventRead:
        self._owned(package_id)
        return OutreachEventRepository(
            self.session,
            workspace_id=self.workspace_id,
        ).record(package_id, data)

    def mark_sent(
        self,
        package_id: str,
        data: OutreachMarkSentRequest,
    ) -> OutreachPackageRead:
        row = self._owned(package_id, write=True)
        result, _, _, business, _ = self._context(row.audience_result_id)
        content = OutreachPackageContent.model_validate(row.content)
        generated = content.generated_outreach
        draft = getattr(generated.channels, data.channel, None) if generated else None
        if draft is None:
            raise WorkflowBoundaryError(
                "Generate this channel before marking it sent.",
                {"package_id": package_id, "channel": data.channel},
            )

        events = OutreachEventRepository(
            self.session,
            workspace_id=self.workspace_id,
        )
        sent_channels = events.sent_channels(package_id)
        if data.channel in sent_channels:
            return self._read(row, business, result)

        lead = AudienceOutreachService(
            self.session,
            workspace_id=self.workspace_id,
        ).promote(result.id)
        events.record(
            package_id,
            OutreachEventCreate(
                channel=data.channel,
                event_type="message_sent",
                metadata={
                    "audience_result_id": result.id,
                    "lead_id": lead.id,
                    "draft": draft.model_dump(),
                },
            ),
            commit=False,
        )
        snapshot = draft.model_dump()
        body = snapshot.get("body") or snapshot.get("initial") or snapshot.get("opener")
        demo_url = find_tracked_demo_link(body or "")
        OutcomeService(self.session, workspace_id=self.workspace_id).record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.REACHED if data.channel == "call" else LeadOutcome.MESSAGE_SENT,
                channel=_outcome_channel(data.channel),
                source=OutcomeSource.MANUAL,
                mark_contacted=True,
                event_key=f"package:{package_id}:{data.channel}",
                details={
                    "subject": snapshot.get("subject"), "body": body,
                    "recipient": (lead.contact_email if data.channel == "email" else business.phone
                                  if data.channel in {"sms", "call"} else None),
                    "demo_url": demo_url,
                },
            ),
        )

        self.session.refresh(row)
        return self._read(row, business, result)

    def analytics(self) -> OutreachAnalyticsRead:
        return OutreachEventRepository(
            self.session,
            workspace_id=self.workspace_id,
        ).analytics()

    def prepare_message(self, package_id: str) -> MessageRead:
        """Snapshot the package email into the approval and sending workflow."""
        package = self._owned(package_id)
        messages = MessageRepository(self.session, workspace_id=self.workspace_id)
        existing = self.session.scalar(
            select(MessageModel)
            .where(
                MessageModel.audience_result_id == package.audience_result_id,
                MessageModel.channel == OutreachChannel.EMAIL.value,
                MessageModel.id != package.id,
            )
            .order_by(MessageModel.created_at.desc())
        )
        if existing is not None:
            return MessageRead.model_validate(existing)

        result, audience, _, _, _ = self._context(package.audience_result_id)
        lead = AudienceOutreachService(
            self.session,
            workspace_id=self.workspace_id,
        ).promote(result.id)
        self.session.refresh(audience)

        content = OutreachPackageContent.model_validate(package.content)
        if content.email is None:
            raise WorkflowBoundaryError(
                "This outreach package does not contain an email draft.",
                {"package_id": package_id},
            )
        message = messages.create_draft(
            audience.outreach_campaign_id,
            audience.product_id,
            lead.id,
            OutreachDraft(
                channel=OutreachChannel.EMAIL,
                subject=content.email.subject,
                body=content.email.body,
                personalization_notes=[item.statement for item in content.evidence],
                approach_tag="outreach_package",
            ),
            audience_result_id=result.id,
        )
        return MessageRead.model_validate(message)

    def gmail_draft_source(self, package_id: str) -> tuple[MessageModel, LeadModel, EmailDraft]:
        package = self._owned(package_id, write=True)
        result, _, _, _, _ = self._context(package.audience_result_id)
        lead = self._shortlisted_lead(result)
        if not lead or lead.id != package.lead_id or lead.last_contacted_at:
            raise WorkflowBoundaryError("Open a shortlisted business to save its Gmail draft.")
        content = OutreachPackageContent.model_validate(package.content)
        if content.evidence_fingerprint != _evidence_fingerprint(result):
            raise WorkflowBoundaryError("The business evidence changed. Refresh the email draft before saving it.")
        generated = content.generated_outreach
        email = generated.channels.email if generated else None
        if not email or not email.subject.strip() or not email.body.strip():
            raise WorkflowBoundaryError("Generate an email with a subject and message first.")
        return package, lead, EmailDraft(subject=email.subject, body=email.body)

    def _package_for_result(self, result_id: str) -> MessageModel | None:
        statement = (
            select(MessageModel)
            .join(ProductModel, ProductModel.id == MessageModel.product_id)
            .where(
                MessageModel.audience_result_id == result_id,
                MessageModel.channel == "outreach_package",
            )
            .order_by(MessageModel.updated_at.desc())
        )
        if self.workspace_id is not None:
            statement = statement.where(ProductModel.workspace_id == self.workspace_id)
        return self.session.scalars(statement).first()

    def _shortlisted_lead(self, result: AudienceResultModel) -> LeadModel | None:
        if result.outreach_lead_id is None:
            return None
        lead = self.session.get(LeadModel, result.outreach_lead_id)
        return lead if lead is not None and lead.shortlisted_at is not None else None

    def _new_package(
        self,
        *,
        result: AudienceResultModel,
        audience: TerritoryModel,
        content: OutreachPackageContent,
        provider: str,
        model: str | None,
        usage: dict[str, Any],
    ) -> MessageModel:
        lead = AudienceOutreachService(
            self.session,
            workspace_id=self.workspace_id,
        ).promote(result.id)
        self.session.refresh(audience)
        return MessageModel(
            id=new_id("outreach_package"),
            campaign_id=audience.outreach_campaign_id,
            product_id=audience.product_id,
            lead_id=lead.id,
            audience_result_id=result.id,
            channel="outreach_package",
            subject=None,
            body=content.message.body,
            personalization_notes=[item.statement for item in content.evidence],
            approach_tag="outreach_package",
            status="draft",
            generation_provider=provider,
            generation_model=model,
            generation_usage=usage,
            prompt_version=TEMPLATE_VERSION,
            generation_context={
                "kind": "outreach_package",
                "content": content.model_dump(mode="json"),
                "events": [],
            },
        )

    def _owned(self, package_id: str, *, write: bool = False) -> MessageModel:
        row = self.session.get(MessageModel, package_id, with_for_update=write, populate_existing=write)
        if row is None or row.channel != "outreach_package":
            raise NotFoundError("outreach package not found", {"package_id": package_id})
        if self.workspace_id is not None:
            workspace_id = self.session.scalar(
                select(ProductModel.workspace_id).where(ProductModel.id == row.product_id)
            )
            if workspace_id != self.workspace_id:
                raise NotFoundError("outreach package not found", {"package_id": package_id})
        return row

    def _context(self, result_id: str):
        result = self.session.get(AudienceResultModel, result_id)
        audience = self.session.get(TerritoryModel, result.audience_id) if result else None
        if (
            result is None
            or audience is None
            or (
                self.workspace_id is not None
                and audience.workspace_id != self.workspace_id
            )
        ):
            raise NotFoundError("audience result not found", {"result_id": result_id})
        product = self.session.get(ProductModel, audience.product_id)
        business = self.session.get(BusinessModel, result.business_id)
        if product is None or business is None:
            raise NotFoundError("outreach context not found", {"result_id": result_id})
        workspace = self.session.get(WorkspaceModel, self.workspace_id) if self.workspace_id else None
        return result, audience, product, business, workspace

    def _read(
        self,
        row: MessageModel,
        business: BusinessModel,
        result: AudienceResultModel,
    ) -> OutreachPackageRead:
        content = OutreachPackageContent.model_validate(row.content)
        snapshot = result.match_snapshot or {}
        raw = snapshot.get("raw") if isinstance(snapshot.get("raw"), dict) else {}
        email = _optional_string(snapshot.get("contact_email")) or _find_string(raw, _EMAIL_KEYS)
        contact_url = _find_string(raw, _CONTACT_URL_KEYS)
        channels = ["message"]
        if content.call and business.phone:
            channels.append("call")
        if content.form and contact_url:
            channels.append("form")
        if content.email and email:
            channels.append("email")
        return OutreachPackageRead(
            id=row.id,
            audience_result_id=result.id,
            business_id=result.business_id,
            business_name=business.display_name,
            website_url=business.website_url,
            phone=business.phone,
            email=email,
            contact_url=contact_url,
            channels=channels,
            content=content,
            provider=row.provider,
            model=row.model,
            usage=row.usage or {},
            sent_channels=OutreachEventRepository(
                self.session,
                workspace_id=self.workspace_id,
            ).sent_channels(row.id),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


def _outcome_channel(channel: str) -> OutcomeChannel:
    if channel == "email":
        return OutcomeChannel.EMAIL
    if channel == "sms":
        return OutcomeChannel.TEXT
    if channel == "instagram":
        return OutcomeChannel.INSTAGRAM
    if channel == "call":
        return OutcomeChannel.PHONE
    return OutcomeChannel.OTHER


_CONTACT_URL_KEYS = {
    "contact_url",
    "contacturl",
    "contactpageurl",
    "contact_page_url",
    "quote_url",
    "quoteurl",
    "booking_url",
    "bookingurl",
}
_EMAIL_KEYS = {"contact_email", "email", "emailaddress", "email_address"}


def _profile_match(snapshot: dict[str, Any]) -> dict[str, Any]:
    raw = snapshot.get("raw") if isinstance(snapshot.get("raw"), dict) else {}
    value = raw.get("profile_match")
    return value if isinstance(value, dict) else {}


def _outreach_eligible_matched_signals(
    profile_match: dict[str, Any],
) -> list[dict[str, Any]]:
    matched = [
        item
        for item in profile_match.get("matched_signals") or []
        if isinstance(item, dict)
    ]
    signal_details = profile_match.get("signals")
    details = signal_details if isinstance(signal_details, dict) else {}
    confirmed = []
    for item in matched:
        if item.get("pitch_eligible") is not True:
            continue
        signal_key = str(item.get("signal_key") or "")
        detail = details.get(signal_key)
        detail_confidence = (
            detail.get("confidence") if isinstance(detail, dict) else None
        )
        confidence = item.get("confidence") or detail_confidence
        if confidence == "confirmed":
            confirmed.append(item)
    if confirmed:
        return confirmed
    return []


def _shortlisted_interest_signal() -> dict[str, Any]:
    return {
        "signal_key": "shortlisted_interest",
        "attribute_key": None,
        "value": True,
        "confidence": "user_selected",
        "pitch_eligible": True,
        "pitch_reason": "The user shortlisted this business for outreach.",
    }


def _evidence(item: dict[str, Any]) -> OutreachEvidence:
    key = str(item.get("signal_key") or "opportunity")
    value = item.get("value")
    label = _evidence_label(key, value)
    statements = {
        "website_status": (
            "The latest business listing does not include a website."
            if value == "not_listed"
            else "No website was found after verification."
            if value == "missing"
            else "The known website was unreachable during the latest check."
            if value == "unavailable"
            else "The website has not been verified."
        ),
        "website_unavailable": "The business website was unavailable during the latest check.",
        "mobile_viewport_missing": "The latest website check did not find a mobile viewport declaration.",
        "shortlisted_interest": "This business was shortlisted for personalized outreach.",
    }
    if key == "reviews_under_15":
        statement = f"The business has {int(value or 0)} public reviews in the latest record."
    else:
        statement = statements.get(key, f"The latest check confirmed {label.lower()}.")
    return OutreachEvidence(signal_key=key, label=label, statement=statement, value=value)


def _evidence_label(key: str, value: object) -> str:
    boolean_labels = {
        "primary_cta_present": ("Primary CTA present", "Primary CTA missing"),
        "click_to_call_present": ("Click to call present", "Click to call missing"),
        "complete_contact_details": ("Contact details complete", "Contact details incomplete"),
    }
    if key in boolean_labels and isinstance(value, bool):
        return boolean_labels[key][0 if value else 1]
    labels = {
        "website_unavailable": "Website unavailable",
        "mobile_viewport_missing": "Mobile setup missing",
        "reviews_under_15": "Low review count",
        "shortlisted_interest": "Personalized website idea",
    }
    return labels.get(key, key.replace("_", " ").strip().capitalize())


def _evidence_fingerprint(result: AudienceResultModel) -> str:
    profile_match = _profile_match(result.match_snapshot or {})
    matched = _outreach_eligible_matched_signals(profile_match)
    normalized = [
        {
            "signal_key": item.get("signal_key"),
            "attribute_key": item.get("attribute_key"),
            "value": item.get("value"),
            "confidence": item.get("confidence"),
            "source_evidence_id": item.get("source_evidence_id"),
            "observed_at": item.get("observed_at"),
            "pitch_eligible": item.get("pitch_eligible"),
        }
        for item in matched[:6]
    ]
    payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _evidence_is_current(row: MessageModel, result: AudienceResultModel) -> bool:
    content = row.content if isinstance(row.content, dict) else {}
    return content.get("evidence_fingerprint") == _evidence_fingerprint(result)


def _find_string(value: object, keys: set[str]) -> str | None:
    if isinstance(value, dict):
        for key, nested in value.items():
            normalized = str(key).lower().replace("-", "_")
            if normalized in keys:
                found = _optional_string(nested)
                if found:
                    return found
        for nested in value.values():
            found = _find_string(nested, keys)
            if found:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = _find_string(nested, keys)
            if found:
                return found
    return None


def _optional_string(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _positive_business_detail(snapshot: dict[str, Any]) -> str:
    raw = snapshot.get("raw") if isinstance(snapshot.get("raw"), dict) else {}
    facts = _snapshot_attributes(raw)
    rating = _fact_scalar(facts.get("google_rating"))
    reviews = _fact_scalar(facts.get("google_review_count"))
    if (
        isinstance(rating, int | float)
        and isinstance(reviews, int | float)
        and rating >= 4.5
        and reviews > 0
    ):
        return f"{rating:g} Google rating · {int(reviews)} public reviews"
    if isinstance(reviews, int | float) and reviews >= 20:
        return f"{int(reviews)} public reviews"
    return ""


def _fact_scalar(value: object) -> object:
    if isinstance(value, dict):
        for key in ("value", "current_value", "attribute_value"):
            if key in value:
                return value[key]
    return value


def _snapshot_attributes(raw: dict[str, Any]) -> dict[str, Any]:
    attributes = raw.get("business_attributes")
    return attributes if isinstance(attributes, dict) else {}


def _business_generation_context(
    business: BusinessModel,
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    raw = snapshot.get("raw") if isinstance(snapshot.get("raw"), dict) else {}
    facts = _snapshot_attributes(raw)
    return {
        "id": business.id,
        "name": business.display_name,
        "trade": business.category_key,
        "market": business.market_key,
        "address": business.address,
        "website_url": business.website_url,
        "phone": business.phone,
        "google_rating": _fact_scalar(facts.get("google_rating")),
        "google_review_count": _fact_scalar(facts.get("google_review_count")),
    }


def _llm_provider(llm: LLMClient) -> str:
    return str(getattr(llm, "provider", "missing"))


def _llm_model(llm: LLMClient) -> str | None:
    value = getattr(llm, "model", None)
    return str(value) if value else None


def _llm_usage(llm: LLMClient) -> dict[str, Any]:
    value = getattr(llm, "last_usage", None)
    return value if isinstance(value, dict) else {}


def _llm_configured(llm: LLMClient) -> bool:
    return getattr(llm, "provider", "missing") != "missing"


def _merge_generated_channels(
    previous: OutreachPackageContent,
    generated: OutreachPackageContent,
) -> OutreachPackageContent:
    previous_outreach = previous.generated_outreach
    generated_outreach = generated.generated_outreach
    if previous_outreach is None or generated_outreach is None:
        return generated

    channel_names = ("instagram", "sms", "email", "call")
    merged_drafts = {}
    for channel in channel_names:
        initial = getattr(generated_outreach.channels, channel)
        previous_draft = getattr(previous_outreach.channels, channel)
        if initial is not None and previous_draft is not None:
            follow_up = previous_draft.model_dump(include={"follow_up", "follow_up_subject", "follow_up_body"})
            initial = initial.model_copy(update=follow_up)
        merged_drafts[channel] = initial or previous_draft
    merged_channels = generated_outreach.channels.model_copy(update=merged_drafts)
    selected_channels = [
        channel for channel in channel_names if getattr(merged_channels, channel) is not None
    ]
    return generated.model_copy(
        update={
            "generated_outreach": generated_outreach.model_copy(
                update={"channels": merged_channels}
            ),
            "outreach_input": generated.outreach_input.model_copy(
                update={"channels": selected_channels}
            ),
            "call": generated.call or previous.call,
            "form": generated.form or previous.form,
            "email": generated.email or previous.email,
        }
    )


def _proposal_angle(
    business_name: str,
    evidence: OutreachEvidence,
    fallback: str,
) -> str:
    key = evidence.signal_key
    value = evidence.value
    if key == "website_status" and value in {"missing", "not_listed"}:
        return f"New website concept for {business_name}: services, project proof, and a clear quote-request path"
    if key in {"website_unavailable", "mobile_viewport_missing"}:
        return f"Website refresh for {business_name}: a clearer, mobile-friendly customer path"
    return fallback


def _should_refresh_template(row: MessageModel) -> bool:
    if row.provider != "template" or row.prompt_version >= TEMPLATE_VERSION:
        return False
    content = row.content if isinstance(row.content, dict) else {}
    message = content.get("message") if isinstance(content.get("message"), dict) else {}
    body = str(message.get("body") or "").lower()
    return any(
        marker in body
        for marker in (
            " on businesses in ",
            "that help local service businesses generate more qualified inquiries and quote requests",
        )
    )


def _needs_strategy_upgrade(row: MessageModel) -> bool:
    if row.provider != "template":
        return False
    content = row.content if isinstance(row.content, dict) else {}
    strategy = content.get("strategy") if isinstance(content.get("strategy"), dict) else {}
    return (
        row.prompt_version < TEMPLATE_VERSION
        or "customer_consequence" not in strategy
        or "reply_paths" not in content
        or "message_template" not in content
    )


def _upgrade_content(
    row: MessageModel,
    fresh: OutreachPackageContent,
) -> OutreachPackageContent:
    if _should_refresh_template(row) or _looks_like_generated_copy(row.content):
        return fresh
    return _merge_legacy_draft(row.content, fresh)


def _looks_like_generated_copy(value: object) -> bool:
    if not isinstance(value, dict):
        return True
    strategy = value.get("strategy") if isinstance(value.get("strategy"), dict) else {}
    message = value.get("message") if isinstance(value.get("message"), dict) else {}
    body = str(message.get("body") or "")
    observation = str(strategy.get("observation") or "")
    positioning = str(strategy.get("seller_positioning") or "")
    next_step = str(strategy.get("next_step") or "")
    long_template = bool(
        body
        and observation
        and positioning
        and next_step
        and observation in body
        and positioning in body
        and next_step in body
    )
    compact_template = bool(
        body
        and observation
        and observation in body
        and body.rstrip().endswith(("Is improving that a priority?", "Worth reviewing?"))
    )
    return long_template or compact_template


def _merge_legacy_draft(
    legacy_data: dict[str, Any],
    fresh: OutreachPackageContent,
) -> OutreachPackageContent:
    merged = fresh.model_copy(deep=True)
    if isinstance(legacy_data.get("message"), dict):
        merged.message = WrittenDraft.model_validate(legacy_data["message"])
    if isinstance(legacy_data.get("call"), dict) and merged.call:
        legacy_call = CallDraft.model_validate(legacy_data["call"])
        merged.call.opener = legacy_call.opener
        merged.call.permission = legacy_call.permission
        merged.call.observation = legacy_call.observation
        merged.call.discovery_question = legacy_call.discovery_question
        merged.call.ask = legacy_call.ask
    if isinstance(legacy_data.get("form"), dict) and merged.form:
        merged.form = WrittenDraft.model_validate(legacy_data["form"])
    if isinstance(legacy_data.get("email"), dict) and merged.email:
        merged.email = EmailDraft.model_validate(legacy_data["email"])
    return merged
