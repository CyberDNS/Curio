"""Administrators: who they are, managing users, sign-up approval, instance actions."""

import importlib.util
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, text

from app.api.endpoints import admin, auth
from app.core.auth import create_access_token, create_refresh_token
from app.core.clock import utcnow
from app.core.config import settings
from app.models.article import Article
from app.models.category import Category
from app.models.feed import Feed
from app.models.newspaper import Newspaper
from app.models.saved_article import SavedArticle, Tag
from app.models.settings import UserSettings
from app.models.user import User, UserState
from app.services import users as user_service
from app.services.llm_processor import LLMProcessor
from app.services.newspaper_generator import NewspaperGenerator
from app.services.rss_fetcher import FeedFetchResult, RSSFetcher


@pytest.fixture(autouse=True)
def no_admin_list(monkeypatch):
    """Without OPERATOR_EMAILS the oldest active user is administrator."""
    monkeypatch.setattr(settings, "OPERATOR_EMAILS", "")


@pytest.fixture
def other_user(db_session, test_user) -> User:
    """A normal user who signed up after the administrator."""
    user = User(
        email="reader@example.com",
        sub="reader-1",
        name="Reader",
        created_at=test_user.created_at + timedelta(days=1),
    )
    db_session.add(user)
    db_session.commit()
    return user


def sign_in_as(client, user: User):
    client.cookies.set("auth_token", create_access_token(data={"sub": user.id}))
    return client


def admin_routes():
    for route in admin.router.routes:
        assert isinstance(route, APIRoute)
        for method in route.methods:
            yield method, "/api/admin" + route.path.replace("{user_id}", "1")


class TestWhoIsAdministrator:
    def test_oldest_active_user_without_a_list(self, db_session, test_user, other_user):
        assert user_service.is_admin(db_session, test_user)
        assert not user_service.is_admin(db_session, other_user)

    def test_single_user_instance_has_an_administrator(self, db_session, test_user):
        assert user_service.admin_ids(db_session) == {test_user.id}

    def test_next_oldest_when_the_first_is_deactivated(
        self, db_session, test_user, other_user
    ):
        test_user.state = UserState.DEACTIVATED
        db_session.commit()
        assert user_service.admin_ids(db_session) == {other_user.id}

    def test_list_decides_when_set(
        self, db_session, test_user, other_user, monkeypatch
    ):
        monkeypatch.setattr(settings, "OPERATOR_EMAILS", "reader@example.com")
        other_user.is_admin = True  # set at sign-in from the list
        db_session.commit()
        assert user_service.admin_ids(db_session) == {other_user.id}
        assert not user_service.is_admin(db_session, test_user)

    def test_list_without_signed_in_admin_has_no_fallback(
        self, db_session, test_user, monkeypatch
    ):
        monkeypatch.setattr(settings, "OPERATOR_EMAILS", "boss@example.com")
        assert user_service.admin_ids(db_session) == set()

    def test_me_tells_the_frontend(self, client, test_user, other_user):
        assert sign_in_as(client, test_user).get("/api/auth/me").json()["is_admin"]
        assert not sign_in_as(client, other_user).get("/api/auth/me").json()["is_admin"]


class TestAdminRoutesAreGuarded:
    @pytest.mark.parametrize("method,path", list(admin_routes()))
    def test_normal_user_gets_403(self, client, other_user, method, path):
        sign_in_as(client, other_user)
        body = {"mode": "open"} if method == "PUT" else None
        assert client.request(method, path, json=body).status_code == 403

    @pytest.mark.parametrize("method,path", list(admin_routes()))
    def test_anonymous_gets_401(self, client, method, path):
        assert client.request(method, path).status_code == 401

    @pytest.mark.parametrize("state", [UserState.PENDING, UserState.DEACTIVATED])
    def test_inactive_administrator_is_refused(
        self, client, db_session, test_user, state
    ):
        sign_in_as(client, test_user)
        test_user.state = state
        db_session.commit()
        assert client.get("/api/admin/users").status_code == 403


class TestUserList:
    def test_lists_everyone_with_state_and_last_sign_in(
        self, client, test_user, other_user
    ):
        body = sign_in_as(client, test_user).get("/api/admin/users").json()
        assert [u["email"] for u in body] == ["test@example.com", "reader@example.com"]
        me, reader = body
        assert me["is_admin"] and me["is_me"] and me["state"] == "active"
        assert not reader["is_admin"] and not reader["is_me"]
        assert "last_login" in reader and "created_at" in reader


