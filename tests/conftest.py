import os

import pytest
from sqlalchemy import create_engine


# App import constructs the service container, which requires a syntactically valid
# PostgreSQL URL even when tests do not open a database connection.
if not os.getenv("DATABASE_URL", "").strip():
    os.environ["DATABASE_URL"] = "postgresql://test:test@localhost:5432/scoutlead_test"

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("AUTO_CREATE_TABLES", "false")


@pytest.fixture
def places_budget():
    from db.models import GooglePlacesMonthlyUsageModel
    from tools.google_places_budget import GooglePlacesRequestBudget

    engine = create_engine("sqlite:///:memory:")
    GooglePlacesMonthlyUsageModel.__table__.create(engine)
    try:
        yield GooglePlacesRequestBudget(engine)
    finally:
        engine.dispose()
