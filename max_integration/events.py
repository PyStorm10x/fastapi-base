import asyncio
import inspect
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

WS_CHANNEL = "ws:events"


def build_event(user_id: int, event: str, data: dict[str, Any]) -> str:
    """Единый формат события WS для Redis Pub/Sub (publisher и subscriber)."""
    return json.dumps(
        {"user_id": user_id, "event": event, "data": data},
        ensure_ascii=False,
        default=str,
    )


def parse_event(raw: Any) -> dict[str, Any] | None:
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if not isinstance(payload.get("user_id"), int):
        return None
    if not isinstance(payload.get("event"), str):
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    return payload


EventHandler = Callable[[int, str, dict[str, Any]], Awaitable[None]]


async def _close_pubsub(pubsub: Any) -> None:
    close = getattr(pubsub, "aclose", None) or getattr(pubsub, "close", None)
    if close is None:
        return
    try:
        result = close()
        if inspect.isawaitable(result):
            await result
    except Exception as exc:  # noqa: BLE001
        logger.warning("pubsub close failed: %s", type(exc).__name__)


async def subscriber_loop(
    redis: Any,
    handler: EventHandler,
    channel: str = WS_CHANNEL,
    backoff_base: float = 1.0,
    max_backoff: float = 30.0,
) -> None:
    """Читает события из Redis Pub/Sub и передаёт в handler.

    При ошибке Redis — log WARN, reconnect с exp backoff (cap 30s).
    Отмена задачи — корректный выход (CancelledError пробрасывается).
    """
    attempt = 0
    while True:
        pubsub = None
        try:
            pubsub = redis.pubsub()
            await pubsub.subscribe(channel)
            attempt = 0
            while True:
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=1.0
                )
                if not message or message.get("type") != "message":
                    continue
                payload = parse_event(message.get("data"))
                if payload is None:
                    logger.warning("invalid ws event payload")
                    continue
                try:
                    await handler(
                        payload["user_id"], payload["event"], payload["data"]
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "ws event handler failed: %s", type(exc).__name__
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            attempt += 1
            delay = min(backoff_base * (2**attempt), max_backoff)
            logger.warning(
                "Redis subscriber error: %s; reconnect in %.1fs",
                type(exc).__name__,
                delay,
            )
            await asyncio.sleep(delay)
        finally:
            if pubsub is not None:
                await _close_pubsub(pubsub)