class TestDeactivation:
    def test_loses_access_at_the_next_request(
        self, client, db_session, test_user, other_user
    ):
        reader = sign_in_as(client, other_user)
        assert reader.get("/api/auth/me").status_code == 200

        other_user.state = UserState.DEACTIVATED
        db_session.commit()

        response = reader.get("/api/auth/me")
        assert response.status_code == 403
        assert response.json()["detail"] == "account_deactivated"

    def test_admin_deactivates_and_refresh_fails(
        self, client, db_session, test_user, other_user
    ):
        response = sign_in_as(client, test_user).post(
            f"/api/admin/users/{other_user.id}/deactivate"
        )
        assert response.status_code == 200
        assert response.json()["state"] == "deactivated"

        client.cookies.clear()
        client.cookies.set(
            "refresh_token", create_refresh_token(data={"sub": other_user.id})
        )
        response = client.post("/api/auth/refresh")
        assert response.status_code == 403
        assert response.json()["detail"] == "account_deactivated"
        assert "auth_token" not in response.cookies

    def test_reactivate(self, client, db_session, test_user, other_user):
        other_user.state = UserState.DEACTIVATED
        db_session.commit()
        response = sign_in_as(client, test_user).post(
            f"/api/admin/users/{other_user.id}/reactivate"
        )
        assert response.json()["state"] == "active"
        assert sign_in_as(client, other_user).get("/api/auth/me").status_code == 200

    @pytest.mark.parametrize("action", ["deactivate", "approve", "reactivate"])
    def test_admin_cannot_change_themselves(self, client, test_user, action):
        response = sign_in_as(client, test_user).post(
            f"/api/admin/users/{test_user.id}/{action}"
        )
        assert response.status_code == 409

    def test_admin_cannot_delete_themselves(self, client, db_session, test_user):
        response = sign_in_as(client, test_user).delete(
            f"/api/admin/users/{test_user.id}"
        )
        assert response.status_code == 409
        assert db_session.get(User, test_user.id) is not None

    def test_cannot_deactivate_another_administrator(
        self, client, db_session, test_user, other_user, monkeypatch
    ):
        monkeypatch.setattr(
            settings, "OPERATOR_EMAILS", "test@example.com,reader@example.com"
        )
        test_user.is_admin = other_user.is_admin = True
        db_session.commit()
        response = sign_in_as(client, test_user).post(
            f"/api/admin/users/{other_user.id}/deactivate"
        )
        assert response.status_code == 409

    def test_reactivating_an_older_user_would_hand_over_the_role(
        self, client, db_session, test_user, other_user
    ):
        """The admin (oldest active) cannot make an older account admin instead."""
        test_user.state = UserState.DEACTIVATED
        db_session.commit()
        response = sign_in_as(client, other_user).post(
            f"/api/admin/users/{test_user.id}/reactivate"
        )
        assert response.status_code == 409
        db_session.expire_all()
        assert db_session.get(User, test_user.id).state == UserState.DEACTIVATED


@pytest.fixture
def provider():
    with (
        patch.object(auth.oauth, "oidc") as oidc,
        patch.object(auth, "DEV_MODE_ENABLED", False),
    ):
        yield oidc


def callback(client, provider, sub, email):
    provider.authorize_access_token = AsyncMock(
        return_value={"userinfo": {"sub": sub, "email": email, "name": "N"}}
    )
    return client.get("/api/auth/callback", follow_redirects=False)


class TestSignInCallback:
    def test_deactivated_user_gets_no_session(
        self, client, db_session, test_user, other_user, provider
    ):
        other_user.state = UserState.DEACTIVATED
        db_session.commit()
        response = callback(client, provider, "reader-1", "reader@example.com")
        assert response.status_code in (302, 307)
        assert response.headers["location"].endswith("/login?error=deactivated")
        assert not response.cookies.get("auth_token")
        assert not response.cookies.get("refresh_token")

    def test_open_sign_up_creates_active_users(
        self, client, db_session, test_user, provider
    ):
        response = callback(client, provider, "new-1", "new@example.com")
        assert response.cookies.get("auth_token")
        user = db_session.query(User).filter(User.sub == "new-1").one()
        assert user.state == UserState.ACTIVE
        assert user.last_login is not None

    def test_approval_mode_makes_new_users_wait(
        self, client, db_session, test_user, provider
    ):
        user_service.set_signup_mode(db_session, user_service.SIGNUP_APPROVAL)
        response = callback(client, provider, "new-1", "new@example.com")
        assert response.headers["location"].endswith("/login?error=pending")
        assert not response.cookies.get("auth_token")
        user = db_session.query(User).filter(User.sub == "new-1").one()
        assert user.state == UserState.PENDING
        assert user.last_login is None

        # Signing in again changes nothing until an administrator approves
        response = callback(client, provider, "new-1", "new@example.com")
        assert response.headers["location"].endswith("/login?error=pending")

        sign_in_as(client, test_user).post(f"/api/admin/users/{user.id}/approve")
        client.cookies.clear()
        response = callback(client, provider, "new-1", "new@example.com")
        assert response.cookies.get("auth_token")

    def test_listed_administrator_never_waits(
        self, client, db_session, test_user, provider, monkeypatch
    ):
        monkeypatch.setattr(settings, "OPERATOR_EMAILS", "boss@example.com")
        user_service.set_signup_mode(db_session, user_service.SIGNUP_APPROVAL)
        response = callback(client, provider, "boss-1", "Boss@example.com")
        assert response.cookies.get("auth_token")
        user = db_session.query(User).filter(User.sub == "boss-1").one()
        assert user.is_admin and user.state == UserState.ACTIVE

    def test_first_user_of_an_instance_never_waits(self, client, db_session, provider):
        user_service.set_signup_mode(db_session, user_service.SIGNUP_APPROVAL)
        response = callback(client, provider, "first", "first@example.com")
        assert response.cookies.get("auth_token")

    def test_pending_user_has_no_access_with_an_old_token(
        self, client, db_session, test_user, other_user
    ):
        other_user.state = UserState.PENDING
        db_session.commit()
        response = sign_in_as(client, other_user).get("/api/articles")
        assert response.status_code == 403
        assert response.json()["detail"] == "account_pending"


