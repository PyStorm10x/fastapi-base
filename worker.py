import logging
from typing import Any

import httpx
from arq.connections import RedisSettings
from redis.asyncio import Redis
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from config import settings
from max_integration.client import MaxClient
from max_integration.events import WS_CHANNEL, build_event
from max_integration.models import VoiceMessage
from services.crypto import decrypt
from services.llm import (
    NOT_RECOGNIZED_TITLE,
    GigaChatClient,
    LLMClient,
)
from services.logging import request_id_var, setup_logging
from services.retry import retry_async
from services.stt import STTProvider, STTUnavailable, get_stt_provider
from services.voice_status import set_voice_status
from settings_app import services as settings_services
from tasks_app import repository as tasks_repository
from tasks_app.models import Task, TaskSource, TaskStatus

logger = logging.getLogger(__name__)

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024

MSG_RETRY = "Не смог обработать голосовое, попробуйте ещё раз"
MSG_NOT_RECOGNIZED = (
    "Не смог распознать задачу, попробуйте переформулировать"
)


async def _set_voice_status(
    redis: Any, max_message_id: str, status: str, task_id: int | None = None
) -> None:
    await set_voice_status(redis, max_message_id, status, task_id)


async def _send_reply(
    max_client: MaxClient, bot_token: str, chat_id: str | None, text: str
) -> None:
    if not chat_id:
        logger.warning("No chat_id for reply")
        return
    try:
        await max_client.send_message(bot_token, chat_id, text)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to send MAX reply: %s", type(exc).__name__)


async def process_voice(
    ctx: dict[str, Any],
    voice_message_id: int,
    request_id: str | None = None,
) -> None:
    token = request_id_var.set(request_id) if request_id else None
    try:
        await _process_voice(ctx, voice_message_id)
    finally:
        if token is not None:
            request_id_var.reset(token)


