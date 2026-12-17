from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from auth import hash_password, verify_password
from users_app import repository
from users_app.models import User


class EmailAlreadyExistsError(Exception):
    pass


async def register(session: AsyncSession, email: str, password: str) -> User:
    if await repository.get_by_email(session, email) is not None:
        raise EmailAlreadyExistsError(email)
    try:
        return await repository.create_user(
            session, email, hash_password(password)
        )
    except IntegrityError as exc:
        await session.rollback()
        raise EmailAlreadyExistsError(email) from exc


async def authenticate(
    session: AsyncSession, email: str, password: str
) -> User | None:
    user = await repository.get_by_email(session, email)
    if user is None:
        return None
    if not verify_password(password, user.hashed_password):
        return None
    return user
