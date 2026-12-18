from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from importlib import import_module
from zoneinfo import ZoneInfo

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import MetaData, Table, create_engine, select

from db.models import GooglePlacesMonthlyUsageModel
from tools import google_places_budget
from tools.google_places_budget import GooglePlacesRequestLimitReached, GooglePlacesRequestBudget


@pytest.mark.parametrize(
    "monthly_used,today_used,expected_code",
    [(999, 0, "google_places_monthly_limit"), (100, 32, "google_places_daily_limit")],
)
def test_shared_budget_reserves_the_last_available_request_only_once(
    tmp_path, monkeypatch, monthly_used, today_used, expected_code,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'places.db'}")
    table = GooglePlacesMonthlyUsageModel.__table__
    table.create(engine)
    now = datetime(2026, 12, 12, 20, tzinfo=timezone.utc)
    monkeypatch.setattr(google_places_budget, "utcnow", lambda: now)
    with engine.begin() as conn:
        conn.execute(table.insert().values(
            month_start=date(2026, 12, 1),
            requests_used=monthly_used,
            request_day=date(2026, 12, 12),
            requests_used_today=today_used,
        ))

    def reserve(_: int) -> bool:
        try:
            GooglePlacesRequestBudget(engine).reserve()
        except GooglePlacesRequestLimitReached as exc:
            assert exc.code == expected_code
            return False
        return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(reserve, range(8))) == 1

    with engine.connect() as conn:
        assert conn.execute(select(table.c.requests_used, table.c.requests_used_today)).one() == (
            monthly_used + 1, today_used + 1,
        )
    engine.dispose()


def test_budget_uses_pacific_billing_month_and_counts_timeouts(places_budget, monkeypatch) -> None:
    now = datetime(2027, 1, 1, 7, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(google_places_budget, "utcnow", lambda: now)
    budget = GooglePlacesRequestBudget(places_budget.engine, limit=31)
    attempts = []

    def time_out(*args, **kwargs):
        attempts.append(args[0])
        raise httpx.ReadTimeout("Response timed out")

    monkeypatch.setattr(google_places_budget.httpx, "post", time_out)
    with pytest.raises(httpx.ReadTimeout):
        budget.post("https://example.test", headers={}, json={}, timeout=1)
    with pytest.raises(GooglePlacesRequestLimitReached) as blocked:
        budget.post("https://example.test", headers={}, json={}, timeout=1)
    reset_at = datetime(2027, 1, 1, 8, tzinfo=timezone.utc)
    assert blocked.value.reset_at == reset_at
    assert blocked.value.code == "google_places_daily_limit"
    assert len(attempts) == 1

    now = reset_at
    budget.reserve()
    table = GooglePlacesMonthlyUsageModel.__table__
    with places_budget.engine.connect() as conn:
        assert dict(conn.execute(select(table.c.month_start, table.c.requests_used)).all()) == {
            date(2026, 12, 1): 1,
            date(2027, 1, 1): 1,
        }


def test_daily_allowance_does_not_roll_over(places_budget, monkeypatch) -> None:
    now = datetime(2026, 12, 9, 20, tzinfo=timezone.utc)
    monkeypatch.setattr(google_places_budget, "utcnow", lambda: now)
    budget = GooglePlacesRequestBudget(places_budget.engine, limit=31)
    budget.reserve()

    now = datetime(2026, 12, 12, 20, tzinfo=timezone.utc)
    budget.reserve()
    with pytest.raises(GooglePlacesRequestLimitReached) as blocked:
        budget.reserve()

    assert blocked.value.code == "google_places_daily_limit"
    assert blocked.value.reset_at == datetime(2026, 12, 13, 8, tzinfo=timezone.utc)
    table = GooglePlacesMonthlyUsageModel.__table__
    with places_budget.engine.connect() as conn:
        assert conn.execute(select(table.c.requests_used, table.c.requests_used_today)).one() == (2, 1)
    assert budget.usage() == {
        "used_today": 1, "daily_limit": 1, "used_month": 2, "monthly_limit": 31,
        "resets_at": datetime(2026, 12, 13, 8, tzinfo=timezone.utc),
    }


def test_pacing_migration_preserves_requests_already_spent(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    before = import_module("db.migrations.versions.20261209_0107_google_places_monthly_usage")
    migration = import_module("db.migrations.versions.20261209_0108_google_places_daily_pacing")
    today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    with engine.begin() as conn:
        operations = Operations(MigrationContext.configure(conn))
        monkeypatch.setattr(before, "op", operations)
        monkeypatch.setattr(migration, "op", operations)
        before.upgrade()
        table = Table("google_places_monthly_usage", MetaData(), autoload_with=conn)
        conn.execute(table.insert().values(month_start=today.replace(day=1), requests_used=55))

        migration.upgrade()

        table = Table("google_places_monthly_usage", MetaData(), autoload_with=conn)
        row = conn.execute(select(table.c.requests_used, table.c.request_day, table.c.requests_used_today)).one()
        assert row == (55, today, 55)
    engine.dispose()
