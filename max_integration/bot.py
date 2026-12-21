"""Общий MAX-бот портала: регистрация, вход и удаление аккаунта в чате.

Один бот на всё приложение (MAX_BOT_TOKEN / MAX_WEBHOOK_SECRET). Аккаунт
портала привязан к MAX user_id (один MAX-пользователь = один аккаунт):
пользователь пишет /start — бот создаёт аккаунт, присылает логин, пароль
и кнопку-ссылку, которая сразу входит в аккаунт на портале. В меню бота
(PATCH /me/commands) есть /portal, /tasks, /about, /stimul, /advice,
/reset_password, /delete.
"""

import hmac
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from auth import create_portal_link_token
from config import settings
from database import get_async_session
from max_integration import accounts
from max_integration.client import (
    GLOBAL_WEBHOOK_UPDATE_TYPES,
    MaxAPIError,
    MaxClient,
    get_max_client,
)
from max_integration.webhook import handle_message_created
from services.llm import LLMClient, get_llm_client
from services.motivation import generate_advice, generate_stimul
from tasks_app import repository as tasks_repository
from users_app import repository
from users_app.models import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# Меню команд бота (PATCH /me/commands). Лимит MAX — 32 команды,
# name 1..64, description 1..128.
BOT_COMMANDS = [
    {"name": "start", "description": "Создать аккаунт и открыть портал"},
    {"name": "portal", "description": "Перейти на портал"},
    {"name": "tasks", "description": "Актуальные задачи списком"},
    {"name": "about", "description": "О проекте и его возможностях"},
    {"name": "stimul", "description": "Дать пинка: разбор задач и финансов"},
    {"name": "advice", "description": "Дать совет: разбор планов и финансов"},
    {"name": "reset_password", "description": "Сбросить пароль"},
    {"name": "delete", "description": "Удалить аккаунт"},
    {"name": "help", "description": "Что умеет бот"},
]

HELP_TEXT = (
    "Что я умею:\n"
    "• Пришлите голосовое, текст, фото или документ — я создам задачу "
    "или учту финансовую операцию на портале.\n"
    "• /portal — открыть портал (вход по ссылке, без пароля).\n"
    "• /tasks — список актуальных задач.\n"
    "• /about — о проекте и его возможностях.\n"
    "• /stimul — дать пинка: разбор задач и финансов.\n"
    "• /advice — дать совет: разбор планов и финансов от коуча.\n"
    "• /reset_password — новый пароль.\n"
    "• /delete — удалить аккаунт и все данные."
)

ABOUT_TEXT = (
    "«Слово в дело» — голосовой помощник, который превращает сказанное "
    "в дела и порядок в финансах.\n\n"
    "Задачи. Пришлите голосовое, текст, фото или документ — бот выделит "
    "суть, срок и исполнителя, создаст задачу и пришлёт подтверждение. "
    "На портале задачи можно редактировать, отмечать выполненными и "
    "следить за сроками.\n\n"
    "Финансы. Отправьте чек или выписку прямо из приложения банка — "
    "фото, PDF или текстом. Бот распознает, где приход, где расход, "
    "а где перевод, как внимательный банковский работник: сумма, "
    "категория, контрагент, способ оплаты и дата. Можно просто написать "
    "или сказать голосом: «Потратил 3500 на материалы». На портале — "
    "доходы, расходы, баланс и фильтры.\n\n"
    "Другие шаблоны. Для работы доступны CRM-активность (звонок, "
    "встреча, следующий шаг), отчёт с объекта и передача смены. "
    "Шаблон переключается в настройках портала.\n\n"
    "Портал: /portal — вход по ссылке, /tasks — актуальные задачи, "
    "/stimul — получить пинка, /advice — совет коуча, /help — справка."
)

EMPTY_TASKS_TEXT = (
    "Актуальных задач нет. Пришлите голосовое, текст, фото или документ — "
    "я создам задачу."
)

