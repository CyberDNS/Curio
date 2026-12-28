from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.feed import NEWSLETTER, Feed
from app.models.source_preference_reset import SourcePreferenceReset
from app.models.user import User
from app.schemas.feed import (
    DiscoverRequest,
    DiscoverResponse,
    FeedCreate,
    FeedUpdate,
    WorthSubscribing,
)
from app.schemas.feed import Feed as FeedSchema
from app.services import feed_repair, source_discovery, subscriptions
from app.services.duplicate_detector import repick_leads_for_user
from app.services.safe_fetch import (
    BlockedAddressError,
    FetchError,
    checked_address,
    internal_address_refusal,
    parse_url,
)

router = APIRouter()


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
    """Create a new RSS feed for the current user."""
    # Check if feed already exists for this user
    existing = (
        db.query(Feed)
        .filter(Feed.url == feed.url, Feed.user_id == current_user.id)
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Feed already exists")
    await refuse_internal_address(feed.url)

    db_feed = Feed(**feed.model_dump(), user_id=current_user.id)
    db.add(db_feed)
    db.commit()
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

    # Set feed_id to None for all articles from this feed
    db.query(Article).filter(Article.feed_id == feed_id).update(
        {"feed_id": None}, synchronize_session=False
    )
    db.query(SourcePreferenceReset).filter(
        SourcePreferenceReset.feed_id == feed_id
    ).delete(synchronize_session=False)

    db.delete(feed)
    db.commit()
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
    if not feed.suggested_url:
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
