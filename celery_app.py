from celery import Celery

from config import settings

celery_app = Celery(
    "what_to_watch",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Europe/Minsk",
    enable_utc=True,
)