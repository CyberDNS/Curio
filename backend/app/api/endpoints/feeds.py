import logging
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.feed import NEWSLETTER, TOPIC, Feed
from app.models.source_preference_reset import SourcePreferenceReset
from app.models.user import User
from app.schemas.feed import (
    DiscoverRequest,
    DiscoverResponse,
    FeedCreate,
    FeedUpdate,
    TopicOptions,
    TopicPreviewResponse,
    TopicRequest,
    WorthSubscribing,
)
from app.schemas.feed import Feed as FeedSchema
from app.services import (
    feed_repair,
    personal_feeds,
    source_discovery,
    subscriptions,
    topic_search,
)
from app.services.duplicate_detector import repick_leads_for_user
from app.services.safe_fetch import (
    BlockedAddressError,
    FetchError,
    checked_address,
    internal_address_refusal,
    parse_url,
)
from app.services.stories import story_language

router = APIRouter()
logger = logging.getLogger(__name__)


async def refuse_internal_address(url: str) -> None:
    """Refuse a feed address on an internal network the operator did not allow.

    Other problems (a host that does not resolve yet) show up at the first fetch.
    """
    try:
        await checked_address(parse_url(url), allow_internal=True)
    except BlockedAddressError as e:
        raise HTTPException(status_code=400, detail=internal_address_refusal(e.host))
    except FetchError:
        pass


# A search makes many requests to another site: keep searches rare
limiter = Limiter(key_func=get_remote_address)


def _topic(words, language, region, site) -> topic_search.Topic:
    try:
        return topic_search.make_topic(words, language, region, site)
    except topic_search.InvalidTopicError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _apply_topic(feed: Feed, topic: topic_search.Topic) -> None:
    feed.url = topic.key
    feed.topic_words = topic.words
    feed.topic_language = topic.language
    feed.topic_region = topic.region
    feed.topic_site = topic.site


def _personal_address(url: str | None) -> str:
    """A personal address as entered: a full http(s) feed address."""
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")) or not (
        personal_feeds.site_host(url)
    ):
        raise HTTPException(
            status_code=400,
            detail="Enter the full feed address the site gave you, with https://",
        )
    # Masked in every log line from now on, before anything can log it
    personal_feeds.remember(url)
    return url


def _follow_personal_feed(db: Session, feed: Feed) -> None:
    """The reader's other feeds of a new personal feed's site become subscribed.

    Those that already were are marked, so they stay when it is removed."""
    if personal_feeds.has_personal_feed_for(db, feed.user_id, feed.url):
        return  # Another personal address of the site already did this
    for other in personal_feeds.same_site_feeds(db, feed):
        other.subscribed_before_personal = bool(other.is_subscribed)
        other.is_subscribed = True


def _release_personal_feed(db: Session, feed: Feed) -> None:
    """A personal feed goes: its site's other feeds return to what they were."""
    host = personal_feeds.site_host(feed.url)
    remaining = [
        url
        for (url,) in db.query(Feed.url)
        .filter(
            Feed.user_id == feed.user_id,
            Feed.id != feed.id,
            Feed.is_personal.is_(True),
        )
        .all()
        if personal_feeds.site_host(url) == host
    ]
    if remaining:
        return  # Another personal address still covers the site
    for other in personal_feeds.same_site_feeds(db, feed):
        if not other.subscribed_before_personal:
            other.is_subscribed = False
        other.subscribed_before_personal = False


def _user_feed(db: Session, user: User, feed_id: int) -> Feed:
    feed = (
        db.query(Feed)
        .filter(
            Feed.id == feed_id,
            Feed.user_id == user.id,
            Feed.source_type != NEWSLETTER,  # Not searched for, not repaired
        )
        .first()
    )
    if not feed:
        raise HTTPException(status_code=404, detail="Feed not found")
    return feed


