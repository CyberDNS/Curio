"""What Curio has learned about the signed-in reader, and how to correct it."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.validation import validate_positive_int
from app.core.auth import get_current_user
from app.core.clock import as_utc
from app.core.database import get_db
from app.models.user import User
from app.services import learned

router = APIRouter()


class LearnedSubject(BaseModel):
    article_id: int
    title: str
    source: str | None
    downvoted_at: datetime | None
    held_back: int


class LearnedSource(BaseModel):
    feed_id: int
    name: str | None
    level: int


class OpenedSubject(BaseModel):
    open_ids: list[int]
    opens: int
    last_opened_at: datetime
    example_titles: list[str]
    sources: list[str]
    raises: int


class RemoveOpened(BaseModel):
    open_ids: list[int] = Field(min_length=1, max_length=1000)


class Learned(BaseModel):
    subjects: list[LearnedSubject]
    opened: list[OpenedSubject]
    sources: list[LearnedSource]


@router.get("", response_model=Learned)
def get_learned(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """What the reader's down-votes hold back, the subjects they open more of, and their non-neutral sources."""
    subjects = learned.learned_subjects(db, current_user.id)
    for subject in subjects:
        if subject["downvoted_at"] is not None:
            subject["downvoted_at"] = as_utc(subject["downvoted_at"])
    opened = learned.opened_subjects(db, current_user.id)
    for subject in opened:
        subject["last_opened_at"] = as_utc(subject["last_opened_at"])
    return {
        "subjects": subjects,
        "opened": opened,
        "sources": learned.learned_sources(db, current_user.id),
    }


@router.delete("/subjects/{article_id}")
def remove_subject(
    article_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Undo a down-vote; the reader's held-back articles are scored again."""
    validate_positive_int(article_id, "article_id")
    if not learned.remove_learned_subject(db, current_user.id, article_id):
        raise HTTPException(status_code=404, detail="Learned subject not found")
    return {"message": "Learned subject removed"}


@router.post("/opened/remove")
def remove_opened(
    body: RemoveOpened,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Forget the opens of one subject; articles they raised are scored again."""
    if not learned.remove_opened_subject(db, current_user.id, body.open_ids):
        raise HTTPException(status_code=404, detail="Opened subject not found")
    return {"message": "Opened subject removed"}


@router.delete("/sources/{feed_id}")
def reset_source(
    feed_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Make a source neutral again; only later opens and down-votes count for it."""
    validate_positive_int(feed_id, "feed_id")
    if not learned.reset_source(db, current_user.id, feed_id):
        raise HTTPException(status_code=404, detail="Source not found")
    return {"message": "Source preference reset"}
