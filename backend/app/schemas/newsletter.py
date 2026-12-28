from typing import Literal

from pydantic import BaseModel

from app.schemas.types import UTCDateTime

NewsletterMode = Literal["auto", "single", "links"]


class NewsletterAddress(BaseModel):
    """The reader's personal, secret address for subscribing"""

    address: str


class WaitingEmail(BaseModel):
    """An email from a sender the reader has not approved yet"""

    id: int
    sender: str
    sender_name: str | None = None
    subject: str | None = None
    sent_at: UTCDateTime | None = None
    received_at: UTCDateTime


class Newsletter(BaseModel):
    id: int
    name: str
    sender: str
    mode: NewsletterMode
    # False: stopped by the reader; its emails are dropped
    is_active: bool
    # The sender's own way to unsubscribe: an https or a mailto link
    unsubscribe_url: str | None = None
    last_issue_at: UTCDateTime | None = None


class NewsletterUpdate(BaseModel):
    mode: NewsletterMode | None = None
    is_active: bool | None = None
    name: str | None = None


class ReadingView(BaseModel):
    """An email made safe for Curio's sandboxed reading view.

    Images carry their address in data-src: the client loads them through
    Curio's image proxy only."""

    title: str
    source: str | None = None
    sent_at: UTCDateTime | None = None
    html: str


class Approved(BaseModel):
    newsletter: Newsletter
    new_articles: int
