from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class KanbanCardCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=5000)
    column: str = "backlog"


class KanbanCardUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=5000)
    column: str | None = None
    position: int | None = Field(default=None, ge=0)


class KanbanCardRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    title: str
    description: str | None
    column: str
    position: int
    created_at: datetime
    updated_at: datetime


class KanbanColumnRead(BaseModel):
    key: str
    title: str


class KanbanBoardRead(BaseModel):
    columns: list[KanbanColumnRead]
    cards: list[KanbanCardRead]


class KanbanColumnsUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    backlog: str = Field(min_length=1, max_length=60)
    in_progress: str = Field(min_length=1, max_length=60)
    review: str = Field(min_length=1, max_length=60)
    done: str = Field(min_length=1, max_length=60)
