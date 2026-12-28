"""How much the AI does for each user, and the optional daily limit.

The limit counts rated articles per day (UTC): an article is what a reader
understands and what an operator can estimate a budget from, while prices
differ per provider and model. Tokens are counted alongside, where the provider
reports them, to show whose articles are long.

The counters are written in sessions of their own, so that counting never
commits or rolls back the work of the caller.
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.ai_usage import AIUsage
from app.models.instance_setting import InstanceSetting
from app.models.user import User

logger = logging.getLogger(__name__)

# The instance's default daily limit (InstanceSetting); missing means no limit
DEFAULT_LIMIT_KEY = "ai_daily_limit"

# User.ai_daily_limit: this user has no limit, whatever the default is
NO_DAILY_LIMIT = 0

# The days the administrators' overview sums up, today included
USAGE_DAYS = 30

LIMIT_DEFAULT = "default"
LIMIT_NONE = "none"
LIMIT_OWN = "own"

Bind = Engine | Connection


def today() -> date:
    """The day usage counts for: the UTC date, as the server has no timezone."""
    return utcnow().date()


def next_reset(day: date | None = None) -> datetime:
    """When the next day begins and rating continues (naive UTC)."""
    return datetime.combine((day or today()) + timedelta(days=1), time.min)


# Limits


def get_default_limit(db: Session) -> int | None:
    row = db.get(InstanceSetting, DEFAULT_LIMIT_KEY)
    try:
        limit = int(row.value) if row and row.value else None
    except ValueError:
        return None
    return limit if limit and limit > 0 else None


def set_default_limit(db: Session, limit: int | None) -> None:
    """Set the default daily limit of every user; None for no limit. Commits."""
    if limit is not None and limit <= 0:
        raise ValueError("A daily limit must be a positive number")
    value = str(limit) if limit is not None else None
    row = db.get(InstanceSetting, DEFAULT_LIMIT_KEY)
    if row is None:
        db.add(InstanceSetting(key=DEFAULT_LIMIT_KEY, value=value))
    else:
        row.value = value
    db.commit()


def limit_mode(user: User) -> str:
    """Whether the user follows the default, has no limit, or a number of their own."""
    if user.ai_daily_limit is None:
        return LIMIT_DEFAULT
    if user.ai_daily_limit == NO_DAILY_LIMIT:
        return LIMIT_NONE
    return LIMIT_OWN


def set_user_limit(db: Session, user: User, mode: str, value: int | None) -> None:
    """Set a user's exception to the default. Commits."""
    if mode == LIMIT_DEFAULT:
        user.ai_daily_limit = None
    elif mode == LIMIT_NONE:
        user.ai_daily_limit = NO_DAILY_LIMIT
    elif mode == LIMIT_OWN:
        if value is None or value <= 0:
            raise ValueError("A daily limit must be a positive number")
        user.ai_daily_limit = value
    else:
        raise ValueError(f"Unknown kind of limit: {mode}")
    db.commit()


def effective_limit(user: User, default: int | None) -> int | None:
    """The user's daily limit; None for no limit."""
    mode = limit_mode(user)
    if mode == LIMIT_DEFAULT:
        return default
    if mode == LIMIT_NONE:
        return None
    return user.ai_daily_limit


def daily_limit(db: Session, user_id: int) -> int | None:
    user = db.get(User, user_id)
    if user is None:
        return None
    return effective_limit(user, get_default_limit(db))


# Counting


def _insert(bind: Bind):
    if bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert


def _ensure_row(session: Session, user_id: int, day: date) -> None:
    insert = _insert(session.get_bind())
    session.execute(
        insert(AIUsage)
        .values(user_id=user_id, day=day, articles=0, tokens=0)
        .on_conflict_do_nothing(index_elements=["user_id", "day"])
    )


def reserve_article(bind: Bind, user_id: int, limit: int | None) -> date | None:
    """Count one article for the user today, if the limit leaves room.

    The check and the count are one UPDATE, so parallel workers and parallel
    runs cannot go past the limit. Returns the day it was counted on, or None
    when the limit is reached.
    """
    day = today()
    with Session(bind=bind) as session:
        _ensure_row(session, user_id, day)
        statement = (
            update(AIUsage)
            .where(AIUsage.user_id == user_id, AIUsage.day == day)
            .values(articles=AIUsage.articles + 1)
        )
        if limit is not None:
            statement = statement.where(AIUsage.articles < limit)
        counted = session.execute(statement).rowcount == 1
        session.commit()
    return day if counted else None


def release_article(bind: Bind, user_id: int, day: date) -> None:
    """Give back an article counted for a call that never reached the provider."""
    try:
        with Session(bind=bind) as session:
            session.execute(
                update(AIUsage)
                .where(
                    AIUsage.user_id == user_id,
                    AIUsage.day == day,
                    AIUsage.articles > 0,
                )
                .values(articles=AIUsage.articles - 1)
            )
            session.commit()
    except Exception as e:
        logger.error(f"Could not give back an AI article of user {user_id}: {e!r}")


def reported_tokens(usage) -> int | None:
    """The tokens of one AI answer, if the provider reported them."""
    tokens = getattr(usage, "total_tokens", None)
    if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens <= 0:
        return None
    return tokens


def record_tokens(bind: Bind, user_id: int | None, usage) -> None:
    """Add the tokens an AI answer used to the user's count of today.

    Without usage from the provider, nothing changes. Never raises: counting
    must not break the work it counts.
    """
    tokens = reported_tokens(usage)
    if user_id is None or tokens is None:
        return
    day = today()
    try:
        with Session(bind=bind) as session:
            _ensure_row(session, user_id, day)
            session.execute(
                update(AIUsage)
                .where(AIUsage.user_id == user_id, AIUsage.day == day)
                .values(tokens=AIUsage.tokens + tokens)
            )
            session.commit()
    except Exception as e:
        logger.error(f"Could not count the AI tokens of user {user_id}: {e!r}")


# Reading


@dataclass
class Usage:
    articles_today: int = 0
    tokens_today: int = 0
    articles_30_days: int = 0
    tokens_30_days: int = 0


def usage_by_user(db: Session, user_ids: list[int] | None = None) -> dict[int, Usage]:
    """Usage today and over the last 30 days, per user who used the AI."""
    day = today()
    first = day - timedelta(days=USAGE_DAYS - 1)
    query = (
        select(
            AIUsage.user_id,
            func.sum(AIUsage.articles),
            func.sum(AIUsage.tokens),
        )
        .where(AIUsage.day >= first, AIUsage.day <= day)
        .group_by(AIUsage.user_id)
    )
    todays = select(AIUsage.user_id, AIUsage.articles, AIUsage.tokens).where(
        AIUsage.day == day
    )
    if user_ids is not None:
        query = query.where(AIUsage.user_id.in_(user_ids))
        todays = todays.where(AIUsage.user_id.in_(user_ids))

    result: dict[int, Usage] = {}
    for user_id, articles, tokens in db.execute(query):
        result[user_id] = Usage(
            articles_30_days=int(articles or 0), tokens_30_days=int(tokens or 0)
        )
    for user_id, articles, tokens in db.execute(todays):
        usage = result.setdefault(user_id, Usage())
        usage.articles_today = articles
        usage.tokens_today = tokens
    return result


def usage_today(db: Session, user_id: int) -> Usage:
    return usage_by_user(db, [user_id]).get(user_id, Usage())


def limit_reached(db: Session, user_id: int) -> bool:
    """Whether the AI rates no more articles for this user today."""
    limit = daily_limit(db, user_id)
    if limit is None:
        return False
    return usage_today(db, user_id).articles_today >= limit
