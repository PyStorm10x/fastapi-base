from fastapi import APIRouter, Depends, HTTPException

from sqlalchemy import select

from sqlalchemy.ext.asyncio import AsyncSession

from fastapi.security import OAuth2PasswordRequestForm

from auth import hash_password, verify_password, create_access_token

from database import get_async_session

from models import User as UserORM

from schemas import UserCreate, User

router = APIRouter(prefix="/users", tags=["users"])


@router.post("/register", response_model=User, status_code=201)
async def register(
    user_data: UserCreate,
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(
        select(UserORM).where(UserORM.username == user_data.username),
    )
    if result.scalars().first():
        raise HTTPException(status_code=409, detail="Имя занято")
    user = UserORM(
        username=user_data.username,
        hashed_password=hash_password(user_data.password),
    )
    session.add(user)
    await session.commit()
    return user


@router.post("/login")
async def login(
    form: OAuth2PasswordRequestForm = Depends(),
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(
        select(UserORM).where(UserORM.username == form.username),
    )
    user = result.scalars().first()
    if user is None or not verify_password(form.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Неверный логин или пароль")
    return {"access_token": create_access_token(user.username), "token_type": "bearer"}