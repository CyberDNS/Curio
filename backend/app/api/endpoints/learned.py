"""What Curio has learned about the signed-in reader, and how to correct it."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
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


class Learned(BaseModel):
    subjects: list[LearnedSubject]
    sources: list[LearnedSource]


@router.get("", response_model=Learned)
def get_learned(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The subjects held back by the reader's down-votes and their non-neutral sources."""
    subjects = learned.learned_subjects(db, current_user.id)
    for subject in subjects:
        if subject["downvoted_at"] is not None:
            subject["downvoted_at"] = as_utc(subject["downvoted_at"])
    return {
        "subjects": subjects,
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
