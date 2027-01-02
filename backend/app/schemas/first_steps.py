from pydantic import BaseModel

from app.schemas.types import UTCDateTime


class FirstSteps(BaseModel):
    """Where the reader is in the first steps; see services.first_steps."""

    # setup, making or none
    step: str
    sources: int = 0
    # While the first newspaper is being made: the reader's articles so far
    articles: int = 0
    rated: int = 0
    # Why it is not coming: ai_failing, limit_reached, sources_unreadable,
    # no_articles, not_rated or edition_empty
    problem: str | None = None
    # Only for administrators, with ai_failing: key_rejected and the like
    ai_error_kind: str | None = None
    # With limit_reached: when rating continues
    resets_at: UTCDateTime | None = None
