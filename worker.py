import logging
from datetime import datetime
from typing import Any

import httpx
from arq.connections import RedisSettings
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from config import settings
from max_integration.client import MaxClient, MaxFileTooLarge
from max_integration.events import WS_CHANNEL, build_event
from max_integration.models import VoiceMessage
from services.crypto import decrypt
from services.document import (
    DocumentProvider,
    DocumentUnavailable,
    get_document_provider,
)
from services.extraction_mapping import map_to_task_fields
from services.extraction_templates import (
    ExtractionTemplate,
    get_template,
)
from services.llm import (
    NOT_RECOGNIZED_TITLE,
    GigaChatClient,
    LLMClient,
)
from services.logging import request_id_var, setup_logging
from services.retry import retry_async
from services.stt import (
    STTProvider,
    STTTransientError,
    STTUnavailable,
    get_stt_provider,
)
from services.tls import build_ssl_context
from services.vision import (
    VisionProvider,
    VisionUnavailable,
    get_vision_provider,
)
from services.voice_status import set_voice_status
from settings_app import services as settings_services
from tasks_app import repository as tasks_repository
from tasks_app.models import Task, TaskSource, TaskStatus
from users_app.models import User

logger = logging.getLogger(__name__)

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_SIZE_BYTES = 20 * 1024 * 1024

# Длины колонок Task (tasks_app/models.py) — обрезаем перед записью.
_MAX_TITLE_LEN = 500
_MAX_ASSIGNEE_LEN = 255


async def _resolve_bot_token(session, user_id: int) -> str | None:
    """Токен бота для ответа пользователю.

    Аккаунты, созданные через общего MAX-бота (есть max_user_id),
    обслуживаются общим токеном MAX_BOT_TOKEN; остальные — личным
    ботом из max_bots (режим PUT /settings/max).
    """
    if settings.max_bot_token:
        max_user_id = await session.scalar(
            select(User.max_user_id).where(User.id == user_id)
        )
        if max_user_id is not None:
            return settings.max_bot_token
    bot = await settings_services.get_bot_settings(session, user_id)
    if bot is None or not bot.is_active:
        return None
    return decrypt(bot.bot_token_encrypted)


def _truncate(value: str | None, limit: int) -> str | None:
    """Обрезает строку до длины колонки.

    LLM может вернуть строку длиннее колонки. На PostgreSQL это
    DataError (не IntegrityError), который ARQ не перехватывает и
    перезапускает весь пайплайн с STT/LLM.
    """
    if value is None:
        return None
    return value[:limit]


MSG_RETRY = "Не смог обработать голосовое, попробуйте ещё раз"
MSG_NOT_RECOGNIZED = "Не смог распознать задачу, попробуйте переформулировать"
MSG_XLS_UNSUPPORTED = "XLS не поддерживается, пришлите файл в формате XLSX"
MSG_DUPLICATE_FILE = "Этот чек уже учтён — дубль не создаю."


async def _find_duplicate_task(
    session: Any,
    voice: VoiceMessage,
    *,
    by_file_id: str | None = None,
    by_transcript: str | None = None,
) -> int | None:
    """Ищет уже созданную задачу из такого же файла/чека этого пользователя."""
    conditions = [
        VoiceMessage.user_id == voice.user_id,
        VoiceMessage.id != voice.id,
    ]
    if by_file_id is not None:
        conditions.append(VoiceMessage.file_id == by_file_id)
    if by_transcript is not None:
        conditions.append(VoiceMessage.transcript == by_transcript)
    if by_file_id is None and by_transcript is None:
        return None
    result = await session.scalar(
        select(Task.id)
        .join(VoiceMessage, Task.voice_message_id == VoiceMessage.id)
        .where(*conditions)
        .limit(1)
    )
    return int(result) if result is not None else None


async def _set_voice_status(
    redis: Any, max_message_id: str, status: str, task_id: int | None = None
) -> None:
    await set_voice_status(redis, max_message_id, status, task_id)


async def _send_reply(
    max_client: MaxClient,
    bot_token: str,
    chat_id: str | None,
    text: str,
) -> None:
    """Ответ в чат MAX без кнопок: меню показывается только на /start."""
    if not chat_id:
        logger.warning("No chat_id for reply")
        return
    try:
        await max_client.send_message(bot_token, chat_id, text)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to send MAX reply: %s", type(exc).__name__)


