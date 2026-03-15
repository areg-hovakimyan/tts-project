from celery import Celery

from app.config import settings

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
