import logging

from celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="tasks.send_thank_you_email", max_retries=3, retry_backoff=True, retry_jitter=True)
def send_thank_you_email(username: str, title: str) -> str:
    logger.info("Отправляем письмо %s за мнение о «%s»", username, title)
    return f"Письмо отправлено: {username}, «{title}»"