async def _process_voice(
    ctx: dict[str, Any], voice_message_id: int
) -> None:
    session_factory = ctx["session_factory"]
    max_client: MaxClient = ctx["max_client"]
    stt: STTProvider = ctx["stt_provider"]
    llm: LLMClient = ctx["llm_client"]
    redis = ctx.get("redis")

    async with session_factory() as session:
        voice = await session.get(VoiceMessage, voice_message_id)
        if voice is None:
            logger.warning("voice_message %s not found", voice_message_id)
            return

        existing = await tasks_repository.get_by_voice_message_id(
            session, voice_message_id
        )
        if existing is not None:
            logger.info(
                "voice_message_id=%s already processed task_id=%s",
                voice_message_id,
                existing.id,
            )
            return

        bot = await settings_services.get_bot_settings(session, voice.user_id)
        if bot is None or not bot.is_active:
            logger.error(
                "voice_message_id=%s: bot not configured or inactive",
                voice_message_id,
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            return

        bot_token = decrypt(bot.bot_token_encrypted)

        # 1. Скачивание аудио из MAX
        try:
            file_bytes = await retry_async(
                lambda: max_client.get_file(bot_token, voice.file_id)
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "voice_message_id=%s stage=download_failed error=%s",
                voice_message_id,
                type(exc).__name__,
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            await _send_reply(max_client, bot_token, voice.chat_id, MSG_RETRY)
            return

        if len(file_bytes) > MAX_FILE_SIZE_BYTES:
            logger.warning(
                "voice_message_id=%s too large: %s bytes",
                voice_message_id,
                len(file_bytes),
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            await _send_reply(max_client, bot_token, voice.chat_id, MSG_RETRY)
            return

        # 2. STT (fallback внутри провайдера; не retryable)
        logger.info(
            "voice_message_id=%s stage=stt_start", voice_message_id
        )
        try:
            transcript = await stt.transcribe(file_bytes, "audio/ogg")
        except STTUnavailable as exc:
            logger.error(
                "voice_message_id=%s stage=stt_failed error=%s",
                voice_message_id,
                type(exc).__name__,
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            await _send_reply(max_client, bot_token, voice.chat_id, MSG_RETRY)
            return
        logger.info(
            "voice_message_id=%s stage=stt_done transcript_len=%s",
            voice_message_id,
            len(transcript),
        )

        # Транскрипт сохраняем до LLM, чтобы не потерять при падении LLM
        voice.transcript = transcript
        await session.commit()

        # 3. LLM с retry (только retryable)
        logger.info(
            "voice_message_id=%s stage=llm_start", voice_message_id
        )
        try:
            extraction = await retry_async(
                lambda: llm.extract_task(transcript)
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "voice_message_id=%s stage=llm_failed error=%s",
                voice_message_id,
                type(exc).__name__,
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            await _send_reply(max_client, bot_token, voice.chat_id, MSG_RETRY)
            return
        logger.info(
            "voice_message_id=%s stage=llm_done", voice_message_id
        )

        # 4. Создание задачи (идемпотентно через UNIQUE voice_message_id)
        task = Task(
            user_id=voice.user_id,
            voice_message_id=voice_message_id,
            title=extraction.title,
            description=extraction.description,
            due_at=extraction.due_at,
            assignee=extraction.assignee,
            source=TaskSource.voice,
            status=TaskStatus.open,
        )
        session.add(task)
        try:
            await session.commit()
            await session.refresh(task)
        except IntegrityError:
            await session.rollback()
            logger.warning(
                "voice_message_id=%s concurrent duplicate task",
                voice_message_id,
            )
            return

        # 5. Ответ в MAX
        if extraction.title == NOT_RECOGNIZED_TITLE:
            reply = MSG_NOT_RECOGNIZED
        else:
            due = extraction.due_at.isoformat() if extraction.due_at else "не указан"
            reply = f"Задача создана: {extraction.title}, срок: {due}"
        await _send_reply(max_client, bot_token, voice.chat_id, reply)
        logger.info(
            "voice_message_id=%s task_id=%s stage=reply_sent",
            voice_message_id,
            task.id,
        )

        # 6. Статус в Redis
        await _set_voice_status(
            redis, voice.max_message_id, "done", task_id=task.id
        )

        # 7. WebSocket-событие через Redis Pub/Sub (ws:events)
        try:
            if redis is not None:
                payload = build_event(
                    voice.user_id,
                    "task_created",
                    {
                        "id": task.id,
                        "user_id": task.user_id,
                        "title": task.title,
                        "status": task.status.value,
                        "source": task.source.value,
                        "due_at": (
                            task.due_at.isoformat() if task.due_at else None
                        ),
                        "created_at": task.created_at.isoformat(),
                    },
                )
                await redis.publish(WS_CHANNEL, payload)
            else:
                logger.warning("WS publish skipped: redis unavailable")
        except Exception as exc:  # noqa: BLE001
            logger.warning("WS publish failed: %s", type(exc).__name__)


async def startup(ctx: dict[str, Any]) -> None:
    setup_logging()
    engine = create_async_engine(settings.db_url)
    ctx["engine"] = engine
    ctx["session_factory"] = async_sessionmaker(engine, expire_on_commit=False)
    ctx["http_client"] = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=5.0, read=30.0, write=30.0, pool=5.0)
    )
    ctx["max_client"] = MaxClient(http_client=ctx["http_client"])
    ctx["llm_client"] = GigaChatClient(http_client=ctx["http_client"])
    ctx["stt_provider"] = get_stt_provider(http_client=ctx["http_client"])
    try:
        ctx["redis"] = Redis.from_url(settings.redis_url, decode_responses=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Redis unavailable in worker: %s", type(exc).__name__)
        ctx["redis"] = None


async def shutdown(ctx: dict[str, Any]) -> None:
    redis = ctx.get("redis")
    if redis is not None:
        await redis.aclose()
    http_client = ctx.get("http_client")
    if http_client is not None:
        await http_client.aclose()
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()


class WorkerSettings:
    functions: list = [process_voice]  # noqa: RUF012
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
