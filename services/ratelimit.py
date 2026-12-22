import logging
import time
from dataclasses import dataclass

from redis.asyncio import Redis

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RateRule:
    """Лимит запросов на ключ.

    prefix   — пространство имён в Redis (отделяет правила друг от друга)
    limit    — сколько запросов разрешено в окне
    window   — длительность окна в секундах
    """

    prefix: str
    limit: int
    window: int


# Публичные эндпоинты без аутентификации — их можно долбить перебором.
# Ключ по IP: по e-mail лимитировать нельзя, иначе атакующий заблокирует
# легитимному пользователю вход.
LOGIN_RULE = RateRule(prefix="rl:login", limit=10, window=60)
REGISTER_RULE = RateRule(prefix="rl:register", limit=5, window=3600)
# Обмен ссылки-входа из бота на access_token идемпотентен и защищён
# подписанным JWT: перебор невозможен. Жёсткий лимит здесь только мешает
# пользователю, который перезагрузил страницу или открыл ссылку несколько
# раз (а за Traefik все запросы приходят с одного IP прокси).
PORTAL_LINK_RULE = RateRule(prefix="rl:portal_link", limit=60, window=60)


# Fallback, когда Redis недоступен: счётчик в памяти процесса.
# Хуже общего лимита на несколько воркеров, но лучше полного отсутствия
# защиты — перебор паролей всё равно упирается в лимит.
_local_counters: dict[str, tuple[int, float]] = {}


def _check_local(rule: RateRule, key: str) -> bool:
    bucket = f"{rule.prefix}:{key}:{int(time.time()) // rule.window}"
    now = time.time()

    # Периодическая очистка, чтобы словарь не рос бесконечно.
    if len(_local_counters) > 10_000:
        for stale in [
            k for k, (_, expires) in _local_counters.items() if expires < now
        ]:
            _local_counters.pop(stale, None)

    count, expires = _local_counters.get(bucket, (0, 0.0))
    if expires <= now:
        count, expires = 0, now + rule.window
    count += 1
    _local_counters[bucket] = (count, expires)
    return count <= rule.limit


async def check_rate_limit(redis: Redis | None, rule: RateRule, key: str) -> bool:
    """True — запрос разрешён, False — превышен лимит."""
    bucket = f"{rule.prefix}:{key}:{int(time.time()) // rule.window}"
    if redis is not None:
        try:
            count = await redis.incr(bucket)
            if count == 1:
                await redis.expire(bucket, rule.window)
            return count <= rule.limit
        except Exception as exc:  # noqa: BLE001 — Redis недоступен
            logger.warning("Rate limit check failed: %s", type(exc).__name__)
    return _check_local(rule, key)
