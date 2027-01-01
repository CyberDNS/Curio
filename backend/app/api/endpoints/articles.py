import logging
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, desc, exists, func
from sqlalchemy.orm import Session, joinedload

from app.api.validation import (
    CategoryIdParam,
    LimitParam,
    SkipParam,
    validate_positive_int,
)
from app.core.auth import get_current_user
from app.core.clock import utcnow
from app.core.database import get_db
from app.models.article import Article, load_texts, with_texts
from app.models.saved_article import SavedArticle
from app.models.user import User
from app.schemas.article import Article as ArticleSchema
from app.schemas.article import ArticleIds, ArticleUpdate, LearnedSubject
from app.schemas.article import ArticleList as ArticleListSchema
from app.schemas.newsletter import ReadingView
from app.services.duplicate_detector import lead_key
from app.services.learned import rescore_penalised
from app.services.source_preference import source_preferences
from app.services.stories import load_stories, set_story_dismissed, story_language
from app.services.subject_learning import (
    forget_open,
    is_boost,
    learned_subjects,
    record_open,
)

router = APIRouter()
logger = logging.getLogger(__name__)

# What the reader did with an article, as the All page filters by it
ReaderState = Literal[
    "not_seen", "opened", "dismissed", "saved", "downvoted", "waiting"
]
READER_STATES: tuple[str, ...] = ReaderState.__args__


def _state_condition(state: str, user_id: int):
    """The condition for one reader state, on the reader's own copies.

    Opened is a click through to the source (or into Curio's reading view);
    being scrolled past or "mark all as read" is only seen. Articles marked
    read before opening was recorded apart count as seen, not opened."""
    if state == "opened":
        return Article.opened_at.isnot(None)
    if state == "dismissed":
        return Article.is_dismissed.is_(True)
    if state == "saved":
        return exists().where(
            SavedArticle.article_id == Article.id,
            SavedArticle.user_id == user_id,
        )
    if state == "downvoted":
        return Article.user_vote == -1
    if state == "waiting":
        return Article.summary.is_(None)
    # Not yet seen: not opened, read, scrolled past or dismissed
    return and_(
        Article.opened_at.is_(None),
        Article.is_read.isnot(True),
        Article.is_shown.is_(False),
        Article.is_dismissed.is_(False),
    )


def _reader_articles(
    db: Session,
    user_id: int,
    days_back: int | None,
    category_id: int | None,
    feed_id: int | None,
):
    """The reader's own articles, limited by date, section and source."""
    query = db.query(Article).filter(Article.user_id == user_id)
    if days_back is not None:
        cutoff_date = utcnow() - timedelta(days=days_back)
        query = query.filter(Article.published_date >= cutoff_date)
    if category_id:
        query = query.filter(Article.category_id == category_id)
    if feed_id:
        query = query.filter(Article.feed_id == feed_id)
    return query


