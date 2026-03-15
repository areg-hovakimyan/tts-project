import logging

from celery import Celery
from celery.signals import worker_process_init

from app.config import settings

logger = logging.getLogger(__name__)

celery_app = Celery(
    "tts",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["app.tasks.tts", "app.tasks.webhook"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_routes={
        "app.tasks.tts.*": {"queue": "tts"},
        "app.tasks.webhook.*": {"queue": "webhooks"},
    },
    task_queues={
        "tts": {"exchange": "tts", "routing_key": "tts"},
        "webhooks": {"exchange": "webhooks", "routing_key": "webhooks"},
    },
)


@worker_process_init.connect
def preload_tts_model(**kwargs):
    import sys
    # Only load on the tts worker process, not the webhook worker
    args = " ".join(sys.argv)
    if "-Q" in args and "tts" not in args:
        return
    logger.info("Pre-loading TTS model in worker process...")
    import app.tts_engine as tts_engine
    tts_engine.get_model()
    logger.info("TTS model ready.")
