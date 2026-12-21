from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from auth import hash_password, verify_password
from users_app import repository
from users_app.models import User
from users_app.schemas import PASSWORD_MAX_BYTES


class EmailAlreadyExistsError(Exception):
    pass


class PasswordTooLongError(Exception):
    """Пароль длиннее предела bcrypt — не хешируем, а отвечаем 4xx."""


async def register(session: AsyncSession, email: str, password: str) -> User:
    if await repository.get_by_email(session, email) is not None:
        raise EmailAlreadyExistsError(email)
    try:
        return await repository.create_user(session, email, hash_password(password))
    except IntegrityError as exc:
        await session.rollback()
        raise EmailAlreadyExistsError(email) from exc


async def authenticate(session: AsyncSession, email: str, password: str) -> User | None:
    # bcrypt на пароле длиннее 72 байт бросает ValueError —
    # проверяем до похода в БД, чтобы логин давал 401, а не 500.
    if len(password.encode("utf-8")) > PASSWORD_MAX_BYTES:
        raise PasswordTooLongError()
    user = await repository.get_by_email(session, email.strip().lower())
    if user is None:
        # Фиктивная сверка: иначе время ответа выдаёт, существует ли email.
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, user.hashed_password):
        return None
    return user


# Хеши одинаковой длины для фиктивной сверки при отсутствии пользователя.
_DUMMY_HASH = hash_password("dummy-password-for-timing")
