import anyio
import httpx
from fastapi import FastAPI

from app.dependencies import get_auth_context
from app.main import app
from auth.context import AuthContext
from leads.routes import router as leads_router
from website_scoring.rubric import CHECKS, RUBRIC_VERSION


def test_audience_routes_are_registered_when_scheduler_is_disabled() -> None:
    paths = app.openapi()["paths"]

    assert "/territories" not in paths
    assert "/audiences/options" in paths
    assert "/audiences/places" in paths
    assert "/audiences" in paths
    assert "/audiences/from-resolution" in paths
    assert "delete" in paths["/audiences/{audience_id}"]
    assert "/audiences/{audience_id}/current-batch" in paths
    assert "post" in paths["/outreach-packages/{package_id}/message"]
    assert "post" in paths["/products/from-profile"]
    assert "/discovery-runs/{run_id}/source-items" in paths
    assert "/discovery-runs/{run_id}/source-items/{source_item_id}/review" in paths


def test_lead_evaluation_rubric_exposes_the_agents_checks() -> None:
    api = FastAPI()
    api.include_router(leads_router)
    api.dependency_overrides[get_auth_context] = lambda: AuthContext(
        user_id="member", workspace_id="test-workspace"
    )

    async def request() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api), base_url="http://testserver"
        ) as client:
            return await client.get("/leads/evaluations/rubric")

    response = anyio.run(request)
    assert response.status_code == 200
    rubric = response.json()
    assert rubric["rubric_version"] == RUBRIC_VERSION
    checks = {
        check["id"]: (category["key"], check["label"], check["pass_rule"])
        for category in rubric["categories"]
        for check in category["checks"]
    }
    assert checks == {
        check.id: (check.category, check.label, check.pass_rule) for check in CHECKS
    }