NEED_START_TEXT = "Сначала напишите /start — я создам аккаунт портала."
DELETE_CONFIRM_TEXT = (
    "Удалить аккаунт и все задачи? Это необратимо.\nНажмите «Да, удалить» или «Отмена»."
)
DELETE_DONE_TEXT = "Аккаунт и все данные удалены. Напишите /start, чтобы создать новый."
DELETE_CANCEL_TEXT = "Отмена. Аккаунт сохранён."


def build_portal_link(user_id: int) -> str:
    """Ссылка-вход на портал (JWT с purpose=portal_link)."""
    token = create_portal_link_token(user_id, settings.portal_link_expire_minutes)
    base = settings.max_webhook_base_url.rstrip("/")
    return f"{base}/portal/enter?token={token}"


def main_menu(portal_url: str | None = None) -> list[list[dict]]:
    """Полное меню бота, показывается в ответ на /start.

    В MAX нет постоянной reply-клавиатуры — кнопки живут только под
    сообщением. Меню прикрепляется к /start; в остальных ответах бота
    кнопок нет, чтобы чат не превращался в ленту меню.
    """
    if portal_url:
        portal_button = {
            "type": "link",
            "text": "Открыть портал",
            "url": portal_url,
        }
    else:
        portal_button = {
            "type": "callback",
            "text": "Открыть портал",
            "payload": "portal",
        }
    return [
        [portal_button, {"type": "callback", "text": "Задачи", "payload": "tasks"}],
        [
            {
                "type": "callback",
                "text": "Сбросить пароль",
                "payload": "reset_password",
            },
            {
                "type": "callback",
                "text": "Удалить аккаунт",
                "payload": "delete",
            },
        ],
        [
            {"type": "callback", "text": "Дать пинка", "payload": "stimul"},
            {"type": "callback", "text": "Дать совет", "payload": "advice"},
        ],
        [
            {"type": "callback", "text": "О проекте", "payload": "about"},
            {"type": "callback", "text": "Помощь", "payload": "help"},
        ],
    ]


def _portal_button_buttons(portal_url: str) -> list[list[dict]]:
    """Одна кнопка-ссылка «Открыть портал» (для /portal и /account)."""
    return [
        [
            {
                "type": "link",
                "text": "Открыть портал",
                "url": portal_url,
            }
        ]
    ]


def _delete_confirm_buttons() -> list[list[dict]]:
    return [
        [{"type": "callback", "text": "Да, удалить", "payload": "delete_confirm"}],
        [{"type": "callback", "text": "Отмена", "payload": "delete_cancel"}],
    ]


def _welcome_new(login: str, password: str) -> str:
    return (
        "Аккаунт создан!\n\n"
        f"Логин: {login}\n"
        f"Пароль: {password}\n\n"
        "Кнопка «Открыть портал» сразу войдёт в ваш аккаунт. "
        "Логин и пароль пригодятся для входа с другого устройства."
    )


def _welcome_existing(login: str) -> str:
    return (
        "Вы уже зарегистрированы.\n"
        f"Логин: {login}\n\n"
        "Пришлите голосовое, текст, фото или документ — я создам задачу. "
        "Если пароль не сохранили — нажмите «Сбросить пароль»."
    )


def _account_text(login: str) -> str:
    days = max(settings.portal_link_expire_minutes // 1440, 1)
    return (
        f"Логин: {login}\n"
        f"Кнопка ниже — вход на портал без пароля (ссылка действует {days} дн.).\n"
        "Пароль в чате повторно не показывается; если забыли — "
        "/reset_password."
    )


def _reset_password_text(password: str) -> str:
    return (
        f"Новый пароль: {password}\nЛогин прежний. Старый пароль больше не действует."
    )


def _chat_id_str(value: object) -> str | None:
    if value is None:
        return None
    return str(value)


def _parse_command(text: str | None) -> str | None:
    if not text:
        return None
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None
    command = stripped.split(maxsplit=1)[0].lower()
    # В MAX команда может прийти как /start@botname.
    return command.split("@", 1)[0]


async def verify_global_secret(
    x_max_bot_api_secret: Annotated[
        str | None,
        Header(alias="X-Max-Bot-Api-Secret"),
    ] = None,
) -> None:
    if not settings.max_bot_token or not settings.max_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Global MAX bot is not configured",
        )
    if not x_max_bot_api_secret:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing webhook secret",
        )
    try:
        valid = hmac.compare_digest(
            x_max_bot_api_secret.encode("utf-8"),
            settings.max_webhook_secret.encode("utf-8"),
        )
    except UnicodeError:
        valid = False
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid webhook secret",
        )


