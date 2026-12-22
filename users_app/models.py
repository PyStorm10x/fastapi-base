from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text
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
        default="task_finance",
        server_default="task_finance",
        nullable=False,
    )
    # Пользовательские промпты для «Дать пинка» и «Дать совет» (None —
    # используется встроенный промпт) и ограничение длины ответа.
    stimul_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    advice_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    stimul_max_chars: Mapped[int] = mapped_column(
        Integer,
        default=1200,
        server_default="1200",
        nullable=False,
    )
    advice_max_chars: Mapped[int] = mapped_column(
        Integer,
        default=2000,
        server_default="2000",
        nullable=False,
    )
    # Пользовательские названия колонок канбан-доски (4 ключа). None —
    # используются названия по умолчанию.
    kanban_columns: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
        default=None,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
