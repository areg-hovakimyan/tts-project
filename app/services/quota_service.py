import calendar
import uuid
from datetime import date, datetime
from typing import Optional

import redis.asyncio as aioredis
import redis as sync_redis

from app.config import settings


def _quota_key(api_key_id: uuid.UUID, period: date) -> str:
    return f"quota:{api_key_id}:{period.strftime('%Y-%m')}"


def _seconds_until_month_end() -> int:
    now = datetime.utcnow()
    last_day = calendar.monthrange(now.year, now.month)[1]
    end_of_month = datetime(now.year, now.month, last_day, 23, 59, 59)
    return max(1, int((end_of_month - now).total_seconds()))


async def check_quota(
    api_key_id: uuid.UUID,
    char_count: int,
    limit: int,
    redis_client: Optional[aioredis.Redis] = None,
) -> bool:
    """Return True if request is within quota, False if exceeded."""
    client = redis_client or aioredis.from_url(settings.REDIS_URL)
    try:
        period = date.today().replace(day=1)
        key = _quota_key(api_key_id, period)
        current = await client.get(key)
        used = int(current) if current else 0
        return (used + char_count) <= limit
    finally:
        if redis_client is None:
            await client.aclose()


async def increment_usage_redis(
    api_key_id: uuid.UUID,
    char_count: int,
    redis_client: Optional[aioredis.Redis] = None,
) -> None:
    """Atomic INCRBY in Redis with TTL set to end of month."""
    client = redis_client or aioredis.from_url(settings.REDIS_URL)
    try:
        period = date.today().replace(day=1)
        key = _quota_key(api_key_id, period)
        pipe = client.pipeline()
        pipe.incrby(key, char_count)
        pipe.expire(key, _seconds_until_month_end())
        await pipe.execute()
    finally:
        if redis_client is None:
            await client.aclose()


def increment_usage_redis_sync(api_key_id: uuid.UUID, char_count: int) -> None:
    """Synchronous version for use inside Celery tasks."""
    client = sync_redis.from_url(settings.REDIS_URL)
    period = date.today().replace(day=1)
    key = _quota_key(api_key_id, period)
    pipe = client.pipeline()
    pipe.incrby(key, char_count)
    pipe.expire(key, _seconds_until_month_end())
    pipe.execute()
    client.close()
