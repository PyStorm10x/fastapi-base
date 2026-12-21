from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from auth import decode_token
from database import get_async_session
from users_app import repository
from users_app.models import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

_credentials_exception = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


async def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> User:
    payload = decode_token(token)
    if payload is None:
        raise _credentials_exception
    # Ссылка-вход из бота (purpose=portal_link) не должна работать как
    # access_token для API: её меняет на обычный токен только /portal/enter.
    if payload.get("purpose") is not None:
        raise _credentials_exception
    subject = payload.get("sub")
    if subject is None:
        raise _credentials_exception
    try:
        user_id = int(subject)
    except (TypeError, ValueError) as exc:
        raise _credentials_exception from exc
    user = await repository.get_by_id(session, user_id)
    if user is None:
        raise _credentials_exception
    return user
