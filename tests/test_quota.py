import uuid
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.conftest import TEST_API_KEY_ID


@pytest.mark.asyncio
async def test_check_quota_under_limit():
    """check_quota returns True when usage is under the limit."""
    from app.services.quota_service import check_quota

    mock_redis = AsyncMock()
    mock_redis.get = AsyncMock(return_value=b"50000")

    result = await check_quota(TEST_API_KEY_ID, 100, 100_000, redis_client=mock_redis)

    assert result is True


@pytest.mark.asyncio
async def test_check_quota_at_limit():
    """check_quota returns False when usage + new chars exceed limit."""
    from app.services.quota_service import check_quota

    mock_redis = AsyncMock()
    mock_redis.get = AsyncMock(return_value=b"99_950")

    result = await check_quota(TEST_API_KEY_ID, 100, 100_000, redis_client=mock_redis)

    assert result is False


@pytest.mark.asyncio
async def test_check_quota_no_prior_usage():
    """check_quota returns True when there is no prior usage (key not in Redis)."""
    from app.services.quota_service import check_quota

    mock_redis = AsyncMock()
    mock_redis.get = AsyncMock(return_value=None)

    result = await check_quota(TEST_API_KEY_ID, 500, 100_000, redis_client=mock_redis)

    assert result is True


@pytest.mark.asyncio
async def test_increment_usage_updates_redis():
    """increment_usage_redis calls INCRBY and sets TTL."""
    from app.services.quota_service import increment_usage_redis

    mock_pipeline = AsyncMock()
    mock_redis = AsyncMock()
    mock_redis.pipeline = MagicMock(return_value=mock_pipeline)
    mock_pipeline.incrby = MagicMock()
    mock_pipeline.expire = MagicMock()
    mock_pipeline.execute = AsyncMock(return_value=[100, True])

    await increment_usage_redis(TEST_API_KEY_ID, 250, redis_client=mock_redis)

    mock_pipeline.incrby.assert_called_once()
    call_args = mock_pipeline.incrby.call_args[0]
    assert call_args[1] == 250  # char_count passed correctly
    mock_pipeline.expire.assert_called_once()
    mock_pipeline.execute.assert_called_once()
