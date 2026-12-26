"""Bookkeeping for the downloaded image folder.

The folder is listed once per fetch run; after that a running total is kept in
memory. When a new image would go over MAX_TOTAL_STORAGE, old images make room:
first those no article uses, then the oldest others. Images of saved articles
are never removed. All file access runs in a worker thread so the event loop
stays free.
"""

import asyncio
import logging
import os
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.article import Article
from app.models.saved_article import SavedArticle

logger = logging.getLogger(__name__)

IMAGE_URL_PREFIX = "/media/images/"
META_SUFFIX = ".meta"
# Eviction frees space down to this share of the limit, so that the next
# images do not each trigger another eviction.
EVICT_TO_RATIO = 0.9

_LOCAL_PREFIXES = (IMAGE_URL_PREFIX, "/api" + IMAGE_URL_PREFIX)


def images_dir() -> Path:
    return Path(settings.MEDIA_ROOT) / "images"


def local_image_name(url: str | None) -> str | None:
    """File name of a locally stored image URL, or None for other URLs."""
    if not url:
        return None
    for prefix in _LOCAL_PREFIXES:
        if url.startswith(prefix):
            name = url[len(prefix) :]
            if name and "/" not in name and name not in (".", ".."):
                return name
    return None


def image_references(db: Session) -> tuple[dict[str, list[int]], set[str]]:
    """Which articles use which local image, and which images saved articles need.

    Looked up in Python: a JSON column has no portable "contains" query.
    """
    saved_ids = {
        article_id
        for (article_id,) in db.query(SavedArticle.article_id).distinct().all()
    }
    references: dict[str, list[int]] = defaultdict(list)
    protected: set[str] = set()
    for article_id, urls in db.query(Article.id, Article.image_urls).all():
        for url in urls or []:
            name = local_image_name(url)
            if name:
                references[name].append(article_id)
                if article_id in saved_ids:
                    protected.add(name)
    return references, protected


def list_image_files(directory: Path) -> dict[str, os.stat_result]:
    """List the folder once: file name -> stat. Blocking, run it in a thread."""
    files: dict[str, os.stat_result] = {}
    if not directory.is_dir():
        return files
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.is_file(follow_symlinks=False):
                files[entry.name] = entry.stat(follow_symlinks=False)
    return files


def delete_image_files(directory: Path, names: list[str]) -> dict[str, str | None]:
    """Delete images with their .meta sidecar. Blocking, run it in a thread.

    Returns the deleted names, each with the original URL from its sidecar
    (None when the sidecar is missing).
    """
    deleted: dict[str, str | None] = {}
    for name in names:
        path = directory / name
        meta = directory / (name + META_SUFFIX)
        try:
            original_url = meta.read_text().strip() or None
        except OSError:
            original_url = None
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            logger.error(f"Failed to delete image {path}: {e}")
            continue
        try:
            meta.unlink(missing_ok=True)
        except OSError as e:
            logger.warning(f"Failed to delete {meta}: {e}")
        deleted[name] = original_url
    return deleted


@dataclass
class _File:
    size: int
    mtime: float


