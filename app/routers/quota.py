import calendar
from datetime import date

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_api_key, get_db
from app.models.api_key import APIKey
from app.models.usage import UsagePeriod
from app.schemas.quota import PurchaseResponse, QuotaResponse

router = APIRouter(prefix="/api/v1/quota", tags=["quota"])


@router.get("", response_model=QuotaResponse)
async def get_quota(
    api_key: APIKey = Depends(get_api_key),
    db: AsyncSession = Depends(get_db),
):
    period_start = date.today().replace(day=1)
    last_day = calendar.monthrange(period_start.year, period_start.month)[1]
    period_end = period_start.replace(day=last_day)

    result = await db.execute(
        select(UsagePeriod).where(
            UsagePeriod.api_key_id == api_key.id,
            UsagePeriod.period_start == period_start,
        )
    )
    usage = result.scalar_one_or_none()

    chars_used = usage.chars_used if usage else 0
    requests_count = usage.requests_count if usage else 0

    return QuotaResponse(
        chars_used=chars_used,
        chars_limit=api_key.chars_limit,
        chars_remaining=max(0, api_key.chars_limit - chars_used),
        requests_count=requests_count,
        period_start=period_start,
        period_end=period_end,
    )


@router.post("/purchase", response_model=PurchaseResponse)
async def purchase_quota(
    api_key: APIKey = Depends(get_api_key),
    db: AsyncSession = Depends(get_db),
):
    TOKENS_PER_PACK = 100_000
    PRICE = 20.0

    api_key.chars_limit += TOKENS_PER_PACK
    await db.commit()
    await db.refresh(api_key)

    return PurchaseResponse(
        chars_added=TOKENS_PER_PACK,
        new_limit=api_key.chars_limit,
        amount_charged=PRICE,
    )
