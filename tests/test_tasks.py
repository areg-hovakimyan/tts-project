import io
import struct
import uuid
import wave
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.models.job import JobStatus
from tests.conftest import TEST_API_KEY_ID, TEST_JOB_ID, make_job


def _make_wav_bytes() -> bytes:
    """Create minimal valid WAV bytes for testing."""
    buf = io.BytesIO()
    sample_rate = 22050
    n_samples = sample_rate  # 1 second of silence
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{n_samples}h", *([0] * n_samples)))
    buf.seek(0)
    return buf.read()


# ---------------------------------------------------------------------------
# synthesize_speech task
# ---------------------------------------------------------------------------


def test_synthesize_speech_completes(tmp_path):
    """synthesize_speech updates job to completed and saves audio."""
    job = make_job(status=JobStatus.queued)
    wav_bytes = _make_wav_bytes()
    audio_path = str(tmp_path / f"{TEST_JOB_ID}.wav")

    mock_session = MagicMock()
    mock_session.get.return_value = job
    mock_session.commit = MagicMock()
    mock_session.close = MagicMock()

    with (
        patch("app.tasks.tts._get_sync_session", return_value=mock_session),
        patch("app.tts_engine.infer", return_value=wav_bytes),
        patch("app.storage.LocalStorage.save", return_value=audio_path),
        patch("app.storage.LocalStorage.get_path", return_value=audio_path),
        patch("app.services.quota_service.increment_usage_redis_sync"),
        patch("app.tasks.tts._upsert_usage_sync"),
    ):
        from app.tasks.tts import synthesize_speech
        synthesize_speech(str(TEST_JOB_ID))

    assert job.status == JobStatus.completed
    assert job.audio_path == audio_path
    assert job.duration_seconds is not None
    assert job.completed_at is not None


def test_synthesize_speech_skips_non_queued():
    """synthesize_speech exits early if job status is not queued (idempotency)."""
    job = make_job(status=JobStatus.completed)

    mock_session = MagicMock()
    mock_session.get.return_value = job
    mock_session.close = MagicMock()

    with (
        patch("app.tasks.tts._get_sync_session", return_value=mock_session),
        patch("app.tts_engine.infer") as mock_infer,
    ):
        from app.tasks.tts import synthesize_speech
        synthesize_speech(str(TEST_JOB_ID))

    mock_infer.assert_not_called()


# ---------------------------------------------------------------------------
# deliver_webhook task
# ---------------------------------------------------------------------------


def _call_deliver_webhook(job_id: str) -> None:
    """Invoke deliver_webhook bypassing Celery broker (CELERY_TASK_ALWAYS_EAGER)."""
    import celery
    from app.celery_app import celery_app
    from app.tasks.webhook import deliver_webhook

    with celery_app.conf.update(task_always_eager=True):
        deliver_webhook.apply(args=[job_id])


def test_deliver_webhook_success():
    """deliver_webhook marks status=webhook_delivered on 2xx response."""
    job = make_job(status=JobStatus.webhook_pending)
    job.webhook_url = "https://example.com/webhook"

    mock_session = MagicMock()
    mock_session.get.return_value = job
    mock_session.commit = MagicMock()
    mock_session.close = MagicMock()

    mock_response = MagicMock()
    mock_response.is_success = True
    mock_response.status_code = 200

    mock_ctx = MagicMock()
    mock_ctx.__enter__ = MagicMock(return_value=mock_ctx)
    mock_ctx.__exit__ = MagicMock(return_value=False)
    mock_ctx.post = MagicMock(return_value=mock_response)

    with (
        patch("app.tasks.webhook.create_engine", return_value=MagicMock()),
        patch("app.tasks.webhook.Session", return_value=mock_session),
        patch("httpx.Client", return_value=mock_ctx),
    ):
        _call_deliver_webhook(str(TEST_JOB_ID))

    assert job.status == JobStatus.webhook_delivered


def test_deliver_webhook_already_delivered():
    """deliver_webhook returns immediately if already delivered."""
    job = make_job(status=JobStatus.webhook_delivered)

    mock_session = MagicMock()
    mock_session.get.return_value = job
    mock_session.close = MagicMock()

    with (
        patch("app.tasks.webhook.create_engine", return_value=MagicMock()),
        patch("app.tasks.webhook.Session", return_value=mock_session),
        patch("httpx.Client") as mock_httpx,
    ):
        _call_deliver_webhook(str(TEST_JOB_ID))

    mock_httpx.assert_not_called()
