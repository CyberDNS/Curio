"""Tests for the image folder bookkeeping during feed updates."""

import asyncio
import hashlib
import logging
import os
import pathlib
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core.config import settings
from app.models.article import Article
from app.models.feed import Feed
from app.models.saved_article import SavedArticle
from app.services import image_storage
from app.services.article_cleanup import ArticleCleanupService
from app.services.rss_fetcher import RSSFetcher
from tests.discovery_web import requested_url

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01"
IMAGE_SIZE = 1000


def jpeg(seed: str, size: int = IMAGE_SIZE) -> bytes:
    body = JPEG + seed.encode()
    return body + b"\0" * (size - len(body))


def feed_xml(name: str, images_per_item: list[list[str]]) -> str:
    items = []
    for i, images in enumerate(images_per_item):
        tags = "".join(f'<img src="{url}">' for url in images)
        items.append(
            f"<item><title>{name} {i}</title>"
            f"<link>https://news.example.com/{name}/{i}</link>"
            f"<description><![CDATA[<p>text</p>{tags}]]></description>"
            "<pubDate>Mon, 01 Jan 2024 12:00:00 GMT</pubDate></item>"
        )
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        f"<title>{name}</title>{''.join(items)}</channel></rss>"
    )


def stored_name(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest() + ".jpg"


def put_image(directory: pathlib.Path, url: str, age_days: float) -> str:
    """A previously downloaded image with its sidecar."""
    name = stored_name(url)
    (directory / name).write_bytes(jpeg(url))
    (directory / (name + ".meta")).write_text(url)
    mtime = time.time() - age_days * 86400
    for path in (directory / name, directory / (name + ".meta")):
        os.utime(path, (mtime, mtime))
    return name


@pytest.fixture
def images_dir(tmp_path, monkeypatch) -> pathlib.Path:
    monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
    directory = tmp_path / "images"
    directory.mkdir()
    return directory


@pytest.fixture
def web(monkeypatch, fake_dns):
    """Serve feeds and images from dicts through an httpx.MockTransport."""
    feeds: dict[str, str] = {}
    images: dict[str, bytes] = {}
    state = {"delay": 0.0, "in_flight": 0, "max_in_flight": 0}

    async def respond(request: httpx.Request) -> httpx.Response:
        url = requested_url(request)
        if url in feeds:
            state["in_flight"] += 1
            state["max_in_flight"] = max(state["max_in_flight"], state["in_flight"])
            await asyncio.sleep(state["delay"])
            state["in_flight"] -= 1
            body = feeds[url]
            if body == "fail":
                return httpx.Response(500)
            return httpx.Response(200, text=body)
        # Images are fetched from the resolved address with a Host header
        url = f"{request.url.scheme}://{request.headers['host']}{request.url.raw_path.decode()}"
        if url in images:
            return httpx.Response(
                200, headers={"content-type": "image/jpeg"}, content=images[url]
            )
        return httpx.Response(404)

    real_client = httpx.AsyncClient

    def client(*args, **kwargs):
        return real_client(*args, transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    # Image hosts of the tests resolve to a public address
    for host in (
        "img.example.com",
        "old.example.com",
        *(f"{name}.example.com" for name in ("a", "b", "c", "d", "e", "news")),
    ):
        fake_dns[host] = ["93.184.216.34"]
    return feeds, images, state


def add_feed(db, user, url: str) -> Feed:
    feed = Feed(user_id=user.id, url=url, is_active=True)
    db.add(feed)
    db.commit()
    return feed


def add_article(db, user, link: str, image_urls: list[str], saved=False, age=0):
    article = Article(
        user_id=user.id,
        title=link,
        link=link,
        image_urls=image_urls,
        published_date=datetime.now(UTC) - timedelta(days=age),
    )
    db.add(article)
    db.commit()
    if saved:
        db.add(SavedArticle(user_id=user.id, article_id=article.id))
        db.commit()
    return article


def assert_no_missing_local_images(db, directory: pathlib.Path):
    for (urls,) in db.query(Article.image_urls).all():
        for url in urls or []:
            name = image_storage.local_image_name(url)
            if name:
                assert (directory / name).exists(), url


@pytest.mark.asyncio
async def test_folder_is_listed_once_per_run(
    db_session, test_user, images_dir, web, monkeypatch
):
    feeds, images, _ = web
    for i in range(30):
        put_image(images_dir, f"https://old.example.com/{i}.jpg", age_days=1)
    rows = []
    for i in range(10):
        urls = [f"https://img.example.com/{i}-{j}.jpg" for j in range(3)]
        images.update({u: jpeg(u) for u in urls})
        rows.append(urls)
    feeds["https://a.example.com/rss"] = feed_xml("a", rows)
    feed = add_feed(db_session, test_user, "https://a.example.com/rss")

    listings = []
    real_scandir = os.scandir
    monkeypatch.setattr(
        image_storage.os,
        "scandir",
        lambda path: listings.append(path) or real_scandir(path),
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("the image folder must not be walked per image")

    for name in ("glob", "rglob", "walk"):
        monkeypatch.setattr(pathlib.Path, name, forbidden)
    monkeypatch.setattr(os, "listdir", forbidden)

    count = (await RSSFetcher(db_session).fetch_single_feed(feed)).new_articles

    assert count == 10
    assert len(listings) == 1
    assert len(list(images_dir.iterdir())) == 30 * 2 + 30 * 2
    for article in db_session.query(Article).all():
        assert all(u.startswith("/media/images/") for u in article.image_urls)


@pytest.mark.asyncio
async def test_slow_folder_does_not_block_the_app(
    db_session, test_user, images_dir, web, monkeypatch
):
    feeds, images, _ = web
    images["https://img.example.com/x.jpg"] = jpeg("x")
    feeds["https://a.example.com/rss"] = feed_xml(
        "a", [["https://img.example.com/x.jpg"]]
    )
    feed = add_feed(db_session, test_user, "https://a.example.com/rss")

    real_scandir = os.scandir

    def slow_scandir(path):
        time.sleep(0.5)  # a slow network share
        return real_scandir(path)

    monkeypatch.setattr(image_storage.os, "scandir", slow_scandir)

    ticks = 0

    async def other_requests():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker = asyncio.create_task(other_requests())
    try:
        await RSSFetcher(db_session).fetch_single_feed(feed)
    finally:
        ticker.cancel()

    assert ticks >= 10


@pytest.mark.asyncio
async def test_slow_file_type_check_does_not_block_the_app(
    db_session, test_user, images_dir, web, monkeypatch
):
    from app.services import safe_image_fetch

    feeds, images, _ = web
    urls = [f"https://img.example.com/{i}.jpg" for i in range(3)]
    images.update({u: jpeg(u) for u in urls})
    feeds["https://a.example.com/rss"] = feed_xml("a", [urls])
    feed = add_feed(db_session, test_user, "https://a.example.com/rss")

    real_from_buffer = safe_image_fetch.magic.from_buffer

    def slow_from_buffer(*args, **kwargs):
        time.sleep(0.2)  # a slow libmagic
        return real_from_buffer(*args, **kwargs)

    monkeypatch.setattr(safe_image_fetch.magic, "from_buffer", slow_from_buffer)

    ticks = 0

    async def other_requests():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker = asyncio.create_task(other_requests())
    try:
        count = (await RSSFetcher(db_session).fetch_single_feed(feed)).new_articles
    finally:
        ticker.cancel()

    assert count == 1
    article = db_session.query(Article).filter_by(feed_id=feed.id).one()
    assert all(u.startswith("/media/images/") for u in article.image_urls)
    assert ticks >= 20


@pytest.mark.asyncio
async def test_feeds_are_fetched_in_parallel_and_a_failing_feed_loses_nothing(
    db_session, test_user, images_dir, web, monkeypatch
):
    feeds, images, state = web
    state["delay"] = 0.05
    monkeypatch.setattr(settings, "FEED_FETCH_CONCURRENCY", 3)
    for name in "abcde":
        url = f"https://{name}.example.com/rss"
        img = f"https://img.example.com/{name}.jpg"
        images[img] = jpeg(img)
        feeds[url] = feed_xml(name, [[img], [img], []])
        add_feed(db_session, test_user, url)
    feeds["https://c.example.com/rss"] = "fail"
    # The same article in two feeds is stored once
    feeds["https://e.example.com/rss"] = feeds["https://d.example.com/rss"]

    count = await RSSFetcher(db_session).fetch_all_feeds()

    assert state["max_in_flight"] == 3
    stored = db_session.query(Article).all()
    assert count == len(stored) == 9  # a, b and d with 3 articles each
    assert {a.link.split("/")[3] for a in stored} == {"a", "b", "d"}
    assert_no_missing_local_images(db_session, images_dir)


@pytest.mark.asyncio
async def test_full_folder_makes_room_and_keeps_saved_articles_images(
    db_session, test_user, images_dir, web, monkeypatch
):
    feeds, images, _ = web
    saved_url = "https://old.example.com/saved.jpg"
    kept_url = "https://old.example.com/kept.jpg"
    orphan_url = "https://old.example.com/orphan.jpg"
    saved = put_image(images_dir, saved_url, age_days=30)
    kept = put_image(images_dir, kept_url, age_days=20)
    orphan = put_image(images_dir, orphan_url, age_days=1)
    add_article(
        db_session, test_user, "https://n/saved", [f"/media/images/{saved}"], saved=True
    )
    kept_article = add_article(
        db_session, test_user, "https://n/kept", [f"/media/images/{kept}"]
    )
    # Room for about three images with their sidecars
    monkeypatch.setattr(settings, "MAX_TOTAL_STORAGE", 3500)

    new_urls = ["https://img.example.com/new1.jpg", "https://img.example.com/new2.jpg"]
    images.update({u: jpeg(u) for u in new_urls})
    feeds["https://a.example.com/rss"] = feed_xml("a", [new_urls])
    feed = add_feed(db_session, test_user, "https://a.example.com/rss")

    count = (await RSSFetcher(db_session).fetch_single_feed(feed)).new_articles

    assert count == 1
    new_article = db_session.query(Article).filter_by(feed_id=feed.id).one()
    assert new_article.image_urls == [
        f"/media/images/{stored_name(u)}" for u in new_urls
    ]
    names = {p.name for p in images_dir.iterdir()}
    assert saved in names and saved + ".meta" in names
    assert orphan not in names and orphan + ".meta" not in names
    assert kept not in names and kept + ".meta" not in names
    db_session.refresh(kept_article)
    assert kept_article.image_urls == [kept_url]
    assert_no_missing_local_images(db_session, images_dir)
    assert sum(p.stat().st_size for p in images_dir.iterdir()) <= 3500


@pytest.mark.asyncio
async def test_folder_full_of_saved_images_skips_new_downloads(
    db_session, test_user, images_dir, web, monkeypatch, caplog
):
    feeds, images, _ = web
    names = [
        put_image(images_dir, f"https://old.example.com/{i}.jpg", 5) for i in range(3)
    ]
    add_article(
        db_session,
        test_user,
        "https://n/saved",
        [f"/media/images/{n}" for n in names],
        saved=True,
    )
    monkeypatch.setattr(settings, "MAX_TOTAL_STORAGE", 3500)
    new_url = "https://img.example.com/new.jpg"
    images[new_url] = jpeg(new_url)
    feeds["https://a.example.com/rss"] = feed_xml("a", [[new_url]])
    feed = add_feed(db_session, test_user, "https://a.example.com/rss")

    with caplog.at_level(logging.WARNING):
        count = (await RSSFetcher(db_session).fetch_single_feed(feed)).new_articles

    assert count == 1
    new_article = db_session.query(Article).filter_by(feed_id=feed.id).one()
    assert new_article.image_urls == [new_url]
    assert len(list(images_dir.iterdir())) == 6
    assert "Image storage is full" in caplog.text


def test_hourly_cleanup_deletes_images_of_removed_articles(
    db_session, test_user, images_dir
):
    old = put_image(images_dir, "https://old.example.com/old.jpg", 10)
    shared = put_image(images_dir, "https://old.example.com/shared.jpg", 10)
    add_article(
        db_session,
        test_user,
        "https://n/old",
        [f"/media/images/{old}", f"/media/images/{shared}", "https://cdn/x.jpg"],
        age=10,
    )
    add_article(db_session, test_user, "https://n/new", [f"/media/images/{shared}"])

    result = ArticleCleanupService(db_session).cleanup_old_articles(days_to_keep=8)

    assert result["deleted_articles"] == 1
    assert result["cleaned_images"] == 1
    assert {p.name for p in images_dir.iterdir()} == {shared, shared + ".meta"}


def test_cleanup_without_candidates_keeps_images_in_use(
    db_session, test_user, images_dir
):
    used = put_image(images_dir, "https://old.example.com/used.jpg", 10)
    unused = put_image(images_dir, "https://old.example.com/unused.jpg", 10)
    add_article(db_session, test_user, "https://n/a", [f"/media/images/{used}"])
    service = ArticleCleanupService(db_session)

    assert service.cleanup_old_articles(days_to_keep=8)["cleaned_images"] == 0
    assert service.cleanup_orphaned_images([]) == 0
    assert len(list(images_dir.iterdir())) == 4

    # A full scan removes only what no article uses
    assert service.cleanup_orphaned_images() == 1
    assert {p.name for p in images_dir.iterdir()} == {used, used + ".meta"}
    assert unused not in {p.name for p in images_dir.iterdir()}


@pytest.mark.asyncio
async def test_cache_hit_during_slow_eviction_never_points_at_a_deleted_file(
    db_session, images_dir, web, monkeypatch
):
    _, images, _ = web
    victim_url = "https://old.example.com/victim.jpg"
    images[victim_url] = jpeg(victim_url)
    victim = put_image(images_dir, victim_url, age_days=10)
    put_image(images_dir, "https://old.example.com/other.jpg", age_days=1)
    monkeypatch.setattr(settings, "MAX_TOTAL_STORAGE", 2500)

    loop = asyncio.get_running_loop()
    deleting = asyncio.Event()
    real_delete = image_storage.delete_image_files

    def slow_delete(directory, names):
        loop.call_soon_threadsafe(deleting.set)
        time.sleep(0.3)  # a slow network share
        return real_delete(directory, names)

    monkeypatch.setattr(image_storage, "delete_image_files", slow_delete)

    fetcher = RSSFetcher(db_session)
    storage = await fetcher._get_storage()
    new_url = "https://img.example.com/new.jpg"
    # Another feed saves an image; that evicts the oldest one, the victim
    saving = asyncio.create_task(
        storage.save(stored_name(new_url), jpeg(new_url), new_url)
    )
    await deleting.wait()

    # Meanwhile this feed's article uses the victim's image
    async with httpx.AsyncClient() as client:
        result = await fetcher._download_image(victim_url, client)
    assert await saving

    assert result in (victim_url, None) or (
        (images_dir / image_storage.local_image_name(result)).exists()
    )
    assert result == f"/media/images/{victim}"  # downloaded again after the delete
