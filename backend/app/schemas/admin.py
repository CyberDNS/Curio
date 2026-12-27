from typing import Literal

from pydantic import BaseModel

from app.schemas.types import UTCDateTime


class AdminUser(BaseModel):
    id: int
    name: str | None = None
    email: str
    # active, pending (waiting for approval) or deactivated
    state: str
    is_admin: bool
    is_me: bool
    created_at: UTCDateTime | None = None
    last_login: UTCDateTime | None = None


class SignupMode(BaseModel):
    # open: everyone the login provider accepts; approval: only approved users
    mode: Literal["open", "approval"]


class ActionResult(BaseModel):
    message: str
    details: dict[str, int] = {}
