from pydantic import BaseModel, ConfigDict

from app.schemas.types import UTCDateTime


class UserSettingsBase(BaseModel):
    key: str
    value: str


class UserSettingsCreate(UserSettingsBase):
    pass


class UserSettingsUpdate(BaseModel):
    value: str


class UserSettings(UserSettingsBase):
    id: int
    created_at: UTCDateTime
    updated_at: UTCDateTime

    model_config = ConfigDict(from_attributes=True)
