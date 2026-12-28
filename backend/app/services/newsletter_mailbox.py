"""Reading the instance's newsletter mailbox over IMAP (always encrypted).

Every few minutes: every email addressed to a personal newsletter address is
given to its reader(s) and then deleted from the mailbox. An email for an
unknown or inactive reader's address is deleted and stored nowhere. Emails
not addressed to a Curio address are left untouched (read without marking
them seen). Runs in a worker thread with its own database session.
"""

import imaplib
import logging
import re
import socket
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.core.config import settings
from app.services import newsletters, system_status
from app.services.newsletter_content import (
    message_from_bytes,
    parse_email,
    recipient_addresses,
)

logger = logging.getLogger(__name__)

MAX_EMAILS_PER_CHECK = 200
MAX_EMAIL_BYTES = 10 * 1024 * 1024
TIMEOUT = 30  # seconds
STARTTLS_PORT = 143


class MailboxError(Exception):
    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


@dataclass
class CheckResult:
    # Readers who got new articles (to rate them right away)
    readers_with_articles: set[int] = field(default_factory=set)
    held: int = 0
    stored: int = 0
    deleted: int = 0


def classify_error(error: BaseException) -> str:
    if isinstance(error, MailboxError):
        return error.kind
    if isinstance(error, ssl.SSLError):
        return system_status.MAILBOX_ENCRYPTION_FAILED
    if isinstance(error, (socket.timeout, TimeoutError, ConnectionError, OSError)):
        return system_status.MAILBOX_UNREACHABLE
    if isinstance(error, imaplib.IMAP4.abort):
        return system_status.MAILBOX_UNREACHABLE
    return system_status.MAILBOX_OTHER


def connect() -> imaplib.IMAP4:
    """A logged-in connection with the folder selected; never unencrypted."""
    host = settings.NEWSLETTER_IMAP_HOST.strip()
    port = settings.NEWSLETTER_IMAP_PORT
    context = ssl.create_default_context()
    if port == STARTTLS_PORT:
        conn = imaplib.IMAP4(host, port, timeout=TIMEOUT)
        try:
            conn.starttls(ssl_context=context)
        except (imaplib.IMAP4.error, ssl.SSLError) as e:
            _close(conn)
            raise MailboxError(system_status.MAILBOX_ENCRYPTION_FAILED) from e
    else:
        conn = imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=TIMEOUT)
    try:
        conn.login(settings.NEWSLETTER_IMAP_USER, settings.NEWSLETTER_IMAP_PASSWORD)
    except imaplib.IMAP4.error as e:
        _close(conn)
        raise MailboxError(system_status.MAILBOX_LOGIN_REFUSED) from e
    folder = settings.NEWSLETTER_IMAP_FOLDER or "INBOX"
    try:
        result, _ = conn.select(_quoted(folder))
    except imaplib.IMAP4.error as e:
        _close(conn)
        raise MailboxError(system_status.MAILBOX_FOLDER_MISSING) from e
    if result != "OK":
        _close(conn)
        raise MailboxError(system_status.MAILBOX_FOLDER_MISSING)
    return conn


def _quoted(folder: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9._/-]+", folder):
        return folder
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _close(conn) -> None:
    try:
        conn.logout()
    except Exception:
        pass


def _fetched(data) -> tuple[bytes, int | None]:
    """The literal and the RFC822.SIZE of a UID FETCH answer."""
    for part in data or []:
        if isinstance(part, tuple) and len(part) == 2:
            head = part[0].decode("ascii", "replace") if part[0] else ""
            size = re.search(r"RFC822\.SIZE (\d+)", head)
            return part[1] or b"", int(size.group(1)) if size else None
    return b"", None


def check_mailbox(
    db: Session, connect_to: Callable[[], imaplib.IMAP4] = connect
) -> CheckResult:
    """One check of the mailbox. Raises on a mailbox problem."""
    result = CheckResult()
    readers = newsletters.active_tokens(db)
    conn = connect_to()
    try:
        status, data = conn.uid("SEARCH", None, "ALL")
        if status != "OK":
            raise MailboxError(system_status.MAILBOX_OTHER)
        uids = (data[0] or b"").split()[:MAX_EMAILS_PER_CHECK]
        to_delete: list[bytes] = []
        for uid in uids:
            status, data = conn.uid("FETCH", uid, "(RFC822.SIZE BODY.PEEK[HEADER])")
            if status != "OK":
                continue
            header, size = _fetched(data)
            tokens = newsletters.tokens_in(
                *recipient_addresses(message_from_bytes(header))
            )
            if not tokens:
                continue  # Not for Curio: left as it is
            known = sorted({readers[t] for t in tokens if t in readers})
            if known and (size is None or size <= MAX_EMAIL_BYTES):
                status, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
                raw, _ = _fetched(data)
                if status != "OK" or not raw:
                    continue
                if not _deliver(db, known, raw, result):
                    continue  # Kept in the mailbox; tried again next time
            elif known:
                logger.warning(
                    f"Deleted a newsletter email over {MAX_EMAIL_BYTES} bytes"
                )
            to_delete.append(uid)
        for uid in to_delete:
            conn.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
        if to_delete:
            conn.expunge()
        result.deleted = len(to_delete)
    finally:
        _close(conn)
    return result


def _deliver(db: Session, user_ids: list[int], raw: bytes, result: CheckResult) -> bool:
    """Store one email for each of its readers; False when it could not be."""
    try:
        parsed = parse_email(raw)
        outcomes = {
            user_id: newsletters.deliver(db, user_id, raw, parsed)
            for user_id in user_ids
        }
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Could not store a newsletter email: {e!r}")
        return False
    for user_id, outcome in outcomes.items():
        if outcome == newsletters.STORED:
            result.stored += 1
            result.readers_with_articles.add(user_id)
        elif outcome == newsletters.HELD:
            result.held += 1
    return True


def check_and_record(
    db: Session, connect_to: Callable[[], imaplib.IMAP4] = connect
) -> CheckResult | None:
    """A check whose outcome lands in the system status (kind of problem only).

    Also discards waiting emails past their time."""
    try:
        newsletters.prune_held(db)
    except Exception as e:
        db.rollback()
        logger.error(f"Could not discard old waiting emails: {e!r}")
    try:
        result = check_mailbox(db, connect_to)
    except Exception as e:
        db.rollback()
        kind = classify_error(e)
        logger.error(f"Newsletter mailbox check failed ({kind}): {e!r}")
        system_status.record_mailbox_failure(db, kind)
        return None
    system_status.record_mailbox_success(db)
    if result.stored or result.held or result.deleted:
        logger.info(
            f"Newsletter mailbox: {result.stored} issues stored, {result.held} "
            f"emails waiting, {result.deleted} emails removed from the mailbox"
        )
    return result
