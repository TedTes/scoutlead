from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import Engine, and_, case, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from db.models import GooglePlacesMonthlyUsageModel
from shared.errors import SoutleadError
from shared.utils import utcnow


GOOGLE_BILLING_ZONE = ZoneInfo("America/Los_Angeles")
GOOGLE_PLACES_MONTHLY_REQUEST_CAP = 1000


class GooglePlacesRequestLimitReached(SoutleadError):
    status_code = 429

    def __init__(self, period: Literal["daily", "monthly"], limit: int, reset_day: date) -> None:
        self.code = f"google_places_{period}_limit"
        self.reset_at = datetime.combine(reset_day, time.min, GOOGLE_BILLING_ZONE).astimezone(timezone.utc)
        super().__init__(
            f"Google Places {period} request limit reached.",
            {"limit": limit, "reset_at": self.reset_at.isoformat()},
        )


class GooglePlacesRequestBudget:
    def __init__(self, engine: Engine, *, limit: int = GOOGLE_PLACES_MONTHLY_REQUEST_CAP) -> None:
        if not 0 <= limit <= GOOGLE_PLACES_MONTHLY_REQUEST_CAP:
            raise ValueError("Google Places monthly request limit must be between 0 and 1000.")
        self.engine = engine
        self.limit = limit

    def reserve(self) -> None:
        today = utcnow().astimezone(GOOGLE_BILLING_ZONE).date()
        month = today.replace(day=1)
        days_in_month = monthrange(today.year, today.month)[1]
        next_month = month + timedelta(days=days_in_month)
        if self.limit == 0:
            raise GooglePlacesRequestLimitReached("monthly", self.limit, next_month)
        # Divide the monthly total exactly while spreading the remainder across days.
        allocated_through_today = self.limit * today.day // days_in_month
        allocated_before_today = self.limit * (today.day - 1) // days_in_month
        daily_limit = allocated_through_today - allocated_before_today
        tomorrow = today + timedelta(days=1)
        if daily_limit == 0:
            raise GooglePlacesRequestLimitReached("daily", daily_limit, tomorrow)

        table = GooglePlacesMonthlyUsageModel.__table__
        same_day = table.c.request_day == today
        insert = sqlite_insert if self.engine.dialect.name == "sqlite" else postgresql_insert
        reserve_slot = (
            insert(table)
            .values(month_start=month, requests_used=1, request_day=today, requests_used_today=1)
            .on_conflict_do_update(
                index_elements=[table.c.month_start],
                set_={
                    "requests_used": table.c.requests_used + 1,
                    "request_day": today,
                    "requests_used_today": case((same_day, table.c.requests_used_today + 1), else_=1),
                },
                where=and_(
                    table.c.requests_used < self.limit,
                    or_(
                        table.c.request_day.is_(None),
                        table.c.request_day < today,
                        and_(same_day, table.c.requests_used_today < daily_limit),
                    ),
                ),
            )
            .returning(table.c.requests_used)
        )
        # Commit before the HTTP call. A timed-out request may still have reached Google.
        with self.engine.begin() as conn:
            if conn.scalar(reserve_slot) is not None:
                return
            monthly_used = conn.scalar(select(table.c.requests_used).where(table.c.month_start == month))
        if monthly_used is not None and monthly_used >= self.limit:
            raise GooglePlacesRequestLimitReached("monthly", self.limit, next_month)
        raise GooglePlacesRequestLimitReached("daily", daily_limit, tomorrow)

    def post(
        self, endpoint: str, *, headers: dict[str, str], json: dict, timeout: float,
    ) -> httpx.Response:
        self.reserve()
        return httpx.post(endpoint, headers=headers, json=json, timeout=timeout)
