import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

VOICE_STATUS_TTL_SECONDS = 3600


def voice_status_key(max_message_id: str) -> str:
    return f"voice:{max_message_id}"


async def set_voice_status(
    redis: Any,
    max_message_id: str,
    status: str,
    task_id: int | None = None,
) -> bool:
    """Best-effort запись статуса в Redis: ошибки не роняют обработку."""
    if redis is None:
        return False
    try:
        await redis.set(
            voice_status_key(max_message_id),
            json.dumps({"status": status, "task_id": task_id}),
            ex=VOICE_STATUS_TTL_SECONDS,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to set voice status in Redis: %s", type(exc).__name__
        )
        return False
