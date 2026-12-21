from datetime import UTC, datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from shared import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Для аккаунтов из общего MAX-бота в email хранится логин (например,
    # max123456789); для старых аккаунтов — email. Поле уникально в обоих
    # случаях.
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    # Имя из профиля MAX (first_name + last_name) — показывается в портале
    # вместо внутреннего ID пользователя.
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Привязка к пользователю MAX (один MAX-пользователь = один аккаунт).
    max_user_id: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True, index=True
    )
    max_chat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extraction_template: Mapped[str] = mapped_column(
        String(64),
        default="task",
        server_default="task",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
