from datetime import UTC, datetime, timedelta

import jwt
from passlib.context import CryptContext

from config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def create_access_token(subject: str, expires_minutes: int) -> str:
    expire = datetime.now(UTC) + timedelta(minutes=expires_minutes)
    payload = {"sub": subject, "exp": expire}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


_PORTAL_LINK_PURPOSE = "portal_link"


def create_portal_link_token(user_id: int, expires_minutes: int) -> str:
    """Короткая ссылка-вход из MAX-бота на портал.

    Отдельный purpose: такой токен нельзя использовать как access_token
    для API (get_current_user отклоняет токены с purpose).
    """
    expire = datetime.now(UTC) + timedelta(minutes=expires_minutes)
    payload = {
        "sub": str(user_id),
        "purpose": _PORTAL_LINK_PURPOSE,
        "exp": expire,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_portal_link_token(token: str) -> int | None:
    payload = decode_token(token)
    if payload is None or payload.get("purpose") != _PORTAL_LINK_PURPOSE:
        return None
    try:
        return int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        return None