@router.post("/discover", response_model=DiscoverResponse)
@limiter.limit("10/minute")
async def discover_feeds(
    request: Request,
    body: DiscoverRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Find the feeds and news sitemaps of a site, or check one address.

    Returns one offer per source found, with a preview of its latest
    articles; offers the user already has are marked.
    """
    result = await source_discovery.discover_sources(body.url)
    existing = {
        url
        for (url,) in db.query(Feed.url).filter(Feed.user_id == current_user.id).all()
    }
    return DiscoverResponse(
        status=result.status,
        message=result.message,
        offers=[
            {**asdict(offer), "already_added": offer.url in existing}
            for offer in result.offers
        ],
    )


@router.get("/", response_model=list[FeedSchema])
def get_feeds(
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all RSS feeds and news sitemaps of the current user.

    Newsletters are listed by /api/newsletters."""
    feeds = (
        db.query(Feed)
        .filter(Feed.user_id == current_user.id, Feed.source_type != NEWSLETTER)
        .offset(skip)
        .limit(limit)
        .all()
    )
    return feeds


@router.post("/", response_model=FeedSchema)
async def create_feed(
    feed: FeedCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create a new feed, news sitemap or topic for the current user.

    With is_personal the address is the reader's own address for a source
    they pay for: it is kept secret, and the source counts as subscribed."""
    topic = None
    if feed.is_personal:
        if feed.source_type != "rss":
            raise HTTPException(
                status_code=400, detail="A personal address must be a feed address"
            )
        feed.url = _personal_address(feed.url)
    if feed.source_type == TOPIC:
        topic = _topic(
            feed.topic_words, feed.topic_language, feed.topic_region, feed.topic_site
        )
        if topic_search.search_service() is None:
            raise HTTPException(
                status_code=400, detail="Topics are switched off on this server"
            )
        url = topic.key
    else:
        if not feed.url:
            raise HTTPException(status_code=400, detail="Enter the feed's address")
        url = feed.url
    # Check if feed already exists for this user
    existing = (
        db.query(Feed).filter(Feed.url == url, Feed.user_id == current_user.id).first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Feed already exists")

    values = feed.model_dump(
        exclude={"topic_words", "topic_language", "topic_region", "topic_site"}
    )
    db_feed = Feed(**values, user_id=current_user.id)
    if topic is not None:
        _apply_topic(db_feed, topic)
        db_feed.title = db_feed.title or topic.words
    else:
        await refuse_internal_address(feed.url)
    if db_feed.is_personal:
        db_feed.is_subscribed = True
        _follow_personal_feed(db, db_feed)
    elif topic is None and personal_feeds.has_personal_feed_for(
        db, current_user.id, url
    ):
        db_feed.is_subscribed = True
    db.add(db_feed)
    db.commit()
    if db_feed.is_personal:
        # Its site's articles became free: stories may get another lead
        repick_leads_for_user(db, current_user.id)
    db.refresh(db_feed)
    return db_feed


@router.get("/worth-subscribing", response_model=WorthSubscribing | None)
def get_worth_subscribing(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The paid source the reader ran into most often lately, or null."""
    hint = subscriptions.worth_subscribing(db, current_user.id)
    return asdict(hint) if hint else None


@router.get("/topic-options", response_model=TopicOptions)
def get_topic_options(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The search service that receives a topic's words, and the choices."""
    from app.core.config import settings

    service = topic_search.search_service()
    language = story_language(db, current_user.id)
    return TopicOptions(
        service={"name": service.name, "url": service.url} if service else None,
        languages=[
            {"code": code, "name": name}
            for code, (name, _) in topic_search.LANGUAGES.items()
        ],
        regions=[
            {"code": code, "name": name}
            for code, (name, _) in sorted(
                topic_search.REGIONS.items(), key=lambda item: item[1][0]
            )
        ],
        default_language=language if language in topic_search.LANGUAGES else None,
        daily_articles=settings.TOPIC_DAILY_ARTICLES,
    )


@router.post("/topic-preview", response_model=TopicPreviewResponse)
@limiter.limit("10/minute")
async def preview_topic(
    request: Request,
    body: TopicRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The latest headlines a topic would bring, with their publishers."""
    topic = _topic(body.words, body.language, body.region, body.site)
    already = (
        db.query(Feed.id)
        .filter(Feed.user_id == current_user.id, Feed.url == topic.key)
        .first()
        is not None
    )
    service = topic_search.search_service()
    name = service.name if service else "The search service"
    follow = "You can still follow the topic: Curio searches it at the next update."
    try:
        items = await topic_search.search(topic, wait=topic_search.PREVIEW_WAIT)
    except topic_search.TopicSearchError as e:
        if e.kind == "busy":
            message = (
                f"{name} is busy and asks to search less often. Curio waited, "
                f"but it is still busy. {follow}"
            )
        elif e.kind == "unreachable":
            if getattr(e, "timed_out", False):
                message = f"{name} did not answer in time. {follow}"
            else:
                message = f"{name} cannot be reached at the moment. {follow}"
        elif e.kind == "refused":
            advice = getattr(e, "advice", "try other words")
            message = (
                f"{name} did not accept the search words. "
                f"{advice[:1].upper()}{advice[1:]}."
            )
        else:
            message = f"The search did not work: {e}. {follow}"
        return TopicPreviewResponse(
            status=e.kind,
            message=message,
            articles=[],
            already_added=already,
        )
    except Exception:
        logger.exception("Topic preview failed")
        return TopicPreviewResponse(
            status="failed",
            message=f"The search did not work. {follow}",
            articles=[],
            already_added=already,
        )
    if not items:
        return TopicPreviewResponse(
            status="nothing_found",
            message="Nothing found in the last day. You can still follow the topic.",
            articles=[],
            already_added=already,
        )
    return TopicPreviewResponse(
        status="found",
        message=f"{len(items)} articles in the last day.",
        articles=[
            {
                "title": item.title,
                "link": item.link,
                "publisher": item.publisher,
                "published_date": item.published_date,
            }
            for item in items[:8]
        ],
        already_added=already,
    )


@router.get("/{feed_id}", response_model=FeedSchema)
def get_feed(
    feed_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get a specific feed by ID for the current user."""
    feed = (
        db.query(Feed)
        .filter(Feed.id == feed_id, Feed.user_id == current_user.id)
        .first()
    )
    if not feed:
        raise HTTPException(status_code=404, detail="Feed not found")
    return feed


@router.put("/{feed_id}", response_model=FeedSchema)
async def update_feed(
    feed_id: int,
    feed_update: FeedUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update a feed for the current user."""
    feed = (
        db.query(Feed)
        .filter(Feed.id == feed_id, Feed.user_id == current_user.id)
        .first()
    )
    if not feed:
        raise HTTPException(status_code=404, detail="Feed not found")

    update_data = feed_update.model_dump(exclude_unset=True)
    if feed.is_newsletter:
        # A newsletter is its sender's address: it cannot get another one
        update_data.pop("url", None)
        update_data.pop("fetch_interval", None)
    topic_fields = {"topic_words", "topic_language", "topic_region", "topic_site"}
    if feed.source_type == TOPIC:
        # A topic's address is made from its fields
        update_data.pop("url", None)
        if topic_fields & update_data.keys():
            fields = {
                key: update_data.pop(key, getattr(feed, key)) for key in topic_fields
            }
            topic = _topic(
                fields["topic_words"],
                fields["topic_language"],
                fields["topic_region"],
                fields["topic_site"],
            )
            duplicate = (
                db.query(Feed.id)
                .filter(
                    Feed.user_id == current_user.id,
                    Feed.url == topic.key,
                    Feed.id != feed.id,
                )
                .first()
            )
            if duplicate:
                raise HTTPException(status_code=400, detail="Feed already exists")
            old_words = feed.topic_words
            if topic.key != feed.url:
                _apply_topic(feed, topic)
                # The new search has not run yet
                feed.last_error = None
                feed.last_error_at = None
                feed.failing_since = None
            # A title that was the old words follows them
            if not feed.title or feed.title == old_words:
                feed.title = topic.words
            feed.topic_words = topic.words
    else:
        for key in topic_fields:
            update_data.pop(key, None)
    if (
        not feed.is_personal
        and update_data.get("is_subscribed") is False
        and feed.is_subscribed
        and feed.source_type not in (NEWSLETTER, TOPIC)
        and personal_feeds.has_personal_feed_for(db, current_user.id, feed.url)
    ):
        raise HTTPException(
            status_code=400,
            detail="Remove the personal address to end this subscription",
        )
    if feed.is_personal:
        if update_data.get("is_subscribed") is False:
            raise HTTPException(
                status_code=400,
                detail="Remove the personal address to end this subscription",
            )
        if update_data.get("url") is None:
            update_data.pop("url", None)
        else:
            # A renewed address, for example with a new token
            update_data["url"] = _personal_address(update_data["url"])
            if update_data["url"] != feed.url:
                duplicate = (
                    db.query(Feed.id)
                    .filter(
                        Feed.user_id == current_user.id,
                        Feed.url == update_data["url"],
                        Feed.id != feed.id,
                    )
                    .first()
                )
                if duplicate:
                    raise HTTPException(status_code=400, detail="Feed already exists")
                feed.last_error = None
                feed.last_error_at = None
                feed.failing_since = None
    if update_data.get("url") and update_data["url"] != feed.url:
        await refuse_internal_address(update_data["url"])
    subscription_changed = (
        "is_subscribed" in update_data
        and update_data["is_subscribed"] is not None
        and update_data["is_subscribed"] != feed.is_subscribed
    )
    for key, value in update_data.items():
        if value is None and key in ("is_subscribed", "load_full_text"):
            continue
        setattr(feed, key, value)

    db.commit()
    if subscription_changed:
        # Which articles are locked changed: stories not shown yet may get
        # another lead; the newspaper picks it up the next time it is put together
        repick_leads_for_user(db, current_user.id)
    db.refresh(feed)
    return feed


@router.delete("/{feed_id}")
def delete_feed(
    feed_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a feed for the current user. Articles remain but their feed_id is set to None."""
    from app.models.article import Article

    feed = (
        db.query(Feed)
        .filter(Feed.id == feed_id, Feed.user_id == current_user.id)
        .first()
    )
    if not feed:
        raise HTTPException(status_code=404, detail="Feed not found")
    personal = feed.is_personal
    if personal:
        # The site is no longer a subscription through this address
        _release_personal_feed(db, feed)

    # Set feed_id to None for all articles from this feed
    db.query(Article).filter(Article.feed_id == feed_id).update(
        {"feed_id": None}, synchronize_session=False
    )
    db.query(SourcePreferenceReset).filter(
        SourcePreferenceReset.feed_id == feed_id
    ).delete(synchronize_session=False)

    db.delete(feed)
    db.commit()
    if personal:
        repick_leads_for_user(db, current_user.id)
    return {"message": "Feed deleted successfully"}


@router.post("/{feed_id}/rediscover", response_model=FeedSchema)
@limiter.limit("10/minute")
async def rediscover_feed(
    request: Request,
    feed_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Search the feed's site again for a new address (stored as a suggestion)."""
    feed = _user_feed(db, current_user, feed_id)
    if feed.source_type == TOPIC:
        raise HTTPException(status_code=400, detail="A topic has no site to search")
    if feed.is_personal:
        raise HTTPException(
            status_code=400,
            detail="A personal address is renewed at the site that gave it",
        )
    await feed_repair.rediscover_feed(db, feed)
    db.refresh(feed)
    return feed


@router.post("/{feed_id}/accept-suggestion", response_model=FeedSchema)
def accept_suggestion(
    feed_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Switch a feed to the address Curio suggested; its settings and articles stay."""
    feed = _user_feed(db, current_user, feed_id)
    if feed.is_personal or not feed.suggested_url:
        raise HTTPException(status_code=400, detail="No new address to accept")
    duplicate = (
        db.query(Feed)
        .filter(
            Feed.user_id == current_user.id,
            Feed.url == feed.suggested_url,
            Feed.id != feed.id,
        )
        .first()
    )
    if duplicate:
        raise HTTPException(status_code=400, detail="Feed already exists")
    feed_repair.accept_suggestion(feed)
    db.commit()
    db.refresh(feed)
    return feed
