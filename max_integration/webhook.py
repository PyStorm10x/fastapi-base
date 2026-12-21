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
MAX_DOCUMENT_SIZE_BYTES = 20 * 1024 * 1024
MAX_TEXT_LENGTH = 4096
MAX_MID_LEN = 128  # voice_messages.max_message_id

# Поддерживаемые расширения документов. .xls принимается на webhook,
# но отклоняется воркером (MSG_XLS_UNSUPPORTED).
SUPPORTED_DOCUMENT_EXTENSIONS = frozenset({"pdf", "docx", "txt", "csv", "xlsx", "xls"})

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
    # compare_digest со str требует ASCII; заголовок с UTF-8 байтами
    # иначе дал бы TypeError → 500 вместо 403.
    try:
        if not hmac.compare_digest(
            x_max_bot_api_secret.encode("utf-8"),
            expected.encode("utf-8"),
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid secret",
            )
    except UnicodeError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Invalid secret"
        ) from None
    return bot


def _extract_media(
    body: dict[str, Any],
) -> dict[str, Any] | None:
    """Возвращает первое поддерживаемое вложение.

    Приоритет при нескольких вложениях: audio/voice > image >
    document (text обрабатывается отдельно и уступает вложению).
    """
    attachments = body.get("attachments") or []
    by_kind: dict[str, dict[str, Any]] = {}
    for attachment in attachments:
        kind = attachment.get("type")
        if kind in ("audio", "voice"):
            by_kind.setdefault("voice", attachment)
        elif kind in ("image", "photo"):
            by_kind.setdefault("image", attachment)
        elif kind in ("document", "file"):
            by_kind.setdefault("document", attachment)
    for kind in ("voice", "image", "document"):
        if kind in by_kind:
            return by_kind[kind]
    return None


