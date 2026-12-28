from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.types import UTCDateTime


class AIUsageOut(BaseModel):
    """Rated articles and reported tokens today (UTC) and over 30 days."""

    articles_today: int = 0
    tokens_today: int = 0
    articles_30_days: int = 0
    tokens_30_days: int = 0


class UserAILimit(BaseModel):
    # default: the instance's default applies; none: no limit; own: `value`
    mode: Literal["default", "none", "own"]
    value: int | None = Field(default=None, gt=0)


class UserAILimitOut(UserAILimit):
    # The limit that applies to the user; None for no limit
    effective: int | None = None


class DefaultAILimit(BaseModel):
    # Articles per user and day; None for no limit
    limit: int | None = Field(default=None, gt=0)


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
    ai_usage: AIUsageOut = AIUsageOut()
    ai_limit: UserAILimitOut = UserAILimitOut(mode="default")


class SignupMode(BaseModel):
    # open: everyone the login provider accepts; approval: only approved users
    mode: Literal["open", "approval"]


class ActionResult(BaseModel):
    message: str
    details: dict[str, int] = {}
