import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

import httpx

logger = logging.getLogger(__name__)

T = TypeVar("T")

MAX_ATTEMPTS = 3


def is_retryable(exc: BaseException) -> bool:
    """Транзиентные ошибки: сеть/таймаут, 5xx, 429, невалидный JSON LLM."""
    if isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.ReadError,
            httpx.RemoteProtocolError,
        ),
    ):
        return True
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and (
        status_code == 429 or status_code >= 500
    ):
        return True
    return bool(getattr(exc, "retryable", False))


async def retry_async(
    func: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = MAX_ATTEMPTS,
) -> T:
    """3 попытки с exp backoff 2**attempt секунд, только для retryable."""
    last_exc: BaseException | None = None
    for attempt in range(max_attempts):
        try:
            return await func()
        except BaseException as exc:
            last_exc = exc
            if not is_retryable(exc) or attempt == max_attempts - 1:
                raise
            delay = 2**attempt
            logger.warning(
                "retryable error (attempt %s/%s), backoff %ss",
                attempt + 1,
                max_attempts,
                delay,
            )
            await asyncio.sleep(delay)
    assert last_exc is not None
    raise last_exc
