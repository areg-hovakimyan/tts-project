import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime, timezone

import httpx

from app.celery_app import celery_app
from app.config import settings

logger = logging.getLogger(__name__)


def _sign_payload(payload_json: str, timestamp: str, job_id: str) -> str:
    message = f"{timestamp}.{job_id}.{payload_json}"
    signature = hmac.new(  # noqa — correct stdlib call
        settings.WEBHOOK_SECRET.encode(),
        message.encode(),
        hashlib.sha256,
    ).hexdigest()
    return signature


@celery_app.task(
    name="app.tasks.webhook.deliver_webhook",
    bind=True,
    queue="webhooks",
    max_retries=10,
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
)
def deliver_webhook(self, job_id: str) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models.job import Job, JobStatus

    engine = create_engine(settings.SYNC_DATABASE_URL, pool_pre_ping=True)
    session = Session(engine)
    try:
        job = session.get(Job, uuid.UUID(job_id))
        if job is None:
            logger.error("Job %s not found for webhook delivery", job_id)
            return

        if job.status == JobStatus.webhook_delivered:
            logger.info("Webhook already delivered for job %s", job_id)
            return

        timestamp = datetime.now(timezone.utc).isoformat()
        audio_url = f"/api/v1/jobs/{job_id}/audio"

        payload = {
            "job_id": job_id,
            "status": job.status.value,
            "audio_url": audio_url,
            "char_count": job.char_count,
            "duration_seconds": job.duration_seconds,
            "timestamp": timestamp,
        }
        payload_json = json.dumps(payload, separators=(",", ":"))
        signature = _sign_payload(payload_json, timestamp, job_id)

        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Signature": f"sha256={signature}",
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Id": job_id,
        }

        with httpx.Client(timeout=30) as client:
            response = client.post(job.webhook_url, content=payload_json, headers=headers)

        if response.is_success:
            job.status = JobStatus.webhook_delivered
            session.commit()
            logger.info("Webhook delivered for job %s (status=%d)", job_id, response.status_code)
        else:
            job.webhook_retries = (job.webhook_retries or 0) + 1
            session.commit()
            raise httpx.HTTPStatusError(
                f"Webhook returned {response.status_code}",
                request=response.request,
                response=response,
            )

    except httpx.HTTPStatusError as exc:
        session.rollback()
        if self.request.retries >= self.max_retries:
            _mark_webhook_failed(session, job_id)
        raise self.retry(exc=exc)

    except Exception as exc:
        session.rollback()
        if self.request.retries >= self.max_retries:
            _mark_webhook_failed(session, job_id)
        logger.exception("Webhook delivery failed for job %s: %s", job_id, exc)
        raise

    finally:
        session.close()


def _mark_webhook_failed(session, job_id: str) -> None:
    from app.models.job import Job, JobStatus

    try:
        job = session.get(Job, uuid.UUID(job_id))
        if job:
            job.status = JobStatus.webhook_failed
            session.commit()
            logger.error("Webhook permanently failed for job %s after max retries", job_id)
    except Exception:
        session.rollback()