def _format_due(value: datetime | None) -> str | None:
    """Человекочитаемая дата для чата: «11.12.2026 в 00:00»."""
    if value is None:
        return None
    return value.strftime("%d.%m.%Y в %H:%M")


def _build_reply(
    extraction: Any,
    template: ExtractionTemplate,
    fields: dict[str, Any],
) -> str:
    if template.name == "task":
        if extraction.title == NOT_RECOGNIZED_TITLE:
            return MSG_NOT_RECOGNIZED
        due = _format_due(extraction.due_at) or "не указан"
        return f"Задача создана: {extraction.title}, срок: {due}"
    if template.name == "task_finance":
        title = (getattr(extraction, "title", None) or "").strip()
        finance_title = fields.get("finance_title")
        if title == NOT_RECOGNIZED_TITLE or (not title and not finance_title):
            return MSG_NOT_RECOGNIZED
        parts: list[str] = []
        if title:
            due = _format_due(extraction.due_at) or "не указан"
            parts.append(f"Задача создана: {title}, срок: {due}")
        if finance_title:
            parts.append(finance_title)
        return "; ".join(parts) or MSG_NOT_RECOGNIZED
    if template.name == "crm_activity":
        reply = (
            f"CRM-активность сохранена: {extraction.company_name}"
            f" — {extraction.next_action}"
        )
        action_date = _format_due(extraction.next_action_date)
        if action_date:
            reply += f", срок: {action_date}"
        return reply
    if template.name == "field_report":
        return f"Отчёт сохранён: {fields['title']}"
    if template.name == "shift_handover":
        return f"Передача смены сохранена: {extraction.shift_status}"
    if template.name == "finance":
        # fields["title"] уже содержит finance-формулировку из ФАЗЫ 1:
        # «Расход: 3500 RUB» для одной операции или
        # «Финансы: N операций» для нескольких.
        return fields["title"]
    return f"Сохранено: {template.title_ru}"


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


