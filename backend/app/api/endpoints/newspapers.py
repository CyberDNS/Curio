import logging
import sqlite3
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, joinedload

from app.core.auth import get_current_user
from app.core.database import get_db, is_locked_error, short_busy_wait
from app.models.article import Article
from app.models.category import Category
from app.models.newspaper import Newspaper
from app.models.saved_article import SavedArticle
from app.models.user import User
from app.schemas.article import NewspaperArticle, StorySource
from app.schemas.newspaper import Newspaper as NewspaperSchema
from app.schemas.newspaper import NewspaperWithArticles
from app.services.newspaper_generator import NewspaperGenerator
from app.services.stories import load_stories, was_seen

logger = logging.getLogger(__name__)

router = APIRouter()

# How long a fresh edition waits for another writer before the reader gets
# the stored edition, in seconds
EDITION_LOCK_WAIT_SECONDS = 1.5


@router.get("/today", response_model=NewspaperWithArticles)
def get_today_newspaper(
    fresh: bool = Query(
        False,
        description="Put the edition together again first, e.g. when the reader comes back",
    ),
    section: str | None = Query(
        None,
        description=(
            "Also return this section's articles ('today' or a category slug), "
            "so the page needs no second request"
        ),
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get today's newspaper for the current user. Generates if not exists.

    The handlers here are plain functions: FastAPI runs them in its worker
    threads, so putting an edition together never holds up other requests.
    """
    today = datetime.now().date()

    stored = (
        db.query(Newspaper)
        .filter(Newspaper.user_id == current_user.id, Newspaper.date == today)
        .first()
    )
    newspaper = stored if not fresh else None

    if not newspaper:
        newspaper = _build_or_stored(db, current_user.id, today, stored)

    result = NewspaperWithArticles.model_validate(newspaper)
    if section is not None:
        result.articles = section_articles(db, current_user.id, newspaper, section)
    return result


def _build_or_stored(
    db: Session, user_id: int, today: date, stored: Newspaper | None
) -> Newspaper:
    """Put today's edition together again, or give the stored one when the
    database is busy with another writer (the clean-up of old articles, a
    fetch): the reader sees the edition at once instead of waiting. Without
    a stored edition the build waits its turn."""
    if stored is None:
        return NewspaperGenerator(db).build_newspaper_for_user(user_id, today)
    try:
        with short_busy_wait(db, EDITION_LOCK_WAIT_SECONDS):
            return NewspaperGenerator(db).build_newspaper_for_user(user_id, today)
    except (OperationalError, sqlite3.OperationalError) as error:
        if not is_locked_error(error):
            raise
        db.rollback()
        logger.info(f"Database busy: the stored edition for user {user_id}")
        return (
            db.query(Newspaper)
            .filter(Newspaper.user_id == user_id, Newspaper.date == today)
            .one()
        )


@router.get("/date/{newspaper_date}", response_model=NewspaperSchema)
def get_newspaper_by_date(
    newspaper_date: date,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get newspaper for a specific date."""
    newspaper = (
        db.query(Newspaper)
        .filter(Newspaper.user_id == current_user.id, Newspaper.date == newspaper_date)
        .first()
    )

    if not newspaper:
        raise HTTPException(
            status_code=404, detail=f"No newspaper found for {newspaper_date}"
        )

    return newspaper


@router.get("/history", response_model=list[NewspaperSchema])
def get_newspaper_history(
    days_back: int = Query(7, ge=1, le=30),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get historical newspapers for the last N days."""
    start_date = datetime.now().date() - timedelta(days=days_back)

    newspapers = (
        db.query(Newspaper)
        .filter(Newspaper.user_id == current_user.id, Newspaper.date >= start_date)
        .order_by(Newspaper.date.desc())
        .all()
    )

    return newspapers


@router.get("/dates", response_model=list[date])
def get_available_dates(
    days_back: int = Query(7, ge=1, le=30),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get list of dates with available newspapers."""
    start_date = datetime.now().date() - timedelta(days=days_back)

    newspapers = (
        db.query(Newspaper.date)
        .filter(Newspaper.user_id == current_user.id, Newspaper.date >= start_date)
        .order_by(Newspaper.date.desc())
        .all()
    )

    return [n.date for n in newspapers]


@router.post("/regenerate")
def regenerate_today_newspaper(
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """Manually regenerate today's newspaper."""
    generator = NewspaperGenerator(db)
    newspaper = generator.build_newspaper_for_user(current_user.id)

    return {
        "message": "Newspaper regenerated successfully",
        "date": newspaper.date,
        "today_count": len(newspaper.structure.get("today", [])),
        "category_count": len(newspaper.structure.get("categories", {})),
    }


def section_articles(
    db: Session, user_id: int, newspaper: Newspaper, section: str | None
) -> list[NewspaperArticle]:
    """The articles of one section of an edition (all of them without a
    section), each leading its story, in the edition's order."""
    # Collect article IDs based on section filter
    article_ids = []

    if section:
        if section == "today":
            article_ids = newspaper.structure.get("today", [])
        else:
            # Category section
            article_ids = newspaper.structure.get("categories", {}).get(section, [])
    else:
        # All articles (a copy: the stored structure stays as it is)
        article_ids = list(newspaper.structure.get("today", []))
        for cat_articles in newspaper.structure.get("categories", {}).values():
            article_ids.extend(cat_articles)

        # Remove duplicates while preserving order
        seen = set()
        unique_ids = []
        for aid in article_ids:
            if aid not in seen:
                seen.add(aid)
                unique_ids.append(aid)
        article_ids = unique_ids

    # Fetch articles
    if not article_ids:
        return []

    # Fetch articles with feed relationship
    articles = (
        db.query(Article)
        .options(joinedload(Article.feed))
        .filter(Article.id.in_(article_ids), Article.user_id == user_id)
        .all()
    )

    # Preserve the curated order from newspaper structure
    id_to_position = {aid: idx for idx, aid in enumerate(article_ids)}
    articles.sort(key=lambda a: id_to_position.get(a.id, float("inf")))

    # Each listed article leads its story: the story's other articles of this
    # reader are listed under it, and appear nowhere else on the page
    stories = load_stories(db, user_id, articles)

    # Loosely related stories on Today are marked, so the reader knows why
    # they are there
    widening = set(newspaper.structure.get("widening", []))
    if section not in (None, "today"):
        widening = set()
    section_names = dict(
        db.query(Category.id, Category.name)
        .filter(
            Category.user_id == user_id,
            Category.id.in_(
                {a.category_id for a in articles if a.id in widening and a.category_id}
            ),
        )
        .all()
    )
    # Whether the reader saved each article, in one query for the page
    saved_ids = dict(
        db.query(SavedArticle.article_id, SavedArticle.id)
        .filter(
            SavedArticle.user_id == user_id,
            SavedArticle.article_id.in_([a.id for a in articles]),
        )
        .all()
    )
    result = []
    listed_stories = set()
    for article in articles:
        if article.story_id in listed_stories:
            continue
        listed_stories.add(article.story_id)
        story = stories[article.story_id]
        story.lead = article  # as chosen when the edition was put together
        data = NewspaperArticle.model_validate(article)
        data.saved_article_id = saved_ids.get(article.id)
        data.is_saved = data.saved_article_id is not None
        earlier = story.earlier_ids
        data.story_sources = [
            StorySource.model_validate(a).model_copy(
                update={"earlier": a.id in earlier}
            )
            for a in story.others
        ]
        data.source_count = story.source_count
        # Opening or dismissing counts for the whole story, since an update
        # only for the update and what joined it (an edition put together
        # before the update still shows the earlier article as it was)
        current = story.current
        counted = current if article in current else story.members
        data.is_dismissed = any(a.is_dismissed for a in counted)
        # Seen counts for the whole story too: a story seen through another
        # article is no longer new when this one leads it
        data.is_shown = was_seen(counted)
        # A story that came back as an update links to what the reader saw
        seen = story.seen_before_update
        if seen is not None and article.id not in earlier:
            data.update_of = StorySource.model_validate(seen).model_copy(
                update={"earlier": True}
            )
        if article.id in widening:
            data.widens_view = True
            data.widens_view_section = section_names.get(article.category_id)
        result.append(data)
    return result


@router.get("/{newspaper_id}/articles", response_model=list[NewspaperArticle])
def get_newspaper_articles(
    newspaper_id: int,
    section: str | None = Query(
        None,
        description="Section to get articles from (e.g., 'today' or category slug)",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all articles for a newspaper, optionally filtered by section."""
    newspaper = (
        db.query(Newspaper)
        .filter(Newspaper.id == newspaper_id, Newspaper.user_id == current_user.id)
        .first()
    )

    if not newspaper:
        raise HTTPException(status_code=404, detail="Newspaper not found")

    return section_articles(db, current_user.id, newspaper, section)
