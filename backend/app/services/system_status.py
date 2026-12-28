"""Persisted state of the AI provider and the image storage.

Only the kind of a problem is stored, never the provider's answer, URL or key:
the details stay in the log.
"""

from collections import Counter

import openai
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.system_status import SystemStatus

STATUS_ID = 1

# Kinds of AI provider failure, in plain words for the operator
AI_KEY_REJECTED = "key_rejected"
AI_MODEL_UNAVAILABLE = "model_unavailable"
AI_RATE_LIMITED = "rate_limited"
AI_UNREACHABLE = "unreachable"
AI_OTHER = "other"


# Kinds of newsletter mailbox failure
MAILBOX_LOGIN_REFUSED = "login_refused"
MAILBOX_UNREACHABLE = "unreachable"
MAILBOX_FOLDER_MISSING = "folder_missing"
MAILBOX_ENCRYPTION_FAILED = "encryption_failed"
MAILBOX_OTHER = "other"


def get_status(db: Session) -> SystemStatus:
    """The status row; created on first use."""
    status = db.get(SystemStatus, STATUS_ID)
    if status is None:
        status = SystemStatus(id=STATUS_ID)
        db.add(status)
        db.flush()
    return status


def classify_ai_error(error: BaseException) -> str:
    """Map an exception of the openai SDK to a kind of failure."""
    if isinstance(error, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return AI_KEY_REJECTED
    if isinstance(error, openai.NotFoundError):
        return AI_MODEL_UNAVAILABLE
    if isinstance(error, openai.BadRequestError):
        # Some providers answer an unknown or retired model with 400
        code = str(getattr(error, "code", "") or "")
        message = str(getattr(error, "message", "") or "").lower()
        if code == "model_not_found" or "model" in message:
            return AI_MODEL_UNAVAILABLE
        return AI_OTHER
    if isinstance(error, openai.RateLimitError):
        return AI_RATE_LIMITED
    if isinstance(error, (openai.APIConnectionError, openai.InternalServerError)):
        return AI_UNREACHABLE
    return AI_OTHER


def record_ai_success(db: Session) -> None:
    status = get_status(db)
    status.ai_last_success_at = utcnow()
    status.ai_failing_since = None
    db.commit()


def record_ai_failure(db: Session, errors: list[BaseException]) -> None:
    """Record a run in which every AI call failed; the most frequent kind counts."""
    kinds = Counter(classify_ai_error(error) for error in errors)
    status = get_status(db)
    now = utcnow()
    status.ai_last_error_kind = kinds.most_common(1)[0][0]
    status.ai_last_error_at = now
    if status.ai_failing_since is None:
        status.ai_failing_since = now
    db.commit()


def record_storage_state(bind, full: bool) -> None:
    """Record whether image downloads are refused because the storage is full.

    Uses its own session and commits, so that a rollback in the caller's
    session cannot lose it.
    """
    with Session(bind=bind) as db:
        status = get_status(db)
        if not full:
            status.storage_full_since = None
        elif status.storage_full_since is None:
            status.storage_full_since = utcnow()
        db.commit()


def record_mailbox_success(db: Session) -> None:
    status = get_status(db)
    status.mailbox_last_success_at = utcnow()
    status.mailbox_last_error_kind = None
    status.mailbox_failing_since = None
    db.commit()


def record_mailbox_failure(db: Session, kind: str) -> None:
    """Record a failed mailbox check; only its kind, never the server's answer."""
    status = get_status(db)
    now = utcnow()
    status.mailbox_last_error_kind = kind
    status.mailbox_last_error_at = now
    if status.mailbox_failing_since is None:
        status.mailbox_failing_since = now
    db.commit()
