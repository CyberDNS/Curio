from datetime import date

from pydantic import BaseModel, ConfigDict

from app.schemas.types import UTCDateTime


class NewspaperStructure(BaseModel):
    """Structure of a newspaper with today section and category sections"""

    today: list[int]  # List of article IDs for today's section
    categories: dict[str, list[int]]  # category_slug -> list of article IDs
    # The loosely related stories of "today" (score band 0.4-0.6); editions
    # from before it have none
    widening: list[int] = []


class NewspaperBase(BaseModel):
    date: date
    structure: NewspaperStructure


class NewspaperCreate(NewspaperBase):
    user_id: int


class NewspaperUpdate(BaseModel):
    structure: NewspaperStructure


class Newspaper(NewspaperBase):
    id: int
    user_id: int
    created_at: UTCDateTime
    updated_at: UTCDateTime

    model_config = ConfigDict(from_attributes=True)
