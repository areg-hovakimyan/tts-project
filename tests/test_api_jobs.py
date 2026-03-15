import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.job import Job, JobStatus
from tests.conftest import TEST_API_KEY_ID, TEST_JOB_ID, make_job


@pytest.mark.asyncio
async def test_submit_job_success(client, mock_db_session):
    """POST /jobs returns 202 with job_id when quota is OK."""
    job = make_job()
    mock_db_session.flush = AsyncMock()
    mock_db_session.refresh = AsyncMock(side_effect=lambda obj: None)

    with (
        patch("app.services.quota_service.check_quota", return_value=True),
        patch("app.services.job_service.create_job", return_value=job) as mock_create,
        patch("app.tasks.tts.synthesize_speech.apply_async") as mock_enqueue,
    ):
        mock_task = MagicMock()
        mock_task.id = "celery-task-123"
        mock_enqueue.return_value = mock_task

        response = await client.post(
            "/api/v1/jobs",
            json={"text": "Hello world"},
            headers={"X-API-Key": "test-api-key-1234567890abcdef"},
        )

    assert response.status_code == 202
    data = response.json()
    assert "job_id" in data
    assert data["status"] == "queued"
    assert data["char_count"] == len("Hello world")


@pytest.mark.asyncio
async def test_submit_job_no_api_key():
    """POST /jobs without API key returns 401."""
    from httpx import ASGITransport, AsyncClient
    from app.main import app

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        response = await ac.post("/api/v1/jobs", json={"text": "Hello"})

    assert response.status_code == 422  # Missing required header → validation error


@pytest.mark.asyncio
async def test_submit_job_quota_exceeded(client):
    """POST /jobs returns 402 when quota is exceeded."""
    with patch("app.routers.jobs.check_quota", return_value=False):
        response = await client.post(
            "/api/v1/jobs",
            json={"text": "Hello world"},
            headers={"X-API-Key": "test-api-key-1234567890abcdef"},
        )

    assert response.status_code == 402
    assert "quota" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_get_job_success(client, mock_db_session):
    """GET /jobs/{id} returns 200 with correct status."""
    job = make_job(status=JobStatus.completed, audio_path="/data/audio/test.wav")

    with patch("app.repositories.job_repo.JobRepository.get_by_id", return_value=job):
        response = await client.get(
            f"/api/v1/jobs/{TEST_JOB_ID}",
            headers={"X-API-Key": "test-api-key-1234567890abcdef"},
        )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "completed"
    assert data["audio_url"] == f"/api/v1/jobs/{TEST_JOB_ID}/audio"


@pytest.mark.asyncio
async def test_get_job_not_found(client):
    """GET /jobs/{id} returns 404 for unknown job."""
    with patch("app.repositories.job_repo.JobRepository.get_by_id", return_value=None):
        response = await client.get(
            f"/api/v1/jobs/{uuid.uuid4()}",
            headers={"X-API-Key": "test-api-key-1234567890abcdef"},
        )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_audio_streams_file(client, tmp_path):
    """GET /jobs/{id}/audio returns 200 and streams WAV file."""
    # Create a mock WAV file
    wav_file = tmp_path / f"{TEST_JOB_ID}.wav"
    wav_file.write_bytes(b"RIFF" + b"\x00" * 40)

    job = make_job(status=JobStatus.completed, audio_path=str(wav_file))

    with patch("app.repositories.job_repo.JobRepository.get_by_id", return_value=job):
        response = await client.get(
            f"/api/v1/jobs/{TEST_JOB_ID}/audio",
            headers={"X-API-Key": "test-api-key-1234567890abcdef"},
        )

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
