from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import create_engine, select

from db.models import GooglePlacesMonthlyUsageModel
from tools import google_places_budget
from tools.google_places_budget import GooglePlacesMonthlyLimitReached, GooglePlacesRequestBudget


def test_shared_budget_reserves_the_last_monthly_request_only_once(tmp_path, monkeypatch) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'places.db'}")
    table = GooglePlacesMonthlyUsageModel.__table__
    table.create(engine)
    now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(google_places_budget, "utcnow", lambda: now)
    with engine.begin() as conn:
        conn.execute(table.insert().values(month_start=date(2026, 12, 1), requests_used=999))

    def reserve(_: int) -> bool:
        try:
            GooglePlacesRequestBudget(engine).reserve()
        except GooglePlacesMonthlyLimitReached:
            return False
        return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(reserve, range(8))) == 1

    with engine.connect() as conn:
        assert conn.scalar(select(table.c.requests_used)) == 1000
    engine.dispose()


def test_budget_uses_pacific_billing_month_and_counts_timeouts(places_budget, monkeypatch) -> None:
    now = datetime(2027, 1, 1, 7, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(google_places_budget, "utcnow", lambda: now)
    budget = GooglePlacesRequestBudget(places_budget.engine, limit=1)
    attempts = []

    def time_out(*args, **kwargs):
        attempts.append(args[0])
        raise httpx.ReadTimeout("Response timed out")

    monkeypatch.setattr(google_places_budget.httpx, "post", time_out)
    with pytest.raises(httpx.ReadTimeout):
        budget.post("https://example.test", headers={}, json={}, timeout=1)
    with pytest.raises(GooglePlacesMonthlyLimitReached) as blocked:
        budget.post("https://example.test", headers={}, json={}, timeout=1)
    reset_at = datetime(2027, 1, 1, 8, tzinfo=timezone.utc)
    assert blocked.value.reset_at == reset_at
    assert len(attempts) == 1

    now = reset_at
    budget.reserve()
    table = GooglePlacesMonthlyUsageModel.__table__
    with places_budget.engine.connect() as conn:
        assert dict(conn.execute(select(table.c.month_start, table.c.requests_used)).all()) == {
            date(2026, 12, 1): 1,
            date(2027, 1, 1): 1,
        }
