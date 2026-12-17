from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class OpinionBase(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=10, max_length=2000)
    source: str | None = None


class OpinionCreate(OpinionBase):
    pass


class Opinion(OpinionBase):
    id: int
    added_by: str | None = None
    timestamp: datetime

    model_config = ConfigDict(from_attributes=True)


class OpinionUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    text: str | None = Field(default=None, min_length=10, max_length=2000)
    source: str | None = None