from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from max_integration.client import MaxClient
from services.crypto import encrypt
from services.extraction_templates import (
    DEFAULT_TEMPLATE,
    HIDDEN_TEMPLATE_NAMES,
    get_template,
    list_templates,
)
from services.motivation import (
    ADVICE_SYSTEM_PROMPT,
    DEFAULT_ADVICE_MAX_CHARS,
    DEFAULT_STIMUL_MAX_CHARS,
    STIMUL_SYSTEM_PROMPT,
)
from settings_app.models import MaxBot
from users_app.models import User


async def get_bot_settings(session: AsyncSession, user_id: int) -> MaxBot | None:
    result = await session.execute(select(MaxBot).where(MaxBot.user_id == user_id))
    return result.scalar_one_or_none()


async def save_bot_settings(
    session: AsyncSession,
    user_id: int,
    bot_token: str,
    webhook_secret: str,
    max_client: MaxClient,
    webhook_base_url: str,
) -> MaxBot:
    """Порядок: getMe → сохранение в БД → set_webhook.

    Локальная запись создаётся первой: если commit падает, в MAX ничего
    не зарегистрировано и состояние консистентно. Обратный порядок
    (webhook → commit) при сбое commit оставлял живой webhook без
    записи в БД, и пользователь не мог ни удалить бота, ни увидеть его.

    Если set_webhook упал уже после commit — бот помечается
    is_active=False, чтобы воркер не принимал от него события.
    """
    me = await max_client.get_me(bot_token)
    # Актуальный MAX GET /me возвращает user_id; id — fallback для
    # старых ответов и моков.
    raw_bot_id = me.get("user_id")
    if raw_bot_id is None:
        raw_bot_id = me.get("id")
    max_bot_id = str(raw_bot_id) if raw_bot_id is not None else None

    webhook_url = f"{webhook_base_url.rstrip('/')}/webhooks/max/{user_id}"

    existing = await get_bot_settings(session, user_id)
    if existing is None:
        bot = MaxBot(
            user_id=user_id,
            bot_token_encrypted=encrypt(bot_token),
            webhook_secret_encrypted=encrypt(webhook_secret),
            max_bot_id=max_bot_id,
            is_active=True,
        )
        session.add(bot)
    else:
        bot = existing
        bot.bot_token_encrypted = encrypt(bot_token)
        bot.webhook_secret_encrypted = encrypt(webhook_secret)
        bot.max_bot_id = max_bot_id
        bot.is_active = True

    await session.commit()
    await session.refresh(bot)

    try:
        await max_client.set_webhook(bot_token, webhook_url, webhook_secret)
    except Exception:
        bot.is_active = False
        await session.commit()
        raise
    return bot


async def get_extraction_template(session: AsyncSession, user_id: int) -> str:
    user = await session.get(User, user_id)
    return user.extraction_template if user is not None else DEFAULT_TEMPLATE


async def set_extraction_template(
    session: AsyncSession, user_id: int, template_name: str
) -> None:
    # Валидация по реестру: неизвестное имя → KeyError (422 в роутере).
    get_template(template_name)
    if template_name in HIDDEN_TEMPLATE_NAMES:
        raise ValueError(
            f"Template {template_name!r} is replaced by the combined template"
        )
    user = await session.get(User, user_id)
    if user is None:
        return
    user.extraction_template = template_name
    await session.commit()


def list_available_templates() -> list[dict]:
    return [
        template
        for template in list_templates()
        if template["name"] not in HIDDEN_TEMPLATE_NAMES
    ]


async def get_prompt_settings(session: AsyncSession, user_id: int) -> dict:
    user = await session.get(User, user_id)
    return {
        "stimul_prompt": ((user.stimul_prompt or "").strip() if user else "")
        or STIMUL_SYSTEM_PROMPT,
        "advice_prompt": ((user.advice_prompt or "").strip() if user else "")
        or ADVICE_SYSTEM_PROMPT,
        "stimul_default_prompt": STIMUL_SYSTEM_PROMPT,
        "advice_default_prompt": ADVICE_SYSTEM_PROMPT,
        "stimul_max_chars": (
            user.stimul_max_chars if user else DEFAULT_STIMUL_MAX_CHARS
        ),
        "advice_max_chars": (
            user.advice_max_chars if user else DEFAULT_ADVICE_MAX_CHARS
        ),
    }


async def set_prompt_settings(
    session: AsyncSession,
    user_id: int,
    *,
    stimul_prompt: str,
    advice_prompt: str,
    stimul_max_chars: int,
    advice_max_chars: int,
) -> None:
    user = await session.get(User, user_id)
    if user is None:
        return
    user.stimul_prompt = stimul_prompt
    user.advice_prompt = advice_prompt
    user.stimul_max_chars = stimul_max_chars
    user.advice_max_chars = advice_max_chars
    await session.commit()
