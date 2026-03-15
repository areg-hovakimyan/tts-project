import uuid
from datetime import date
from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.usage import UsagePeriod


class QuotaRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_usage(self, api_key_id: uuid.UUID, period_start: date) -> Optional[UsagePeriod]:
        result = await self.session.execute(
            select(UsagePeriod).where(
                UsagePeriod.api_key_id == api_key_id,
                UsagePeriod.period_start == period_start,
            )
        )
        return result.scalar_one_or_none()

    async def upsert_usage(
        self, api_key_id: uuid.UUID, period_start: date, chars_delta: int
    ) -> None:
        await self.session.execute(
            text(
                """
                INSERT INTO usage_periods (id, api_key_id, period_start, chars_used, requests_count, updated_at)
                VALUES (gen_random_uuid(), :api_key_id, :period_start, :chars, 1, now())
                ON CONFLICT (api_key_id, period_start) DO UPDATE
                SET chars_used = usage_periods.chars_used + :chars,
                    requests_count = usage_periods.requests_count + 1,
                    updated_at = now()
                """
            ),
            {
                "api_key_id": str(api_key_id),
                "period_start": period_start,
                "chars": chars_delta,
            },
        )