async def _send(
    max_client: MaxClient,
    chat_id: str | None,
    text: str,
    buttons: list[list[dict]] | None = None,
) -> None:
    if chat_id is None:
        return
    try:
        if buttons:
            await max_client.send_message(
                settings.max_bot_token,
                chat_id,
                text,
                buttons=buttons,
            )
        else:
            await max_client.send_message(
                settings.max_bot_token,
                chat_id,
                text,
            )
    except MaxAPIError as exc:
        # Не роняем webhook: иначе MAX будет ретраить и дублировать
        # события. Ошибка видна в логах, пользователь может повторить
        # команду.
        logger.warning("bot stage=send_error error=%s", type(exc).__name__)


async def _answer_callback(
    max_client: MaxClient,
    callback_id: str | None,
    notification: str | None = None,
) -> None:
    if not callback_id:
        return
    try:
        await max_client.answer_callback(
            settings.max_bot_token, callback_id, notification
        )
    except MaxAPIError as exc:
        logger.warning("bot stage=answer_callback_error error=%s", type(exc).__name__)


async def _send_start(
    session: AsyncSession,
    max_client: MaxClient,
    max_user_id: str,
    chat_id: str | None,
    display_name: str | None = None,
) -> None:
    user, password = await accounts.ensure_account(
        session, max_user_id, chat_id, display_name
    )
    text = (
        _welcome_new(user.email, password)
        if password is not None
        else _welcome_existing(user.email)
    )
    await _send(
        max_client,
        chat_id,
        text,
        buttons=main_menu(build_portal_link(user.id)),
    )


async def _send_portal(
    max_client: MaxClient,
    user: User,
    chat_id: str | None,
) -> None:
    link = build_portal_link(user.id)
    await _send(
        max_client,
        chat_id,
        "Открыть портал:",
        buttons=_portal_button_buttons(link),
    )


async def _send_stimul(
    session: AsyncSession,
    max_client: MaxClient,
    user: User,
    chat_id: str | None,
    llm: LLMClient | None = None,
) -> None:
    text = await generate_stimul(session, user, llm)
    await _send(max_client, chat_id, text)


async def _send_advice(
    session: AsyncSession,
    max_client: MaxClient,
    user: User,
    chat_id: str | None,
    llm: LLMClient | None = None,
) -> None:
    text = await generate_advice(session, user, llm)
    await _send(max_client, chat_id, text)


def _format_tasks_text(tasks: list) -> str:
    """Список актуальных задач: дата, время, задача и описание в строчку."""
    if not tasks:
        return EMPTY_TASKS_TEXT
    lines = [
        f"Актуальные задачи ({len(tasks)}):",
        "",
    ]
    for task in tasks:
        when = task.due_at.strftime("%d.%m.%Y %H:%M") if task.due_at else "без срока"
        line = f"• {when} — {task.title}"
        description = (task.description or "").strip().replace("\n", " ")
        if description:
            if len(description) > 120:
                description = description[:119].rstrip() + "…"
            line += f": {description}"
        lines.append(line)
    return "\n".join(lines)


async def _send_tasks(
    session: AsyncSession,
    max_client: MaxClient,
    user: User,
    chat_id: str | None,
) -> None:
    tasks = await tasks_repository.list_open_tasks_for_bot(session, user.id)
    await _send(max_client, chat_id, _format_tasks_text(tasks))


