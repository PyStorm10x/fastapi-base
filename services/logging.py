import contextvars
import json
import logging
import sys
from datetime import UTC, datetime

from config import settings

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)

_EXTRA_FIELDS = (
    "user_id",
    "voice_message_id",
    "task_id",
    "stage",
    "duration_ms",
    "request_id",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for field in _EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is None and field == "request_id":
                value = request_id_var.get()
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(level: str | None = None) -> None:
    """Настраивает JSON-логирование приложения (идемпотентно).

    uvicorn.access остаётся со своим форматом (не смешиваем); логи
    приложения пишутся через logging.getLogger(__name__) и форматируются
    этим форматтером.
    """
    root = logging.getLogger()
    for handler in root.handlers:
        if getattr(handler, "_json_app_handler", False):
            return
    level_name = (level or settings.log_level or "INFO").upper()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler._json_app_handler = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(level_name)
