from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.dependencies import AIControls, AppServices, CurrentAuth, DbSession, current_workspace_id, get_services
from campaigns.repository import CampaignRepository
from campaigns.schemas import LeadSeedInput
from leads.repository import LeadRepository
from leads.approach_service import LeadApproachService
from leads.evaluation import (
    CheckOverride,
    EvaluationLookup,
    EvaluationScope,
    EvaluationStart,
    LeadEvaluationService,
    RejudgeRequest,
    RejudgeStart,
)
from leads.schemas import LeadContactPolicyUpdate, LeadRead, LeadUpdate
from leads.workspace import (
    lead_with_phone,
    leads_with_phones,
    WorkspaceLeadPage,
    WorkspaceLeadService,
    WorkspaceLeadSort,
    WorkspaceLeadView,
    WorkspaceLeadWebsiteFilter,
)
from leads.service import LeadQualificationService
from outcomes.schemas import LeadOutcome, LeadOutcomeCreate, OutcomeSource
from outcomes.service import OutcomeService
from territories.refill import enqueue_refill_if_depleted
from website_scoring.rubric import CATEGORIES, CHECKS, RUBRIC_VERSION

router = APIRouter(tags=["leads"])


@router.get("/campaigns/{campaign_id}/leads", response_model=list[LeadRead])
def list_campaign_leads(campaign_id: str, session: DbSession, auth: CurrentAuth):
    CampaignRepository(session, workspace_id=auth.workspace_id).get(campaign_id)
    return leads_with_phones(session, LeadRepository(session, workspace_id=auth.workspace_id).list_by_campaign(campaign_id))


@router.post("/campaigns/{campaign_id}/leads/seeds", response_model=list[LeadRead])
def add_campaign_seed_leads(
    campaign_id: str,
    seeds: list[LeadSeedInput],
    session: DbSession,
    auth: CurrentAuth,
):
    campaign = CampaignRepository(session, workspace_id=auth.workspace_id).get(campaign_id)
    leads = LeadRepository(session, workspace_id=auth.workspace_id)
    return leads_with_phones(session, [leads.create_from_seed(campaign_id, campaign.product_id, seed) for seed in seeds])


@router.get("/leads", response_model=WorkspaceLeadPage)
def list_workspace_leads(
    session: DbSession,
    auth: CurrentAuth,
    view: WorkspaceLeadView = "inbox",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, max_length=200),
    follow_up: bool = False,
    outreach_stage: str | None = Query(default=None, max_length=24),
    sort_due: bool = False,
    include_evaluations: bool = False,
    product_id: str | None = Query(default=None, max_length=64),
    created_after: datetime | None = None,
    run_id: str | None = Query(default=None, max_length=64),
    sort: Annotated[
        WorkspaceLeadSort, Query(description="Inbox ordering. Opportunity sorts all eligible leads before pagination."),
    ] = "recent",
    website: Annotated[
        WorkspaceLeadWebsiteFilter, Query(description="Inbox website filter. No website requires a confirmed finding."),
    ] = "all",
):
    return WorkspaceLeadService(
        session,
        workspace_id=auth.workspace_id or "workspace_default",
    ).page(view=view, limit=limit, offset=offset, search=search, follow_up=follow_up,
           outreach_stage=outreach_stage, sort_due=sort_due, include_evaluations=include_evaluations,
           sort=sort, website=website, product_id=product_id, created_after=created_after,
           run_id=run_id)


@router.post("/leads/evaluations/estimate")
def estimate_evaluation(scope: EvaluationScope, session: DbSession, auth: CurrentAuth, ai: AIControls):
    estimate, _ = LeadEvaluationService(session, current_workspace_id(auth)).prepare(scope, ai)
    return estimate


@router.post("/leads/evaluations", status_code=202)
def start_evaluation(data: EvaluationStart, session: DbSession, auth: CurrentAuth, ai: AIControls):
    return {"queued": LeadEvaluationService(session, current_workspace_id(auth)).start(data, ai)}


@router.post("/leads/evaluations/status")
def evaluation_status(data: EvaluationLookup, session: DbSession, auth: CurrentAuth):
    return LeadEvaluationService(session, current_workspace_id(auth)).status(data.keys)


@router.get("/leads/evaluations/rubric")
def evaluation_rubric(auth: CurrentAuth):
    return {
        "rubric_version": RUBRIC_VERSION,
        "categories": [
            {
                "key": category.key,
                "label": category.label,
                "checks": [
                    {"id": check.id, "label": check.label, "pass_rule": check.pass_rule}
                    for check in CHECKS if check.category == category.key
                ],
            }
            for category in CATEGORIES
        ],
    }


@router.post("/leads/evaluations/check-override")
def override_evaluation_check(data: CheckOverride, session: DbSession, auth: CurrentAuth):
    """Correct the finding for one website check."""
    return LeadEvaluationService(session, current_workspace_id(auth)).override_check(
        data, actor=auth.user_id,
    )


@router.post("/leads/evaluations/rejudge/estimate")
def estimate_evaluation_rejudge(data: RejudgeRequest, session: DbSession, auth: CurrentAuth, ai: AIControls):
    return LeadEvaluationService(session, current_workspace_id(auth)).rejudge_estimate(data, ai)


@router.post("/leads/evaluations/rejudge", status_code=202)
def start_evaluation_rejudge(data: RejudgeStart, session: DbSession, auth: CurrentAuth, ai: AIControls):
    """Re-run only the verdict step on the current (corrected) findings."""
    return LeadEvaluationService(session, current_workspace_id(auth)).rejudge(data, ai)


@router.get("/leads/{lead_id}", response_model=LeadRead)
def get_lead(lead_id: str, session: DbSession, auth: CurrentAuth):
    return lead_with_phone(session, LeadRepository(session, workspace_id=auth.workspace_id).get(lead_id))


@router.patch("/leads/{lead_id}", response_model=LeadRead)
def update_lead(lead_id: str, update: LeadUpdate, session: DbSession, auth: CurrentAuth):
    repository = LeadRepository(session, workspace_id=auth.workspace_id)
    previous = repository.get(lead_id)
    previous_review_status = previous.review_status
    lead = repository.update(lead_id, update)
    if previous_review_status != "not_fit" and lead.review_status == "not_fit":
        OutcomeService(
            session,
            workspace_id=auth.workspace_id,
            recorded_by=auth.user_id,
        ).record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.NOT_A_FIT,
                source=OutcomeSource.MANUAL,
                note=lead.review_note,
            ),
        )
    enqueue_refill_if_depleted(session, lead.territory_id)
    return lead_with_phone(session, lead)


@router.patch("/leads/{lead_id}/contact-policy", response_model=LeadRead)
def update_lead_contact_policy(
    lead_id: str,
    update: LeadContactPolicyUpdate,
    session: DbSession,
    auth: CurrentAuth,
):
    return lead_with_phone(
        session, LeadRepository(session, workspace_id=auth.workspace_id).update_contact_policy(lead_id, update),
    )


@router.post("/leads/{lead_id}/qualify", response_model=LeadRead)
def qualify_lead(
    lead_id: str,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    LeadRepository(session, workspace_id=auth.workspace_id).get(lead_id)
    return lead_with_phone(session, LeadQualificationService(
        session=session,
        llm=services.llm,
        workspace_id=auth.workspace_id,
    ).qualify(lead_id))


@router.post("/leads/{lead_id}/approach", response_model=LeadRead)
def generate_lead_approach(
    lead_id: str,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    return lead_with_phone(session, LeadApproachService(
        session=session,
        llm=services.llm,
        workspace_id=auth.workspace_id,
    ).generate(lead_id))