async def _handle_command(
    session: AsyncSession,
    max_client: MaxClient,
    command: str,
    max_user_id: str,
    chat_id: str | None,
    display_name: str | None = None,
    llm: LLMClient | None = None,
) -> None:
    if command == "/start":
        await _send_start(session, max_client, max_user_id, chat_id, display_name)
        return

    user = await repository.get_by_max_user_id(session, max_user_id)
    if command == "/help":
        await _send(max_client, chat_id, HELP_TEXT)
        return
    if command == "/about":
        await _send(max_client, chat_id, ABOUT_TEXT)
        return
    if user is None:
        await _send(max_client, chat_id, NEED_START_TEXT)
        return
    await accounts.touch_chat_id(session, user, chat_id, display_name)

    if command == "/portal":
        await _send_portal(max_client, user, chat_id)
    elif command == "/tasks":
        await _send_tasks(session, max_client, user, chat_id)
    elif command == "/stimul":
        await _send_stimul(session, max_client, user, chat_id, llm)
    elif command == "/advice":
        await _send_advice(session, max_client, user, chat_id, llm)
    elif command == "/account":
        link = build_portal_link(user.id)
        await _send(
            max_client,
            chat_id,
            _account_text(user.email),
            buttons=_portal_button_buttons(link),
        )
    elif command == "/reset_password":
        password = await accounts.reset_password(session, user)
        await _send(max_client, chat_id, _reset_password_text(password))
    elif command == "/delete":
        await _send(
            max_client,
            chat_id,
            DELETE_CONFIRM_TEXT,
            buttons=_delete_confirm_buttons(),
        )
    elif command == "/delete_confirm":
        await accounts.delete_account(session, user)
        await _send(max_client, chat_id, DELETE_DONE_TEXT)
    else:
        await _send(max_client, chat_id, "Неизвестная команда. Напишите /help.")


async def _handle_message(
    request: Request,
    session: AsyncSession,
    max_client: MaxClient,
    payload: dict,
    llm: LLMClient | None = None,
) -> None:
    message = payload.get("message") or {}
    recipient = message.get("recipient") or {}
    chat_type = recipient.get("chat_type")
    if chat_type is not None and chat_type != "dialog":
        logger.info("bot stage=ignored reason=chat_type chat_type=%s", chat_type)
        return

    sender = message.get("sender") or {}
    if sender.get("is_bot"):
        return
    raw_user_id = sender.get("user_id")
    if raw_user_id is None:
        return
    max_user_id = str(raw_user_id)
    chat_id = _chat_id_str(recipient.get("chat_id") or raw_user_id)
    display_name = accounts.display_name_from_max(sender)

    body = message.get("body") or {}
    command = _parse_command(body.get("text"))
    if command is not None:
        await _handle_command(
            session,
            max_client,
            command,
            max_user_id,
            chat_id,
            display_name,
            llm,
        )
        return

    user = await repository.get_by_max_user_id(session, max_user_id)
    if user is None:
        await _send(max_client, chat_id, NEED_START_TEXT)
        return
    await accounts.touch_chat_id(session, user, chat_id, display_name)
    await handle_message_created(request, session, user.id, payload)


