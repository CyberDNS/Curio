from pydantic import BaseModel, ConfigDict

from app.schemas.types import UTCDateTime


class CategoryBase(BaseModel):
    name: str
    slug: str
    description: str | None = None
    display_order: int = 0


class CategoryCreate(CategoryBase):
    pass


class CategoryUpdate(BaseModel):
    name: str | None = None
    slug: str | None = None
    description: str | None = None
    display_order: int | None = None


class Category(CategoryBase):
    id: int
    created_at: UTCDateTime
    updated_at: UTCDateTime

    model_config = ConfigDict(from_attributes=True)
