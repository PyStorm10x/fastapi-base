from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from max_integration.client import MaxClient
from services.crypto import encrypt
from services.extraction_templates import get_template, list_templates
from settings_app.models import MaxBot
from users_app.models import User


async def get_bot_settings(session: AsyncSession, user_id: int) -> MaxBot | None:
    result = await session.execute(
        select(MaxBot).where(MaxBot.user_id == user_id)
    )
    return result.scalar_one_or_none()


async def save_bot_settings(
    session: AsyncSession,
    user_id: int,
    bot_token: str,
    webhook_secret: str,
    max_client: MaxClient,
    webhook_base_url: str,
) -> MaxBot:
    """Порядок: getMe → set_webhook → сохранение в БД.

    Если валидация токена или регистрация webhook упали — исключение
    пробрасывается, запись в БД не создаётся/не изменяется.
    """
    me = await max_client.get_me(bot_token)
    max_bot_id = str(me["id"]) if me.get("id") is not None else None

    webhook_url = f"{webhook_base_url.rstrip('/')}/webhooks/max/{user_id}"
    await max_client.set_webhook(bot_token, webhook_url, webhook_secret)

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
    return bot


async def get_extraction_template(
    session: AsyncSession, user_id: int
) -> str:
    user = await session.get(User, user_id)
    return user.extraction_template if user is not None else "task"


async def set_extraction_template(
    session: AsyncSession, user_id: int, template_name: str
) -> None:
    # Валидация по реестру: неизвестное имя → KeyError (422 в роутере).
    get_template(template_name)
    user = await session.get(User, user_id)
    if user is None:
        return
    user.extraction_template = template_name
    await session.commit()


def list_available_templates() -> list[dict]:
    return list_templates()