async def _process_voice(ctx: dict[str, Any], voice_message_id: int) -> None:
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

        bot_token = await _resolve_bot_token(session, voice.user_id)
        if bot_token is None:
            logger.error(
                "voice_message_id=%s: bot not configured or inactive",
                voice_message_id,
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            return

        # Повторная отправка того же файла (чека) — не плодим дубль.
        if voice.file_id and voice.message_type in ("image", "document"):
            duplicate_task_id = await _find_duplicate_task(
                session,
                voice,
                by_file_id=voice.file_id,
            )
            if duplicate_task_id is not None:
                logger.info(
                    "voice_message_id=%s stage=duplicate_file task_id=%s",
                    voice_message_id,
                    duplicate_task_id,
                )
                await _set_voice_status(
                    redis,
                    voice.max_message_id,
                    "done",
                    task_id=duplicate_task_id,
                )
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_DUPLICATE_FILE,
                )
                return
        vision_provider: VisionProvider = ctx["vision_provider"]
        document_provider: DocumentProvider = ctx["document_provider"]

        # 1. Получить transcript в зависимости от message_type
        transcript: str
        if voice.message_type == "text":
            if not voice.text_content or not voice.text_content.strip():
                logger.error(
                    "voice_message_id=%s stage=text_empty",
                    voice_message_id,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
            transcript = voice.text_content
        elif voice.message_type == "image":
            try:
                file_bytes = await retry_async(
                    lambda: max_client.get_file(
                        bot_token, voice.file_url or voice.file_id, MAX_FILE_SIZE_BYTES
                    )
                )
            except MaxFileTooLarge:
                logger.warning(
                    "voice_message_id=%s stage=image_too_large",
                    voice_message_id,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "voice_message_id=%s stage=image_download_failed error=%s",
                    voice_message_id,
                    type(exc).__name__,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
            try:
                transcript = await retry_async(
                    lambda: vision_provider.extract_text(file_bytes, "image/jpeg")
                )
            except VisionUnavailable as exc:
                logger.error(
                    "voice_message_id=%s stage=vision_failed error=%s",
                    voice_message_id,
                    type(exc).__name__,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "voice_message_id=%s stage=vision_failed error=%s",
                    voice_message_id,
                    type(exc).__name__,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
        elif voice.message_type == "document":
            # XLS (старый формат) — осознанно не поддерживаем,
            # отдельное сообщение (без Task).
            filename_lower = (voice.original_filename or "").lower()
            if filename_lower.endswith(".xls"):
                logger.info(
                    "voice_message_id=%s stage=xls_unsupported",
                    voice_message_id,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_XLS_UNSUPPORTED,
                )
                return
            try:
                file_bytes = await retry_async(
                    lambda: max_client.get_file(
                        bot_token,
                        voice.file_url or voice.file_id,
                        MAX_DOCUMENT_SIZE_BYTES,
                    )
                )
            except MaxFileTooLarge:
                logger.warning(
                    "voice_message_id=%s stage=document_too_large",
                    voice_message_id,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "voice_message_id=%s stage=document_download_failed error=%s",
                    voice_message_id,
                    type(exc).__name__,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
            try:
                transcript = await retry_async(
                    lambda: document_provider.extract_text(
                        file_bytes,
                        voice.original_filename or "",
                        "application/octet-stream",
                    )
                )
            except DocumentUnavailable as exc:
                logger.error(
                    "voice_message_id=%s stage=document_failed error=%s",
                    voice_message_id,
                    type(exc).__name__,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "voice_message_id=%s stage=document_failed error=%s",
                    voice_message_id,
                    type(exc).__name__,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
        else:  # voice (default) — существующий flow, не меняем
            # 1. Скачивание аудио из MAX
            try:
                file_bytes = await retry_async(
                    lambda: max_client.get_file(
                        bot_token, voice.file_url or voice.file_id, MAX_FILE_SIZE_BYTES
                    )
                )
            except MaxFileTooLarge:
                logger.warning(
                    "voice_message_id=%s too large: >%s bytes",
                    voice_message_id,
                    MAX_FILE_SIZE_BYTES,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "voice_message_id=%s stage=download_failed error=%s",
                    voice_message_id,
                    type(exc).__name__,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return

            # 2. STT (fallback внутри провайдера)
            logger.info("voice_message_id=%s stage=stt_start", voice_message_id)
            try:
                transcript = await retry_async(
                    lambda: stt.transcribe(file_bytes, "audio/ogg")
                )
            except (STTUnavailable, STTTransientError) as exc:
                logger.error(
                    "voice_message_id=%s stage=stt_failed error=%s",
                    voice_message_id,
                    type(exc).__name__,
                )
                await _set_voice_status(redis, voice.max_message_id, "failed")
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_RETRY,
                )
                return
            logger.info(
                "voice_message_id=%s stage=stt_done transcript_len=%s",
                voice_message_id,
                len(transcript),
            )

        # Защита от провайдеров, вернувших пустоту вместо исключения
        if not transcript or not transcript.strip():
            logger.error(
                "voice_message_id=%s stage=transcript_empty",
                voice_message_id,
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            await _send_reply(
                max_client,
                bot_token,
                voice.chat_id,
                MSG_RETRY,
            )
            return

        # Транскрипт сохраняем до LLM, чтобы не потерять при падении LLM
        # (для text/image/document — тоже, для аудита).
        voice.transcript = transcript
        await session.commit()

        # Тот же чек, распознанный в другой раз (другой файл/токен) —
        # сравниваем текст и не создаём дубль.
        if voice.message_type in ("image", "document"):
            duplicate_task_id = await _find_duplicate_task(
                session,
                voice,
                by_transcript=transcript,
            )
            if duplicate_task_id is not None:
                logger.info(
                    "voice_message_id=%s stage=duplicate_transcript task_id=%s",
                    voice_message_id,
                    duplicate_task_id,
                )
                await _set_voice_status(
                    redis,
                    voice.max_message_id,
                    "done",
                    task_id=duplicate_task_id,
                )
                await _send_reply(
                    max_client,
                    bot_token,
                    voice.chat_id,
                    MSG_DUPLICATE_FILE,
                )
                return

        # 3. Выбор шаблона извлечения пользователя
        user = await session.get(User, voice.user_id)
        template_name = user.extraction_template if user else "task_finance"
        # Раздельные «task» и «finance» объединены в «task_finance»:
        # старые значения в БД (до миграции) обрабатываются так же.
        if template_name in ("task", "finance"):
            template_name = "task_finance"
        try:
            template = get_template(template_name)
        except KeyError as exc:
            logger.error(
                "voice_message_id=%s stage=template_failed error=%s",
                voice_message_id,
                type(exc).__name__,
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            await _send_reply(
                max_client,
                bot_token,
                voice.chat_id,
                MSG_RETRY,
            )
            return
        # Старые пользователи могли остаться на раздельных шаблонах —
        # объединённый «Задачи и финансы» поддерживает оба сценария.
        logger.info("voice_message_id=%s template=%s", voice_message_id, template.name)

        # 4. LLM с retry (только retryable)
        logger.info(
            "voice_message_id=%s stage=llm_start template=%s",
            voice_message_id,
            template.name,
        )
        try:
            extraction = await retry_async(lambda: llm.extract(transcript, template))
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "voice_message_id=%s stage=llm_failed error=%s",
                voice_message_id,
                type(exc).__name__,
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            await _send_reply(
                max_client,
                bot_token,
                voice.chat_id,
                MSG_RETRY,
            )
            return
        logger.info("voice_message_id=%s stage=llm_done", voice_message_id)

        # 5. Маппинг в базовые поля Task и создание задачи
        #    (идемпотентно через UNIQUE voice_message_id)
        fields = map_to_task_fields(extraction, template.name)
        # LLM может вернуть строку длиннее колонки: обрезаем заранее,
        # чтобы не полагаться на ошибку драйвера (DataError не ловится
        # как IntegrityError и ронял бы весь джоб с ретраями ARQ).
        task = Task(
            user_id=voice.user_id,
            voice_message_id=voice_message_id,
            title=_truncate(fields["title"], _MAX_TITLE_LEN),
            description=fields["description"],
            due_at=fields["due_at"],
            assignee=_truncate(fields["assignee"], _MAX_ASSIGNEE_LEN),
            template_type=fields.get("template_type", template.name),
            extracted_data=extraction.model_dump(mode="json"),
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
        except DataError:
            # Переполнение/несогласованность данных: не ретраить (ARQ
            # повторит весь пайплайн с STT/LLM), а ответить пользователю.
            await session.rollback()
            logger.error(
                "voice_message_id=%s stage=task_data_error",
                voice_message_id,
            )
            await _set_voice_status(redis, voice.max_message_id, "failed")
            await _send_reply(
                max_client,
                bot_token,
                voice.chat_id,
                MSG_RETRY,
            )
            return

        # 6. Ответ в MAX
        reply = _build_reply(extraction, template, fields)
        await _send_reply(
            max_client,
            bot_token,
            voice.chat_id,
            reply,
        )
        logger.info(
            "voice_message_id=%s task_id=%s stage=reply_sent",
            voice_message_id,
            task.id,
        )

        # 7. Статус в Redis
        await _set_voice_status(redis, voice.max_message_id, "done", task_id=task.id)

        # 8. WebSocket-событие через Redis Pub/Sub (ws:events)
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
                        "due_at": (task.due_at.isoformat() if task.due_at else None),
                        "created_at": task.created_at.isoformat(),
                        "template_type": task.template_type,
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
        timeout=httpx.Timeout(connect=5.0, read=30.0, write=30.0, pool=5.0),
        verify=build_ssl_context(),
    )
    ctx["max_client"] = MaxClient(http_client=ctx["http_client"])
    ctx["llm_client"] = GigaChatClient(http_client=ctx["http_client"])
    ctx["stt_provider"] = get_stt_provider(http_client=ctx["http_client"])
    ctx["vision_provider"] = get_vision_provider(http_client=ctx["http_client"])
    ctx["document_provider"] = get_document_provider(
        vision_provider=ctx["vision_provider"],
    )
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
    # Без явного max_tries ARQ повторяет джоб ~5 раз по умолчанию,
    # каждый раз заново гоняя STT/LLM (дорого). Внутренние ретраи
    # уже делает retry_async, поэтому уровень ARQ оставляем в 1 попытку.
    max_tries = 1
    # Пайплайн: скачивание + STT/Vision/Document + LLM + ответ.
    job_timeout = 300
