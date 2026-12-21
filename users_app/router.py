from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession

from auth import create_access_token, decode_portal_link_token
from config import settings
from database import get_async_session
from users_app import repository, services
from users_app.dependencies import get_current_user
from users_app.models import User
from users_app.schemas import PortalLinkRequest, Token, UserCreate, UserRead

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register(
    payload: UserCreate,
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> User:
    try:
        return await services.register(session, payload.email, payload.password)
    except services.EmailAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        ) from exc


@router.post("/login", response_model=Token)
async def login(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> Token:
    try:
        user = await services.authenticate(
            session, form_data.username, form_data.password
        )
    except services.PasswordTooLongError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = create_access_token(str(user.id), settings.jwt_expire_minutes)
    return Token(access_token=token)


@router.post("/portal-link", response_model=Token)
async def portal_link_login(
    payload: PortalLinkRequest,
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> Token:
    """Обменивает ссылку-вход из MAX-бота на обычный access_token.

    Ссылка (purpose=portal_link) не принимается API напрямую: только
    здесь превращается в access_token для конкретного аккаунта.
    """
    user_id = decode_portal_link_token(payload.token)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired portal link",
        )
    user = await repository.get_by_id(session, user_id)
    if user is None or user.max_user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired portal link",
        )
    token = create_access_token(str(user.id), settings.jwt_expire_minutes)
    return Token(access_token=token)


@router.get("/me", response_model=UserRead)
async def read_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    return current_user
