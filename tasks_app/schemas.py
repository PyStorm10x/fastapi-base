from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from tasks_app.models import TaskSource, TaskStatus


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    description: str | None = None
    due_at: datetime | None = None
    assignee: str | None = Field(default=None, max_length=255)
    source: TaskSource = TaskSource.text


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = None
    due_at: datetime | None = None
    assignee: str | None = Field(default=None, max_length=255)
    status: TaskStatus | None = None


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    voice_message_id: int | None = None
    title: str
    description: str | None
    due_at: datetime | None
    assignee: str | None
    template_type: str = "task"
    extracted_data: dict | None = None
    status: TaskStatus
    source: TaskSource
    created_at: datetime
    updated_at: datetime


class TaskList(BaseModel):
    items: list[TaskRead]
    total: int


class StimulRead(BaseModel):
    text: str


class AdviceRead(BaseModel):
    text: str


class FinanceItemUpdate(BaseModel):
    """Частичное редактирование одной финансовой операции."""

    entry_type: Literal["income", "expense"] | None = None
    amount: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=1, max_length=8)
    category: str | None = Field(default=None, max_length=255)
    description: str | None = None
    occurred_at: datetime | None = None
    vendor: str | None = Field(default=None, max_length=255)
    payment_method: Literal["cash", "card", "transfer", "unknown"] | None = None