def _extract_document_filename(
    attachment: dict[str, Any],
    payload: dict[str, Any],
) -> str | None:
    """Имя файла документа.

    В актуальном MAX FileAttachment.filename лежит на уровне вложения
    (рядом с payload), а не внутри payload. Payload оставлен как
    fallback для старых update и тестов.
    """
    for source in (attachment, payload):
        for key in ("filename", "name", "title"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _document_extension_unsupported(filename: str | None) -> bool:
    """Return True if filename is known and extension unsupported."""
    if not filename:
        return False
    dot = filename.rfind(".")
    if dot < 0:
        return True
    return filename[dot + 1 :].lower() not in (SUPPORTED_DOCUMENT_EXTENSIONS)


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
        logger.info("webhook user_id=%s stage=ignored reason=update_type", user_id)
        return {"ok": True}

    return await handle_message_created(request, session, user_id, payload)


async def handle_message_created(
    request: Request,
    session: AsyncSession,
    user_id: int,
    payload: dict,
) -> dict[str, bool]:
    """Общая обработка message_created (личный и общий бот).

    Пользователь портала уже определён вызывающей стороной (из URL или
    по MAX user_id), здесь только разбор вложения/текста, идемпотентность
    и постановка в ARQ.
    """
    message = payload.get("message") or {}
    body = message.get("body") or {}
    max_message_id = body.get("mid")
    if not max_message_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid update: missing message mid",
        )
    # Колонка String(128): обрезаем, иначе PostgreSQL вернёт DataError,
    # который не ловится как IntegrityError и даст 500 с бесконечным
    # ретраем со стороны MAX.
    max_message_id = str(max_message_id)[:MAX_MID_LEN]

    attachment = _extract_media(body)
    attachment_payload = (attachment or {}).get("payload") or {}

    # В MAX FileAttachment.size лежит на уровне вложения, в payload
    # его нет. Проверяем оба места (payload — fallback для старых
    # update). Если size не передан — лимит проверит воркер.
    file_size = (attachment or {}).get("size")
    if not isinstance(file_size, int):
        file_size = attachment_payload.get("size")
    if isinstance(file_size, int):
        size_limit = (
            MAX_DOCUMENT_SIZE_BYTES
            if attachment and attachment.get("type") in ("document", "file")
            else MAX_FILE_SIZE_BYTES
        )
        if file_size > size_limit:
            logger.warning(
                "webhook user_id=%s mid=%s stage=ignored reason=file_too_large",
                user_id,
                max_message_id,
            )
            return {"ok": True}

    if attachment is not None:
        message_type = {
            "audio": "voice",
            "voice": "voice",
            "image": "image",
            "photo": "image",
            "document": "document",
            "file": "document",
        }[attachment.get("type")]
        # file_id в нашей схеме = token вложения MAX (постоянный ID медиа).
        # Медиа скачивается по payload.url — это подписанная ссылка MAX.
        raw_url = attachment_payload.get("url")
        file_url = raw_url if isinstance(raw_url, str) and raw_url else None
        file_id = attachment_payload.get("token") or file_url
        if not file_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid update: missing attachment file id",
            )
        original_filename: str | None = None
        if message_type == "document":
            original_filename = _extract_document_filename(
                attachment, attachment_payload
            )
            if _document_extension_unsupported(original_filename):
                logger.info(
                    "webhook user_id=%s mid=%s stage=ignored "
                    "reason=unsupported_document",
                    user_id,
                    max_message_id,
                )
                return {"ok": True}
        text_content: str | None = None
    else:
        # Вложений нет — пробуем текст.
        raw_text = body.get("text")
        if raw_text is None:
            logger.info(
                "webhook user_id=%s mid=%s stage=ignored reason=no_supported_media",
                user_id,
                max_message_id,
            )
            return {"ok": True}
        text_content = str(raw_text)
        # Пустая/пробельная строка — ошибка валидации (400), чтобы
        # MAX не ретраил; отсутствующий текст — ignored (200).
        if not text_content.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid update: empty text",
            )
        if len(text_content) > MAX_TEXT_LENGTH:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid update: text too long",
            )
        message_type = "text"
        file_id = None
        file_url = None
        original_filename = None

    recipient = message.get("recipient") or {}
    sender = message.get("sender") or {}
    chat_id = recipient.get("chat_id")
    if chat_id is None:
        chat_id = sender.get("user_id")
    chat_id_str = str(chat_id) if chat_id is not None else None

    # Фильтр по user_id обязателен: mid уникален в рамках бота,
    # но не глобально — иначе пользователь B найдёт запись A.
    voice_message = await session.scalar(
        select(VoiceMessage).where(
            VoiceMessage.user_id == user_id,
            VoiceMessage.max_message_id == max_message_id,
        )
    )
    if voice_message is None:
        voice_message = VoiceMessage(
            user_id=user_id,
            max_message_id=max_message_id,
            message_type=message_type,
            file_id=str(file_id) if file_id is not None else None,
            file_url=file_url,
            text_content=text_content,
            original_filename=original_filename,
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
                    VoiceMessage.user_id == user_id,
                    VoiceMessage.max_message_id == max_message_id,
                )
            )
            if voice_message is None:
                # Конкурент удалил строку между конфликтом и повторным
                # select — иначе обращение к .id ниже дало бы AttributeError.
                logger.warning(
                    "webhook user_id=%s mid=%s stage=error voice_message_vanished",
                    user_id,
                    max_message_id,
                )
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Concurrent update",
                ) from None
    elif voice_message.chat_id is None and chat_id_str is not None:
        voice_message.chat_id = chat_id_str
        await session.commit()

    # Источник правды идемпотентности — tasks.voice_message_id (UNIQUE):
    # если задача уже есть, событие обработано и повторно не ставим.
    existing_task = await tasks_repository.get_by_voice_message_id(
        session, voice_message.id, user_id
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
    await arq_pool.enqueue_job("process_voice", voice_message.id, request_id)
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
