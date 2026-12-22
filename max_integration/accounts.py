"""Аккаунты портала, создаваемые из общего MAX-бота.

Один MAX-пользователь (max_user_id) = один аккаунт портала. Логин и
пароль генерируются при первом /start и показываются пользователю один
раз; пароль хранится только в виде bcrypt-хеша, поэтому повторно его
показать нельзя — для этого есть reset_password.
"""

import secrets

from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from auth import hash_password
from kanban_app.models import KanbanCard
from max_integration.models import VoiceMessage
from settings_app.models import MaxBot
from tasks_app.models import Task
from users_app import repository
from users_app.models import User

# Без похожих символов (l/I/1, o/O/0) — чтобы логин/пароль было легко
# перепечатать из чата.
_PASSWORD_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_PASSWORD_LENGTH = 12


def generate_password() -> str:
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(_PASSWORD_LENGTH))


def display_name_from_max(user: dict | None) -> str | None:
    """Имя пользователя из объекта MAX (first_name + last_name / username)."""
    if not isinstance(user, dict):
        return None
    first = str(user.get("first_name") or "").strip()
    last = str(user.get("last_name") or "").strip()
    name = " ".join(part for part in (first, last) if part)
    if not name:
        name = str(user.get("name") or user.get("username") or "").strip()
    name = name[:255].strip()
    return name or None


async def _unique_login(session: AsyncSession, max_user_id: str) -> str:
    base = f"max{max_user_id}"
    if await repository.get_by_email(session, base) is None:
        return base
    for suffix in range(1, 1000):
        candidate = f"{base}_{suffix}"
        if await repository.get_by_email(session, candidate) is None:
            return candidate
    raise RuntimeError("Could not generate unique login")


async def ensure_account(
    session: AsyncSession,
    max_user_id: str,
    chat_id: str | None,
    display_name: str | None = None,
) -> tuple[User, str | None]:
    """Возвращает (user, password).

    password — только при создании нового аккаунта; для существующего
    пользователя возвращается None.
    """
    max_user_id = str(max_user_id)
    user = await repository.get_by_max_user_id(session, max_user_id)
    if user is not None:
        await touch_chat_id(session, user, chat_id, display_name)
        return user, None

    login = await _unique_login(session, max_user_id)
    password = generate_password()
    user = User(
        email=login,
        hashed_password=hash_password(password),
        display_name=display_name,
        max_user_id=max_user_id,
        max_chat_id=chat_id,
    )
    session.add(user)
    try:
        await session.commit()
        await session.refresh(user)
    except IntegrityError:
        # Параллельные /start для одного MAX-пользователя: второй
        # запрос подхватывает уже созданный аккаунт.
        await session.rollback()
        user = await repository.get_by_max_user_id(session, max_user_id)
        if user is None:
            raise
        await touch_chat_id(session, user, chat_id, display_name)
        return user, None
    return user, password


async def touch_chat_id(
    session: AsyncSession,
    user: User,
    chat_id: str | None,
    display_name: str | None = None,
) -> None:
    changed = False
    if chat_id is not None:
        chat_id = str(chat_id)
        if user.max_chat_id != chat_id:
            user.max_chat_id = chat_id
            changed = True
    if display_name and user.display_name != display_name:
        user.display_name = display_name
        changed = True
    if changed:
        await session.commit()
        await session.refresh(user)


async def reset_password(session: AsyncSession, user: User) -> str:
    password = generate_password()
    user.hashed_password = hash_password(password)
    await session.commit()
    await session.refresh(user)
    return password


async def delete_account(session: AsyncSession, user: User) -> None:
    """Полное удаление аккаунта и всех его данных.

    Порядок важен из-за FK: tasks.voice_message_id → voice_messages.id.
    """
    await session.execute(delete(Task).where(Task.user_id == user.id))
    await session.execute(delete(KanbanCard).where(KanbanCard.user_id == user.id))
    await session.execute(delete(VoiceMessage).where(VoiceMessage.user_id == user.id))
    await session.execute(delete(MaxBot).where(MaxBot.user_id == user.id))
    await session.execute(delete(User).where(User.id == user.id))
    await session.commit()