@router.get("/", response_model=list[ArticleListSchema])
def get_articles(
    skip: int = SkipParam,
    limit: int = LimitParam,
    category_id: int | None = CategoryIdParam,
    feed_id: int | None = Query(None, ge=1),
    tags: list[str] | None = Query(None, max_length=100),
    selected_only: bool = False,
    unread_only: bool = False,
    days_back: int | None = Query(3, ge=0, le=365),
    balanced: bool = False,
    state: ReaderState | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get articles with optional filters for the current user.

    By default, only shows articles from the last 3 days.
    Set days_back=None to show all articles.
    Set balanced=True for Today page algorithm (top articles from all categories).
    Filter by tags using the tags query parameter (can pass multiple).
    Filter by feed_id to show articles from a specific source.
    Filter by state to find what the reader did with an article (opened,
    dismissed, saved, voted down), did not see yet, or what waits for rating.
    """
    query = _reader_articles(
        db, current_user.id, days_back, category_id, feed_id
    ).options(joinedload(Article.feed))
    if days_back is not None:
        cutoff_date = utcnow() - timedelta(days=days_back)

    if state is not None:
        query = query.filter(_state_condition(state, current_user.id))

    # Filter by tags - article must have ALL specified tags
    if tags:
        for tag in tags:
            query = query.filter(Article.tags.contains([tag]))

    if selected_only:
        query = query.filter(Article.relevance_score >= 0.6)  # Recommended articles
    if unread_only:
        query = query.filter(Article.is_read.is_(False))

    # Balanced mode: Top articles from each category (Today page algorithm)
    if balanced and selected_only:
        from app.models.category import Category

        # Get all categories for user
        categories = (
            db.query(Category).filter(Category.user_id == current_user.id).all()
        )

        # If no categories, fall back to regular query
        if not categories:
            query = query.order_by(
                desc(Article.relevance_score), desc(Article.published_date)
            )
            return query.offset(skip).limit(limit).all()

        # Calculate articles per category (aim for 25 total, distribute evenly)
        per_category = max(1, 25 // len(categories))

        result_articles = []

        # Get top articles from each category
        for category in categories:
            category_articles = (
                db.query(Article)
                .options(joinedload(Article.feed))
                .filter(
                    Article.user_id == current_user.id,
                    Article.category_id == category.id,
                    Article.relevance_score >= 0.6,  # Recommended articles
                )
            )

            # Apply date filter
            if days_back is not None:
                category_articles = category_articles.filter(
                    Article.published_date >= cutoff_date
                )

            # Get top by relevance score
            category_articles = (
                category_articles.order_by(
                    desc(Article.relevance_score), desc(Article.published_date)
                )
                .limit(per_category)
                .all()
            )

            result_articles.extend(category_articles)

        # Sort combined results by relevance score
        result_articles.sort(
            key=lambda x: (x.relevance_score, x.published_date), reverse=True
        )

        # Limit to 25 total
        return result_articles[:25]

    # Regular mode: Simple ordering
    query = query.order_by(desc(Article.published_date), desc(Article.created_at))
    articles = query.offset(skip).limit(limit).all()

    return articles


@router.get("/state-counts")
def get_state_counts(
    category_id: int | None = CategoryIdParam,
    feed_id: int | None = Query(None, ge=1),
    days_back: int | None = Query(3, ge=0, le=365),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, int]:
    """How many of the reader's articles each reader state matches, with the
    same date, section and source limits as the article list. ``all`` counts
    them all."""
    base = _reader_articles(db, current_user.id, days_back, category_id, feed_id)
    counts = {"all": base.count()}
    for state in READER_STATES:
        counts[state] = base.filter(_state_condition(state, current_user.id)).count()
    return counts


@router.get("/unread-counts")
def get_unread_counts(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, int]:
    """How many stories not yet seen each section of today's edition holds.

    Returns ``today`` for the front page and one entry per category slug.
    A story counts once, however many of its articles the edition lists, and
    it is seen as soon as any of its articles was seen, opened or dismissed
    (since an update, only the update and what joined it count): the same
    rule as the "New" mark and the order of the page.
    """
    from app.models.category import Category
    from app.models.newspaper import Newspaper

    today = datetime.now().date()
    newspaper = (
        db.query(Newspaper)
        .filter(Newspaper.user_id == current_user.id, Newspaper.date == today)
        .first()
    )
    if not newspaper or not newspaper.structure:
        return {"today": 0}

    categories_structure = newspaper.structure.get("categories", {})
    slugs = {
        slug
        for (slug,) in db.query(Category.slug)
        .filter(Category.user_id == current_user.id)
        .all()
    }
    sections: dict[str, list[int]] = {"today": newspaper.structure.get("today", [])}
    for slug, article_ids in categories_structure.items():
        if article_ids and slug in slugs:
            sections[slug] = article_ids

    listed_ids = {aid for ids in sections.values() for aid in ids}
    listed = (
        db.query(Article)
        .filter(Article.user_id == current_user.id, Article.id.in_(listed_ids))
        .all()
        if listed_ids
        else []
    )
    by_id = {a.id: a for a in listed}
    stories = load_stories(db, current_user.id, listed)

    result: dict[str, int] = {}
    for section, article_ids in sections.items():
        story_ids = {by_id[aid].story_id for aid in article_ids if aid in by_id}
        result[section] = sum(
            1 for sid in story_ids if not stories[sid].left_front_page
        )
    return result


@router.get("/learned-subjects", response_model=list[LearnedSubject])
def get_learned_subjects(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The subjects Curio learned from the articles the reader opened.

    Similar opens form one subject, the most opened first. Only the asking
    reader's own opens count."""
    return learned_subjects(db, current_user.id)


@router.post("/batch", response_model=list[ArticleSchema])
def get_articles_batch(
    article_ids: list[int],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get full article details for a batch of article IDs.

    This endpoint returns the complete Article schema including embeddings,
    content, and other heavy fields. Use this for detailed views or comparisons.
    Limited to 50 articles per request.
    """
    if len(article_ids) > 50:
        raise HTTPException(
            status_code=400, detail="Maximum 50 articles per batch request"
        )

    if not article_ids:
        return []

    articles = (
        db.query(Article)
        .options(joinedload(Article.feed), *with_texts())
        .filter(
            Article.id.in_(article_ids),
            Article.user_id == current_user.id,
        )
        .all()
    )

    return articles


@router.get("/{article_id}", response_model=ArticleSchema)
def get_article(
    article_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get a specific article by ID for the current user."""
    # Validate article_id
    validate_positive_int(article_id, "article_id")

    article = (
        db.query(Article)
        .options(joinedload(Article.feed), *with_texts())
        .filter(Article.id == article_id, Article.user_id == current_user.id)
        .first()
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    return article


@router.get("/{article_id}/reading", response_model=ReadingView)
def get_reading_view(
    article_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A newsletter issue that is one long text, for Curio's reading view.

    The HTML was sanitised when the issue arrived; images carry their
    address in data-src for the image proxy. Opening it is recorded with
    POST /open, like a click through to a source."""
    validate_positive_int(article_id, "article_id")
    article = (
        db.query(Article)
        .options(joinedload(Article.feed), *with_texts())
        .filter(Article.id == article_id, Article.user_id == current_user.id)
        .first()
    )
    if not article or article.newsletter_html is None:
        raise HTTPException(status_code=404, detail="Article not found")
    return ReadingView(
        title=article.title,
        source=article.source_name or article.author,
        sent_at=article.published_date,
        html=article.newsletter_html,
    )


@router.put("/{article_id}", response_model=ArticleSchema)
def update_article(
    article_id: int,
    article_update: ArticleUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update article status (read, dismissed) for the current user.

    Dismissing takes an article's whole story off the next front page; it is
    no vote."""
    # Validate article_id
    validate_positive_int(article_id, "article_id")

    article = (
        db.query(Article)
        .filter(Article.id == article_id, Article.user_id == current_user.id)
        .first()
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    update_data = article_update.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        if key == "is_dismissed" and value is not None:
            # Dismissing (or bringing back) counts for the whole story
            set_story_dismissed(db, article, value)
            if value:
                # Dismissing needs the article on screen: it was seen, and
                # stays seen when it is brought back
                article.is_shown = True
        setattr(article, key, value)
        if key == "is_read" and value:
            article.is_shown = True  # read implies seen
        if value and article.seen_at is None:
            article.seen_at = utcnow()

    db.commit()
    db.refresh(article)
    return article


@router.get("/{article_id}/related", response_model=list[ArticleSchema])
def get_related_articles(
    article_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The other articles of an article's story.

    The article that leads the story comes first, marked ``leads_story``,
    also when the list is asked for from the lead itself. The others follow
    in the order Curio would pick them to lead. No story: an empty list.
    """
    validate_positive_int(article_id, "article_id")

    article = (
        db.query(Article)
        .filter(Article.id == article_id, Article.user_id == current_user.id)
        .first()
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    # The same lead as the newspaper: story language, then the usual rule
    # with the reader's preferred sources; a story placed in today's edition
    # keeps the article it was placed with
    preferences = source_preferences(db, current_user.id)
    story = load_stories(
        db,
        current_user.id,
        [article],
        story_language(db, current_user.id),
        processed_only=False,
        preferences=preferences,
        edition_date=datetime.now().date().isoformat(),
    )[article.story_id]
    if len(story.members) < 2:
        return []
    load_texts(db, story.members)

    # The articles before the story's newest update come last, marked
    # ``earlier``: what the reader already saw of the story
    lead = story.lead
    earlier = story.earlier_ids
    others = [a for a in story.members if a is not lead and a.id != article_id]
    others.sort(
        key=lambda a: (a.id not in earlier, *lead_key(a, preferences)), reverse=True
    )
    return [
        ArticleSchema.model_validate(lead).model_copy(update={"leads_story": True}),
        *(
            ArticleSchema.model_validate(a).model_copy(
                update={"earlier": a.id in earlier}
            )
            for a in others
        ),
    ]


@router.post("/{article_id}/open", response_model=ArticleSchema)
def open_article(
    article_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Record that the reader clicked through to the article's source.

    The article counts as read; its first open teaches Curio that the reader
    likes its source (see ``source_preference``), and every open that they
    like its subject (see ``subject_learning``). Nothing on the page moves."""
    validate_positive_int(article_id, "article_id")

    article = (
        db.query(Article)
        .filter(Article.id == article_id, Article.user_id == current_user.id)
        .first()
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    article.is_read = True
    article.is_shown = True
    if article.opened_at is None:
        article.opened_at = utcnow()
    if article.seen_at is None:
        article.seen_at = utcnow()
    record_open(db, article)
    db.commit()
    db.refresh(article)
    return article


@router.post("/mark-all-read")
def mark_all_read(
    category_id: int | None = CategoryIdParam,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Mark all articles as read for the current user."""
    query = db.query(Article).filter(
        Article.is_read.is_(False), Article.user_id == current_user.id
    )
    if category_id:
        query = query.filter(Article.category_id == category_id)

    count = query.update(
        {
            "is_read": True,
            "is_shown": True,
            "seen_at": func.coalesce(Article.seen_at, utcnow()),
        },
        synchronize_session=False,
    )
    db.commit()
    return {"message": f"Marked {count} articles as read"}


@router.post("/mark-shown")
def mark_shown(
    shown: ArticleIds,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Record that articles were seen (on screen for a moment). They stay
    unread; the next time the front page is put together they leave it and
    sit at the bottom of their section."""
    if not shown.article_ids:
        return {"updated": 0}
    count = (
        db.query(Article)
        .filter(
            Article.user_id == current_user.id,
            Article.id.in_(shown.article_ids),
            Article.is_shown.is_(False),
        )
        .update(
            {"is_shown": True, "seen_at": func.coalesce(Article.seen_at, utcnow())},
            synchronize_session=False,
        )
    )
    db.commit()
    return {"updated": count}


@router.post("/{article_id}/downvote")
def downvote_article(
    article_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Downvote an article to indicate "less like this".

    Future articles similar to downvoted content will receive lower relevance scores.
    Downvotes can be toggled (downvote again to remove).
    """
    # Validate article_id
    validate_positive_int(article_id, "article_id")

    article = (
        db.query(Article)
        .filter(Article.id == article_id, Article.user_id == current_user.id)
        .first()
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    # Toggle downvote
    if article.user_vote == -1:
        # Remove downvote
        article.user_vote = 0
        article.vote_updated_at = None
        message = "Downvote removed"
    else:
        # Apply downvote
        article.user_vote = -1
        article.vote_updated_at = utcnow()
        # A vote against a subject counts more than having opened it
        forget_open(db, article)
        message = "Article downvoted"

    db.commit()

    if article.user_vote != -1:
        # Articles this down-vote held back get their score back
        rescore_penalised(db, current_user.id)

    # Rebuild prototypes in background (only if we now have downvotes)
    if article.user_vote == -1:
        from app.services.downvote_handler import DownvoteHandler

        handler = DownvoteHandler(db, current_user.id)
        prototype_count = handler.rebuild_prototypes()
        message += f" ({prototype_count} total downvotes)"

    return {"message": message, "user_vote": article.user_vote}


@router.get("/{article_id}/explain-adjustment")
async def explain_score_adjustment(
    article_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Get a human-readable explanation of why an article's score was adjusted.

    Uses LLM to generate natural language explanation comparing the article
    to similar downvoted content. Includes key similarity points extracted
    from embedding analysis.
    """
    # Validate article_id
    validate_positive_int(article_id, "article_id")

    article = (
        db.query(Article)
        .filter(Article.id == article_id, Article.user_id == current_user.id)
        .first()
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    if not article.score_adjustment_reason:
        return {
            "explanation": "No score adjustment was applied to this article.",
            "has_adjustment": False,
            "key_points": [],
        }

    if is_boost(article):
        # Raised for subjects the reader opens: plain words, no AI call
        return {
            "explanation": article.score_adjustment_reason,
            "has_adjustment": True,
            "original_score": article.relevance_score,
            "adjusted_score": article.adjusted_relevance_score,
            "brief_reason": article.score_adjustment_reason,
            "key_points": [],
            "similarity_score": None,
            "similar_article_title": None,
        }

    # Generate detailed explanation using LLM
    from app.services.downvote_handler import DownvoteHandler

    handler = DownvoteHandler(db, current_user.id)
    explanation_data = await handler.explain_adjustment(article)

    return {
        "explanation": explanation_data["explanation"],
        "has_adjustment": True,
        "original_score": article.relevance_score,
        "adjusted_score": article.adjusted_relevance_score,
        "brief_reason": article.score_adjustment_reason,
        "key_points": explanation_data.get("key_points", []),
        "similarity_score": explanation_data.get("similarity_score"),
        "similar_article_title": explanation_data.get("similar_article_title"),
    }