class TestSignUpSetting:
    def test_default_is_open_and_admin_changes_it(self, client, test_user):
        sign_in_as(client, test_user)
        assert client.get("/api/admin/signup").json() == {"mode": "open"}
        assert client.put("/api/admin/signup", json={"mode": "approval"}).json() == {
            "mode": "approval"
        }
        assert client.get("/api/admin/signup").json() == {"mode": "approval"}

    def test_unknown_mode_is_refused(self, client, test_user):
        response = sign_in_as(client, test_user).put(
            "/api/admin/signup", json={"mode": "nobody"}
        )
        assert response.status_code == 422


def add_data(db_session, user: User, prefix: str, images: list[str]) -> Article:
    """Feeds, categories, articles, saved articles, tags, newspapers, settings."""
    feed = Feed(user_id=user.id, url=f"https://{prefix}.example.com/feed")
    category = Category(user_id=user.id, name=prefix, slug=prefix)
    db_session.add_all([feed, category])
    db_session.flush()
    article = Article(
        user_id=user.id,
        feed_id=feed.id,
        category_id=category.id,
        title="A",
        link=f"https://{prefix}.example.com/a",
        image_urls=images,
    )
    db_session.add(article)
    db_session.flush()
    duplicate = Article(
        user_id=user.id,
        feed_id=feed.id,
        title="B",
        link=f"https://{prefix}.example.com/b",
        duplicate_of_id=article.id,
    )
    tag = Tag(user_id=user.id, name=prefix)
    saved = SavedArticle(user_id=user.id, article_id=article.id)
    saved.tags.append(tag)
    db_session.add_all(
        [
            duplicate,
            tag,
            saved,
            Newspaper(user_id=user.id, date=date.today(), structure={"today": []}),
            UserSettings(user_id=user.id, key="llm_prompt", value=prefix),
        ]
    )
    db_session.commit()
    return article


def rows_of(db_session, user_id: int) -> dict[str, int]:
    return {
        model.__tablename__: db_session.query(model)
        .filter(model.user_id == user_id)
        .count()
        for model in (
            Feed,
            Category,
            Article,
            SavedArticle,
            Tag,
            Newspaper,
            UserSettings,
        )
    }