async def _handle_callback(
    session: AsyncSession,
    max_client: MaxClient,
    payload: dict,
    llm: LLMClient | None = None,
) -> None:
    callback = payload.get("callback") or {}
    callback_id = callback.get("callback_id")
    callback_payload = str(callback.get("payload") or "")
    callback_user = callback.get("user") or {}
    raw_user_id = callback_user.get("user_id")
    if raw_user_id is None:
        await _answer_callback(max_client, callback_id)
        return

    message = payload.get("message") or {}
    recipient = message.get("recipient") or {}
    chat_id = _chat_id_str(recipient.get("chat_id") or raw_user_id)
    max_user_id = str(raw_user_id)
    display_name = accounts.display_name_from_max(callback_user)

    await _answer_callback(max_client, callback_id, "Готово")

    user = await repository.get_by_max_user_id(session, max_user_id)
    if user is None:
        await _send(max_client, chat_id, NEED_START_TEXT)
        return
    await accounts.touch_chat_id(session, user, chat_id, display_name)

    if callback_payload == "delete":
        await _send(
            max_client,
            chat_id,
            DELETE_CONFIRM_TEXT,
            buttons=_delete_confirm_buttons(),
        )
    elif callback_payload == "delete_confirm":
        await accounts.delete_account(session, user)
        await _send(max_client, chat_id, DELETE_DONE_TEXT)
    elif callback_payload == "delete_cancel":
        await _send(max_client, chat_id, DELETE_CANCEL_TEXT)
    elif callback_payload == "account":
        link = build_portal_link(user.id)
        await _send(
            max_client,
            chat_id,
            _account_text(user.email),
            buttons=_portal_button_buttons(link),
        )
    elif callback_payload == "portal":
        await _send_portal(max_client, user, chat_id)
    elif callback_payload == "tasks":
        await _send_tasks(session, max_client, user, chat_id)
    elif callback_payload == "about":
        await _send(max_client, chat_id, ABOUT_TEXT)
    elif callback_payload == "stimul":
        await _send_stimul(session, max_client, user, chat_id, llm)
    elif callback_payload == "advice":
        await _send_advice(session, max_client, user, chat_id, llm)
    elif callback_payload == "reset_password":
        password = await accounts.reset_password(session, user)
        await _send(max_client, chat_id, _reset_password_text(password))
    else:
        await _send(max_client, chat_id, HELP_TEXT)


@router.post("/max")
async def global_max_webhook(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_async_session)],
    max_client: Annotated[MaxClient, Depends(get_max_client)],
    llm: Annotated[LLMClient, Depends(get_llm_client)],
    _: Annotated[None, Depends(verify_global_secret)],
) -> dict[str, bool]:
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON"
        )

    update_type = payload.get("update_type")
    logger.info("bot stage=received update_type=%s", update_type)

    if update_type == "bot_started":
        user = payload.get("user") or {}
        raw_user_id = user.get("user_id")
        if raw_user_id is None:
            return {"ok": True}
        chat_id = _chat_id_str(payload.get("chat_id") or raw_user_id)
        display_name = accounts.display_name_from_max(user)
        await _send_start(
            session,
            max_client,
            str(raw_user_id),
            chat_id,
            display_name,
        )
        return {"ok": True}

    if update_type == "message_callback":
        await _handle_callback(session, max_client, payload, llm)
        return {"ok": True}

    if update_type == "message_created":
        await _handle_message(request, session, max_client, payload, llm)
        return {"ok": True}

    logger.info("bot stage=ignored reason=update_type update_type=%s", update_type)
    return {"ok": True}


async def setup_global_bot(max_client: MaxClient) -> None:
    """Регистрирует webhook и меню команд при старте приложения."""
    if not settings.max_bot_token:
        logger.info("MAX_BOT_TOKEN не задан: общий бот выключен")
        return
    if not settings.max_webhook_secret:
        logger.warning(
            "MAX_WEBHOOK_SECRET не задан: webhook общего бота не "
            "зарегистрирован, бот не будет получать сообщения"
        )
    else:
        base = settings.max_webhook_base_url.rstrip("/")
        if "your-domain.example" in base:
            logger.warning(
                "MAX_WEBHOOK_BASE_URL не настроен: webhook общего бота "
                "не зарегистрирован (сейчас %s)",
                base,
            )
        else:
            webhook_url = f"{base}/webhooks/max"
            try:
                await max_client.set_webhook(
                    settings.max_bot_token,
                    webhook_url,
                    settings.max_webhook_secret,
                    update_types=GLOBAL_WEBHOOK_UPDATE_TYPES,
                )
                logger.info("Webhook общего бота зарегистрирован: %s", webhook_url)
            except MaxAPIError as exc:
                logger.warning(
                    "Не удалось зарегистрировать webhook общего бота: %s", exc
                )
    try:
        await max_client.set_commands(settings.max_bot_token, BOT_COMMANDS)
        logger.info("Меню команд общего бота установлено")
    except MaxAPIError as exc:
        logger.warning("Не удалось установить меню команд бота: %s", exc)
