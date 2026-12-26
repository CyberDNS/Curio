from datetime import datetime

from pydantic import BaseModel, ConfigDict


class UserSettingsBase(BaseModel):
    key: str
    value: str


class UserSettingsCreate(UserSettingsBase):
    pass


class UserSettingsUpdate(BaseModel):
    value: str


class UserSettings(UserSettingsBase):
    id: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
