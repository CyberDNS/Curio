"""The one reader of single-user mode, and handing it over to a login provider."""

import logging

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth_mode import AuthMode
from app.core.clock import utcnow
from app.models.user import User, UserState

logger = logging.getLogger(__name__)

# Subject identifier of a reader created by single-user mode. No login provider
# issues it, so it marks the reader the first administrator to sign in takes over.
READER_SUB = "curio:single-user-reader"
# .invalid is reserved and never a real address
READER_EMAIL = "reader@single-user.invalid"
READER_NAME = "Reader"


class TooManyUsers(Exception):
    def __init__(self, count: int):
        self.count = count
        super().__init__(
            f"Single-user mode cannot start: this Curio has {count} users, and "
            "without sign-in every visitor would read the newspaper of one of "
            "them. Keep the login provider configured (remove SINGLE_USER_MODE), "
            "or delete the other users in Settings > Users first, so that "
            "exactly one is left."
        )


def prepare_reader(db: Session) -> User:
    """Make sure there is exactly one user, an active administrator. Commits.

    An empty instance gets a new reader; a single existing user becomes the
    reader with all their data. More users: TooManyUsers.
    """
    count = db.scalar(select(func.count()).select_from(User)) or 0
    if count > 1:
        raise TooManyUsers(count)
    reader = db.scalars(select(User)).first()
    if reader is None:
        reader = User(
            sub=READER_SUB,
            email=READER_EMAIL,
            name=READER_NAME,
            picture="",
            preferred_username="",
            state=UserState.ACTIVE,
            is_admin=True,
            last_login=utcnow(),
        )
        db.add(reader)
        logger.info("Single-user mode: created the reader")
    else:
        if reader.state != UserState.ACTIVE or not reader.is_admin:
            logger.info(
                f"Single-user mode: user {reader.id} is the reader, "
                "active and administrator"
            )
        reader.state = UserState.ACTIVE
        reader.is_admin = True
    db.commit()
    db.refresh(reader)
    return reader


def current_reader(db: Session) -> User:
    """The reader every request acts as in single-user mode."""
    users = db.scalars(select(User).order_by(User.id).limit(2)).all()
    if len(users) > 1:
        # The start makes sure of one user; never pick one of several
        logger.error("Single-user mode: the database has several users")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Single-user mode needs exactly one user",
        )
    if not users:
        return prepare_reader(db)
    reader = users[0]
    if reader.state != UserState.ACTIVE or not reader.is_admin:
        reader.state = UserState.ACTIVE
        reader.is_admin = True
        db.commit()
    return reader


def reader_to_take_over(db: Session) -> User | None:
    """The reader single-user mode created, while nobody has taken it over."""
    return db.scalars(select(User).where(User.sub == READER_SUB)).first()


SINGLE_USER_WARNING = (
    "\n" + "=" * 78 + "\n"
    "SINGLE-USER MODE: Curio runs without sign-in.\n"
    "   Everybody who can reach this address can read and change everything,\n"
    "   including personal feed addresses and settings, and can cause AI costs.\n"
    "   Use it only in your home network or behind a proxy that does its own\n"
    "   sign-in, never directly on the internet.\n" + "=" * 78
)


def prepare_sign_in(mode: AuthMode, db: Session) -> None:
    """Check at start how readers sign in, and log it. Raises RuntimeError
    when Curio must not start."""
    reason = mode.refusal()
    if reason:
        logger.critical(f"Curio cannot start: {reason}")
        raise RuntimeError(reason)
    if mode.single_user_ignored:
        logger.warning(
            "SINGLE_USER_MODE is ignored: a login provider is configured, so "
            "readers sign in. Remove SINGLE_USER_MODE to silence this."
        )
    if mode.single_user:
        try:
            prepare_reader(db)
        except TooManyUsers as e:
            logger.critical(str(e))
            raise RuntimeError(str(e)) from e
        logger.warning(SINGLE_USER_WARNING)
    if mode.dev:
        logger.warning(
            "\n" + "=" * 80 + "\n"
            "⚠️  SECURITY WARNING: DEV_MODE IS ENABLED\n"
            "   Authentication is bypassed - any user can access the application\n"
            "   This mode should NEVER be used in production!\n" + "=" * 80 + "\n"
        )
