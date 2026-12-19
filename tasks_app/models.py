from datetime import UTC, datetime
from enum import Enum

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from shared import Base


class TaskStatus(str, Enum):
    open = "open"
    done = "done"
    cancelled = "cancelled"


class TaskSource(str, Enum):
    voice = "voice"
    text = "text"


def _enum_values(enum_cls: type[Enum]) -> list[str]:
    return [member.value for member in enum_cls]


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    voice_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("voice_messages.id"), nullable=True, unique=True
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    assignee: Mapped[str | None] = mapped_column(String(255), nullable=True)
    template_type: Mapped[str] = mapped_column(
        String(64),
        default="task",
        server_default="task",
        nullable=False,
    )
    extracted_data: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
        default=None,
    )
    status: Mapped[TaskStatus] = mapped_column(
        SAEnum(
            TaskStatus,
            name="task_status",
            native_enum=False,
            values_callable=_enum_values,
        ),
        default=TaskStatus.open,
        nullable=False,
    )
    source: Mapped[TaskSource] = mapped_column(
        SAEnum(
            TaskSource,
            name="task_source",
            native_enum=False,
            values_callable=_enum_values,
        ),
        default=TaskSource.voice,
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
        Index("ix_tasks_user_status", "user_id", "status"),
        Index("ix_tasks_user_due", "user_id", "due_at"),
        Index(
            "ix_tasks_user_id_template_type", "user_id", "template_type"
        ),
    )
