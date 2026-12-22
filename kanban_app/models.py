from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared import Base

# Классические четыре колонки канбана. Пользователь может переименовать
# их (названия хранятся в users.kanban_columns), но набор ключей фиксирован.
KANBAN_COLUMN_KEYS = ("backlog", "in_progress", "review", "done")

DEFAULT_KANBAN_COLUMNS = {
    "backlog": "Бэклог",
    "in_progress": "В работе",
    "review": "На проверке",
    "done": "Готово",
}


class KanbanCard(Base):
    """Карточка канбан-доски — независимый от задач инструмент."""

    __tablename__ = "kanban_cards"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    column: Mapped[str] = mapped_column(
        String(32),
        default="backlog",
        server_default="backlog",
        nullable=False,
    )
    position: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    __table_args__ = (
        Index("ix_kanban_cards_user_column", "user_id", "column", "position"),
    )
