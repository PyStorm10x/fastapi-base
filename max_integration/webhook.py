import hmac
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_async_session
from max_integration.models import VoiceMessage
from services.crypto import decrypt
from services.voice_status import set_voice_status
from settings_app import services as settings_services
from settings_app.models import MaxBot
from tasks_app import repository as tasks_repository

logger = logging.getLogger(__name__)

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


async def verify_max_secret(
    user_id: int,
    session: Annotated[AsyncSession, Depends(get_async_session)],
    x_max_bot_api_secret: Annotated[
        str | None, Header(alias="X-Max-Bot-Api-Secret")
    ] = None,
) -> MaxBot:
    """Порядок проверок: 404 (нет бота) → 403 (неактивен) → 403 (секрет)."""
    bot = await settings_services.get_bot_settings(session, user_id)
    if bot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Bot not found"
        )
    if not bot.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Bot is inactive"
        )
    if not x_max_bot_api_secret:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Missing secret"
        )
    try:
        expected = decrypt(bot.webhook_secret_encrypted)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Invalid secret"
        ) from exc
    if not hmac.compare_digest(x_max_bot_api_secret, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Invalid secret"
        )
    return bot


def _extract_audio(body: dict[str, Any]) -> dict[str, Any] | None:
    attachments = body.get("attachments") or []
    for attachment in attachments:
        if attachment.get("type") in ("audio", "voice"):
            return attachment
    return None


@router.post("/max/{user_id}")
async def max_webhook(
    user_id: int,
    request: Request,
    bot: Annotated[MaxBot, Depends(verify_max_secret)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> dict[str, bool]:
    try:
        payload = await request.json()
    except ValueError as exc:
        logger.warning("webhook user_id=%s stage=error invalid_json", user_id)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON"
        ) from exc

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON"
        )

    update_type = payload.get("update_type")
    logger.info(
        "webhook user_id=%s stage=received update_type=%s",
        user_id,
        update_type,
    )

    if update_type != "message_created":
        logger.info(
            "webhook user_id=%s stage=ignored reason=update_type", user_id
        )
        return {"ok": True}

    message = payload.get("message") or {}
    body = message.get("body") or {}
    max_message_id = body.get("mid")
    if not max_message_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid update: missing message mid",
        )

    audio = _extract_audio(body)
    if audio is None:
        logger.info(
            "webhook user_id=%s mid=%s stage=ignored reason=no_voice",
            user_id,
            max_message_id,
        )
        return {"ok": True}

    attachment_payload = audio.get("payload") or {}
    # В MAX API вложение audio содержит payload {url, token}, без size.
    # Если size всё же передан — проверяем лимит сразу; иначе лимит
    # проверит воркер этапа 5 при скачивании.
    file_size = attachment_payload.get("size")
    if isinstance(file_size, int) and file_size > MAX_FILE_SIZE_BYTES:
        logger.warning(
            "webhook user_id=%s mid=%s stage=ignored reason=file_too_large",
            user_id,
            max_message_id,
        )
        return {"ok": True}

    # file_id в нашей схеме = token вложения MAX (постоянный ID медиа).
    file_id = attachment_payload.get("token") or attachment_payload.get("url")
    if not file_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid update: missing audio file id",
        )

    recipient = message.get("recipient") or {}
    sender = message.get("sender") or {}
    chat_id = recipient.get("chat_id")
    if chat_id is None:
        chat_id = sender.get("user_id")
    chat_id_str = str(chat_id) if chat_id is not None else None

    voice_message = await session.scalar(
        select(VoiceMessage).where(
            VoiceMessage.max_message_id == max_message_id
        )
    )
    if voice_message is None:
        voice_message = VoiceMessage(
            user_id=user_id,
            max_message_id=max_message_id,
            file_id=str(file_id),
            chat_id=chat_id_str,
        )
        session.add(voice_message)
        try:
            await session.commit()
            await session.refresh(voice_message)
        except IntegrityError:
            # Кросс-диалектная идемпотентность: INSERT + rollback при
            # конфликте работает и на SQLite, и на PostgreSQL.
            await session.rollback()
            voice_message = await session.scalar(
                select(VoiceMessage).where(
                    VoiceMessage.max_message_id == max_message_id
                )
            )
    elif voice_message.chat_id is None and chat_id_str is not None:
        voice_message.chat_id = chat_id_str
        await session.commit()

    # Источник правды идемпотентности — tasks.voice_message_id (UNIQUE):
    # если задача уже есть, событие обработано и повторно не ставим.
    existing_task = await tasks_repository.get_by_voice_message_id(
        session, voice_message.id
    )
    if existing_task is not None:
        logger.info(
            "webhook user_id=%s mid=%s stage=ignored reason=duplicate",
            user_id,
            max_message_id,
        )
        return {"ok": True}

    arq_pool = getattr(request.app.state, "arq_pool", None)
    if arq_pool is None:
        logger.error(
            "webhook user_id=%s mid=%s stage=error arq_unavailable",
            user_id,
            max_message_id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Queue unavailable",
        )

    request_id = getattr(request.state, "request_id", None)
    await arq_pool.enqueue_job(
        "process_voice", voice_message.id, request_id
    )
    # Redis-статус — best-effort: при недоступном Redis всё равно enqueue.
    await set_voice_status(
        getattr(request.app.state, "redis", None),
        max_message_id,
        "processing",
    )
    logger.info(
        "webhook user_id=%s mid=%s stage=enqueued voice_message_id=%s",
        user_id,
        max_message_id,
        voice_message.id,
    )
    return {"ok": True}
