from datetime import UTC, datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from shared import Base


class VoiceMessage(Base):
    __tablename__ = "voice_messages"

    # max_message_id уникален в рамках бота MAX, но НЕ глобально:
    # два пользователя могут получить сообщения с одинаковым mid.
    # Поэтому уникальность — по паре (user_id, max_message_id).
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "max_message_id",
            name="uq_voice_messages_user_max_message_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    max_message_id: Mapped[str] = mapped_column(String(128), nullable=False)
    message_type: Mapped[str] = mapped_column(
        String(16),
        default="voice",
        server_default="voice",
        nullable=False,
    )
    text_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Подписанная ссылка на медиа из payload.url (MAX отдаёт файл по ней).
    file_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    chat_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    stt_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
