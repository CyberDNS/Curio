from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class NewspaperStructure(BaseModel):
    """Structure of a newspaper with today section and category sections"""

    today: list[int]  # List of article IDs for today's section
    categories: dict[str, list[int]]  # category_slug -> list of article IDs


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
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
