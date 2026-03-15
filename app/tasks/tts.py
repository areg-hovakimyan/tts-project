import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.celery_app import celery_app
from app.config import settings

logger = logging.getLogger(__name__)


def _get_sync_session() -> Session:
    engine = create_engine(settings.SYNC_DATABASE_URL, pool_pre_ping=True)
    return Session(engine)


@celery_app.task(
    name="app.tasks.tts.synthesize_speech",
    bind=True,
    queue="tts",
    max_retries=3,
    autoretry_for=(Exception,),
    retry_backoff=True,
    time_limit=300,
    soft_time_limit=280,
)
def synthesize_speech(self, job_id: str) -> None:
    from app.models.job import Job, JobStatus
    from app.repositories.job_repo import JobRepository
    from app.services.quota_service import increment_usage_redis_sync
    from app.storage import get_storage
    import app.tts_engine as tts_engine

    session = _get_sync_session()
    try:
        job = session.get(Job, uuid.UUID(job_id))
        if job is None:
            logger.error("Job %s not found", job_id)
            return

        # Idempotency guard
        if job.status != JobStatus.queued:
            logger.info("Job %s already in status %s, skipping", job_id, job.status)
            return

        # Mark processing
        job.status = JobStatus.processing
        job.started_at = datetime.now(timezone.utc)
        session.commit()

        # Run inference
        wav_bytes = tts_engine.infer(job.text)

        # Persist audio
        storage = get_storage()
        audio_path = storage.save(job_id, wav_bytes)

        # Estimate duration: WAV header is 44 bytes, 16-bit mono at ~22050 Hz
        # More accurately: (len - 44) / (sample_rate * 2)
        try:
            import wave, io
            with wave.open(io.BytesIO(wav_bytes)) as wf:
                duration = wf.getnframes() / wf.getframerate()
        except Exception:
            duration = len(wav_bytes) / (32000 * 2)

        # Update job
        has_webhook = bool(job.webhook_url)
        job.audio_path = audio_path
        job.duration_seconds = duration
        job.completed_at = datetime.now(timezone.utc)
        job.status = JobStatus.webhook_pending if has_webhook else JobStatus.completed
        session.commit()

        # Increment quota (Redis + Postgres)
        increment_usage_redis_sync(job.api_key_id, job.char_count)
        _upsert_usage_sync(session, job.api_key_id, job.char_count)
        session.commit()

        # Dispatch webhook delivery if needed
        if has_webhook:
            from app.tasks.webhook import deliver_webhook
            deliver_webhook.apply_async(args=[job_id], queue="webhooks")

        logger.info("Job %s completed in %.2fs", job_id, duration)

    except Exception as exc:
        session.rollback()
        job = session.get(Job, uuid.UUID(job_id))
        if job:
            job.status = JobStatus.failed
            job.error_message = str(exc)
            session.commit()
        logger.exception("Job %s failed: %s", job_id, exc)
        raise
    finally:
        session.close()


def _upsert_usage_sync(session: Session, api_key_id, char_count: int) -> None:
    from datetime import date
    from sqlalchemy import text

    period_start = date.today().replace(day=1)
    session.execute(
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
            "chars": char_count,
        },
    )
