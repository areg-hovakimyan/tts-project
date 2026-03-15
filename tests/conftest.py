import hashlib
import uuid
from datetime import datetime, timezone
from typing import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.api_key import APIKey
from app.models.job import Job, JobStatus

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

TEST_API_KEY_RAW = "test-api-key-1234567890abcdef"
TEST_API_KEY_HASH = hashlib.sha256(TEST_API_KEY_RAW.encode()).hexdigest()
TEST_API_KEY_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
TEST_JOB_ID = uuid.UUID("00000000-0000-0000-0000-000000000002")


def make_api_key(chars_limit: int = 100_000) -> APIKey:
    key = APIKey.__new__(APIKey)
    key.id = TEST_API_KEY_ID
    key.key_hash = TEST_API_KEY_HASH
    key.name = "test-key"
    key.chars_limit = chars_limit
    key.is_active = True
    key.created_at = datetime.now(timezone.utc)
    return key


def make_job(status: JobStatus = JobStatus.queued, audio_path: str = None) -> Job:
    job = Job.__new__(Job)
    job.id = TEST_JOB_ID
    job.api_key_id = TEST_API_KEY_ID
    job.text = "Hello world"
    job.char_count = len("Hello world")
    job.status = status
    job.celery_task_id = None
    job.audio_path = audio_path
    job.duration_seconds = 1.0 if audio_path else None
    job.webhook_url = None
    job.webhook_retries = 0
    job.error_message = None
    job.created_at = datetime.now(timezone.utc)
    job.started_at = None
    job.completed_at = None
    return job


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_db_session():
    session = AsyncMock(spec=AsyncSession)
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    session.refresh = AsyncMock()
    session.flush = AsyncMock()
    return session


@pytest.fixture
def api_key():
    return make_api_key()


@pytest_asyncio.fixture
async def client(mock_db_session, api_key) -> AsyncGenerator[AsyncClient, None]:
    # Override get_db and get_api_key dependencies
    from app.dependencies import get_api_key, get_db

    async def override_get_db():
        yield mock_db_session

    async def override_get_api_key(**kwargs):
        return api_key

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_api_key] = override_get_api_key

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac

    app.dependency_overrides.clear()
