import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis

from config import settings
from kanban_app.router import router as kanban_router
from max_integration.bot import router as bot_router
from max_integration.bot import setup_global_bot
from max_integration.client import MaxClient
from max_integration.events import WS_CHANNEL, subscriber_loop
from max_integration.webhook import router as webhook_router
from services.llm import GigaChatClient
from services.logging import request_id_var, setup_logging
from services.ratelimit import (
    LOGIN_RULE,
    PORTAL_LINK_RULE,
    REGISTER_RULE,
    check_rate_limit,
)
from services.tls import build_ssl_context
from settings_app.router import router as settings_router
from tasks_app.portal import router as portal_router
from tasks_app.router import router as tasks_router
from tasks_app.websocket import router as ws_router
from tasks_app.websocket import ws_manager
from users_app.router import router as users_router

logger = logging.getLogger(__name__)


def _create_redis() -> Redis:
    return Redis.from_url(settings.redis_url, decode_responses=True)


async def _ws_event_handler(user_id: int, event: str, data: dict) -> None:
    await ws_manager.publish_local(user_id, event, data)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    # Если app.state.arq_pool is None — webhook НЕ теряет событие молча:
    # возвращает 503 и логирует ERROR, чтобы MAX повторил доставку позже.
    try:
        app.state.arq_pool = await create_pool(
            RedisSettings.from_dsn(settings.redis_url)
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("ARQ pool is unavailable at startup: %s", exc)
        app.state.arq_pool = None

    app.state.http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=5.0, read=30.0, write=30.0, pool=5.0),
        verify=build_ssl_context(),
    )
    # LLM-клиент для HTTP-роутов («Дать пинка», «Дать совет»).
    app.state.llm_client = GigaChatClient(http_client=app.state.http_client)
    # Общий MAX-бот: регистрируем webhook и меню команд (если задан
    # MAX_BOT_TOKEN). Ошибки MAX не должны ронять запуск приложения.
    try:
        await setup_global_bot(MaxClient(http_client=app.state.http_client))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Global MAX bot setup failed: %s", exc)
    app.state.redis = _create_redis()
    app.state.ws_subscriber_task = asyncio.create_task(
        subscriber_loop(app.state.redis, _ws_event_handler, WS_CHANNEL)
    )
    try:
        yield
    finally:
        task = app.state.ws_subscriber_task
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=5.0)
        except (TimeoutError, asyncio.CancelledError):
            pass
        if app.state.arq_pool is not None:
            await app.state.arq_pool.close()
        await app.state.http_client.aclose()
        try:
            await app.state.redis.aclose()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis close failed: %s", type(exc).__name__)


app = FastAPI(title="Голос → задача", lifespan=lifespan)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = str(uuid4())
    token = request_id_var.set(request_id)
    request.state.request_id = request_id
    try:
        response = await call_next(request)
    finally:
        request_id_var.reset(token)

    # Базовые security-заголовки. XSS-фильтрация браузерами отключается
    # X-Content-Type-Options, встраивание в iframe — X-Frame-Options.
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


# Пути, которые лимитируются по IP. Публичные и неаутентифицированные —
# именно они доступны для перебора.
_RATE_LIMITED_PATHS = {
    "/auth/login": LOGIN_RULE,
    "/auth/register": REGISTER_RULE,
    "/auth/portal-link": PORTAL_LINK_RULE,
}


def _client_ip(request: Request) -> str:
    """IP клиента с учётом обратного прокси (Traefik).

    В production api доступен только через сеть Traefik, и
    `request.client.host` — это IP контейнера прокси: один на всех
    пользователей. Без реального IP общий лимит быстро блокировал вход
    всем подряд. Traefik проставляет X-Real-Ip и X-Forwarded-For.
    """
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    forwarded = request.headers.get("x-forwarded-for") or ""
    first = forwarded.split(",")[0].strip()
    if first:
        return first
    return request.client.host if request.client else "unknown"


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    rule = _RATE_LIMITED_PATHS.get(request.url.path)
    if rule is None:
        return await call_next(request)

    client = _client_ip(request)
    # app.state.redis отсутствует, если lifespan не выполнялся (тесты
    # с ASGITransport) — тогда check_rate_limit уйдёт в локальный fallback.
    redis = getattr(request.app.state, "redis", None)
    if not await check_rate_limit(redis, rule, client):
        return JSONResponse(
            status_code=429,
            content={"detail": "Too many requests, try again later"},
            headers={"Retry-After": str(rule.window)},
        )
    return await call_next(request)


# CORS не настраивается: портал (Jinja2 + JS) и API — один origin.
# Если появится внешний фронтенд — добавить CORSMiddleware с явным
# списком origins.

app.mount(
    "/static",
    StaticFiles(directory=Path(__file__).resolve().parent / "static"),
    name="static",
)

app.include_router(users_router)
app.include_router(settings_router)
app.include_router(bot_router)
app.include_router(webhook_router)
app.include_router(tasks_router)
app.include_router(kanban_router)
app.include_router(ws_router)
app.include_router(portal_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