class TestDeleteUser:
    @pytest.fixture
    def media(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        directory = tmp_path / "images"
        directory.mkdir()
        for name in ("shared.jpg", "own.jpg", "keep.jpg"):
            (directory / name).write_bytes(b"x")
        return directory

    def test_removes_everything_of_the_user_only(
        self, client, db_session, test_user, other_user, media
    ):
        add_data(
            db_session,
            other_user,
            "reader",
            ["/media/images/shared.jpg", "/media/images/own.jpg"],
        )
        add_data(
            db_session,
            test_user,
            "admin",
            ["/media/images/shared.jpg", "/media/images/keep.jpg"],
        )
        before = rows_of(db_session, test_user.id)
        reader_id = other_user.id

        response = sign_in_as(client, test_user).delete(f"/api/admin/users/{reader_id}")
        assert response.status_code == 200, response.text
        assert response.json()["details"] == {
            "deleted_articles": 2,
            "cleaned_images": 1,
        }

        db_session.expire_all()
        assert db_session.get(User, reader_id) is None
        assert set(rows_of(db_session, reader_id).values()) == {0}
        assert rows_of(db_session, test_user.id) == before
        assert sorted(p.name for p in media.iterdir()) == ["keep.jpg", "shared.jpg"]

    def test_deleted_user_loses_access_at_once(
        self, client, db_session, test_user, other_user
    ):
        reader_token = create_access_token(data={"sub": other_user.id})
        sign_in_as(client, test_user).delete(f"/api/admin/users/{other_user.id}")
        client.cookies.set("auth_token", reader_token)
        assert client.get("/api/auth/me").status_code == 401

    def test_reject_a_pending_user(self, client, db_session, test_user, other_user):
        other_user.state = UserState.PENDING
        db_session.commit()
        response = sign_in_as(client, test_user).delete(
            f"/api/admin/users/{other_user.id}"
        )
        assert response.status_code == 200
        assert db_session.query(User).count() == 1


class TestInactiveUsersCauseNoWork:
    @pytest.fixture
    def three_users(self, db_session, test_user, other_user):
        pending = User(
            email="p@example.com", sub="p", state=UserState.PENDING, name="P"
        )
        other_user.state = UserState.DEACTIVATED
        db_session.add(pending)
        db_session.commit()
        for user in (test_user, other_user, pending):
            db_session.add(Feed(user_id=user.id, url=f"https://f/{user.id}"))
            db_session.add(
                Article(user_id=user.id, title="T", link=f"https://a/{user.id}")
            )
        db_session.commit()
        return test_user, other_user, pending

    async def test_fetch_skips_their_feeds(self, db_session, three_users):
        fetcher = RSSFetcher(db_session)
        with patch.object(fetcher, "_fetch_feeds", AsyncMock(return_value=[])) as fetch:
            await fetcher.fetch_all_feeds()
        feeds = fetch.call_args.args[0]
        assert [f.user_id for f in feeds] == [three_users[0].id]

    def test_rating_skips_their_articles(self, db_session, three_users):
        processor = LLMProcessor(db_session)
        waiting = processor._waiting_article_ids(None, None)
        assert list(waiting) == [three_users[0].id]

    async def test_newspapers_skip_them(self, db_session, three_users):
        generator = NewspaperGenerator(db_session)
        with patch.object(
            generator, "generate_newspaper_for_user", AsyncMock()
        ) as generate:
            await generator.generate_newspapers_for_all_users()
        assert [c.args[0] for c in generate.call_args_list] == [three_users[0].id]


class TestInstanceActions:
    def test_cleanup_reports_what_it_did(self, client, db_session, test_user):
        old = utcnow() - timedelta(days=30)
        db_session.add(
            Article(
                user_id=test_user.id, title="Old", link="https://o", published_date=old
            )
        )
        db_session.commit()
        response = sign_in_as(client, test_user).post("/api/admin/actions/cleanup")
        assert response.status_code == 200
        assert response.json()["details"] == {
            "deleted_articles": 1,
            "cleaned_images": 0,
        }
        assert "Deleted 1 articles" in response.json()["message"]

    def test_fetch_all_reports_and_continues_in_the_background(self, client, test_user):
        results = [FeedFetchResult(new_articles=3), FeedFetchResult(error="HTTP 404")]
        with (
            patch.object(
                RSSFetcher,
                "fetch_feeds_of_active_users",
                AsyncMock(return_value=results),
            ),
            patch.object(admin, "rate_and_generate_for_all_users", AsyncMock()) as bg,
        ):
            response = sign_in_as(client, test_user).post(
                "/api/admin/actions/fetch-all"
            )
        assert response.status_code == 200
        assert response.json()["details"] == {
            "feeds": 2,
            "new_articles": 3,
            "failed_feeds": 1,
        }
        bg.assert_awaited_once()


def load_migration():
    path = next(
        (Path(__file__).parent.parent / "alembic" / "versions").glob(
            "*_user_states_and_administrators.py"
        )
    )
    spec = importlib.util.spec_from_file_location("user_states_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_keeps_users_and_their_flags(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine(f"sqlite:///{tmp_path / 'curio.db'}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR, "
                "is_active BOOLEAN, is_operator BOOLEAN NOT NULL DEFAULT 0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO users VALUES (1, 'a@x', 1, 0), (2, 'b@x', 0, 0), "
                "(3, 'c@x', NULL, 1)"
            )
        )
        with Operations.context(MigrationContext.configure(conn)):
            load_migration().upgrade()
        rows = conn.execute(
            text("SELECT id, state, is_admin FROM users ORDER BY id")
        ).all()
        assert (
            conn.execute(text("SELECT COUNT(*) FROM instance_settings")).scalar() == 0
        )
    assert [tuple(r) for r in rows] == [
        (1, "active", 0),
        (2, "deactivated", 0),
        (3, "active", 1),
    ]
    engine.dispose()
