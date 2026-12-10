from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from db.models import GooglePlacesMonthlyUsageModel
from shared.errors import SoutleadError
from shared.utils import utcnow


GOOGLE_BILLING_ZONE = ZoneInfo("America/Los_Angeles")
GOOGLE_PLACES_MONTHLY_REQUEST_CAP = 1000


class GooglePlacesMonthlyLimitReached(SoutleadError):
    status_code = 429
    code = "google_places_monthly_limit"

    def __init__(self, limit: int, reset_at: datetime) -> None:
        self.reset_at = reset_at
        super().__init__(
            "Google Places monthly request limit reached.",
            {"limit": limit, "reset_at": reset_at.isoformat()},
        )


class GooglePlacesRequestBudget:
    def __init__(self, engine: Engine, *, limit: int = GOOGLE_PLACES_MONTHLY_REQUEST_CAP) -> None:
        if not 0 <= limit <= GOOGLE_PLACES_MONTHLY_REQUEST_CAP:
            raise ValueError("Google Places monthly request limit must be between 0 and 1000.")
        self.engine = engine
        self.limit = limit

    def reserve(self) -> None:
        month = utcnow().astimezone(GOOGLE_BILLING_ZONE).date().replace(day=1)
        next_month = (month + timedelta(days=32)).replace(day=1)
        reset_at = datetime.combine(next_month, time.min, GOOGLE_BILLING_ZONE).astimezone(timezone.utc)
        if self.limit == 0:
            raise GooglePlacesMonthlyLimitReached(self.limit, reset_at)

        table = GooglePlacesMonthlyUsageModel.__table__
        insert = sqlite_insert if self.engine.dialect.name == "sqlite" else postgresql_insert
        reserve_slot = (
            insert(table)
            .values(month_start=month, requests_used=1)
            .on_conflict_do_update(
                index_elements=[table.c.month_start],
                set_={"requests_used": table.c.requests_used + 1},
                where=table.c.requests_used < self.limit,
            )
            .returning(table.c.requests_used)
        )
        # Commit before the HTTP call. A timed-out request may still have reached Google.
        with self.engine.begin() as conn:
            reserved = conn.scalar(reserve_slot)
        if reserved is None:
            raise GooglePlacesMonthlyLimitReached(self.limit, reset_at)

    def post(
        self, endpoint: str, *, headers: dict[str, str], json: dict, timeout: float,
    ) -> httpx.Response:
        self.reserve()
        return httpx.post(endpoint, headers=headers, json=json, timeout=timeout)
