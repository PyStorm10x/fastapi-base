from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

# bcrypt считает БАЙТЫ, а не символы: 72 байта — жёсткий предел.
# 72 символа кириллицы = 144 байта, поэтому проверяем именно длину
# в UTF-8, а не max_length по символам.
PASSWORD_MAX_BYTES = 72


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=6, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        # Пробелы по краям и регистр: иначе 'Ivan@Mail.RU' и
        # 'ivan@mail.ru' — два аккаунта, а вход не срабатывает.
        return value.strip().lower()

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > PASSWORD_MAX_BYTES:
            raise ValueError(f"password must be at most {PASSWORD_MAX_BYTES} bytes")
        return value


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str | None = None
    created_at: datetime


class PortalLinkRequest(BaseModel):
    token: str = Field(min_length=1)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