class ImageStorage:
    """The image folder during one fetch run."""

    def __init__(self, db: Session, max_total: int | None = None):
        self.db = db
        self.directory = images_dir()
        self.max_total = settings.MAX_TOTAL_STORAGE if max_total is None else max_total
        self.total = 0
        # Set when only images of saved articles are left and nothing can be
        # removed; later downloads in this run are skipped right away.
        self.full = False
        self._files: dict[str, _File] = {}
        # Images handed out during this run; articles about to be stored use them.
        self._in_use: set[str] = set()
        self._lock = asyncio.Lock()

    async def load(self) -> None:
        """List the folder once, off the event loop."""
        await asyncio.to_thread(self.directory.mkdir, parents=True, exist_ok=True)
        listing = await asyncio.to_thread(list_image_files, self.directory)
        self._files = {
            name: _File(st.st_size, st.st_mtime) for name, st in listing.items()
        }
        self.total = sum(f.size for f in self._files.values())

    def has(self, name: str) -> bool:
        return name in self._files

    def is_in_use(self, name: str) -> bool:
        return name in self._in_use

    def claim(self, name: str) -> bool:
        """Use a cached image: True if it is there, and then it is kept.

        Runs without an await, so eviction can't take the image in between.
        """
        if name not in self._files:
            return False
        self._in_use.add(name)
        return True

    def release(self, name: str) -> None:
        self._in_use.discard(name)

    async def original_url(self, name: str) -> str | None:
        """The URL stored in an image's sidecar, or None without one."""
        if not self.has(name + META_SUFFIX):
            return None
        path = self.directory / (name + META_SUFFIX)
        try:
            text = await asyncio.to_thread(path.read_text)
        except OSError:
            return None
        return text.strip()

    async def save(self, name: str, content: bytes, original_url: str) -> bool:
        """Write an image and its sidecar, making room first if needed.

        Returns False when the image does not fit and nothing can be removed.
        """
        meta_name = name + META_SUFFIX
        meta = original_url.encode()

        async with self._lock:
            # Under the lock: an eviction may just have removed the old file.
            replaced = sum(
                self._files[n].size for n in (name, meta_name) if n in self._files
            )
            needed = len(content) + len(meta) - replaced
            if not await self._make_room(needed):
                return False
            self.total += needed  # reserve before writing
            self._in_use.add(name)

        try:
            await asyncio.to_thread(self._write, name, content, meta_name, meta)
        except Exception:
            self.total -= needed
            raise
        now = time.time()
        self._files[name] = _File(len(content), now)
        self._files[meta_name] = _File(len(meta), now)
        return True

    def _write(self, name: str, content: bytes, meta_name: str, meta: bytes):
        (self.directory / name).write_bytes(content)
        (self.directory / meta_name).write_bytes(meta)

    async def _make_room(self, needed: int) -> bool:
        if self.total + needed <= self.max_total:
            return True
        if self.full or needed > self.max_total:
            return False
        target = max(int(self.max_total * EVICT_TO_RATIO) - needed, 0)
        await self._evict(target)
        if self.total + needed <= self.max_total:
            return True
        self.full = True
        return False

    async def _evict(self, target_total: int) -> None:
        """Delete images until the folder holds at most target_total bytes."""
        references, protected = image_references(self.db)
        candidates = [
            name
            for name in self._files
            if not name.endswith(META_SUFFIX)
            and name not in self._in_use
            and name not in protected
        ]
        # Unused images first, then the oldest.
        candidates.sort(key=lambda n: (n in references, self._files[n].mtime))

        victims: list[str] = []
        projected = self.total
        for name in candidates:
            if projected <= target_total:
                break
            victims.append(name)
            projected -= self._size_with_meta(name)
        if not victims:
            return

        # Take the victims out of the listing before the (slow) delete, so no
        # feed finds them as cached while they are being deleted.
        removed = {
            n: self._files.pop(n)
            for name in victims
            for n in (name, name + META_SUFFIX)
            if n in self._files
        }
        deleted = await asyncio.to_thread(delete_image_files, self.directory, victims)
        for name in victims:
            for n in (name, name + META_SUFFIX):
                if n not in removed:
                    continue
                if name in deleted:
                    self.total -= removed[n].size
                else:
                    # Not deleted: the file is still there
                    self._files.setdefault(n, removed[n])

        repointed = self._fall_back_to_original_urls(deleted, references)
        logger.info(
            f"Image storage limit reached: removed {len(deleted)} old images, "
            f"{repointed} articles now use the images' original addresses"
        )

    def _size_with_meta(self, name: str) -> int:
        return sum(
            self._files[n].size for n in (name, name + META_SUFFIX) if n in self._files
        )

    def _fall_back_to_original_urls(
        self, deleted: dict[str, str | None], references: dict[str, list[int]]
    ) -> int:
        """Point articles that used deleted images at the original URLs."""
        article_ids = {i for name in deleted for i in references.get(name, [])}
        if not article_ids:
            return 0
        articles = self.db.query(Article).filter(Article.id.in_(article_ids)).all()
        for article in articles:
            urls = []
            for url in article.image_urls or []:
                name = local_image_name(url)
                if name in deleted:
                    # Without a sidecar there is no address to fall back to.
                    url = deleted[name]
                if url and url not in urls:
                    urls.append(url)
            article.image_urls = urls
        try:
            self.db.commit()
        except Exception as e:
            logger.error(f"Failed to update articles of removed images: {e}")
            self.db.rollback()
            return 0
        return len(articles)
