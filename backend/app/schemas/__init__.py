from app.schemas.article import Article, ArticleCreate, ArticleUpdate
from app.schemas.category import Category, CategoryCreate, CategoryUpdate
from app.schemas.feed import Feed, FeedCreate, FeedUpdate
from app.schemas.newspaper import (
    Newspaper,
    NewspaperCreate,
    NewspaperStructure,
    NewspaperUpdate,
)
from app.schemas.saved_article import (
    SavedArticle,
    SavedArticleCreate,
    SavedArticleUpdateTags,
    SavedArticleWithArticle,
    Tag,
    TagCreate,
)
from app.schemas.settings import UserSettings, UserSettingsCreate, UserSettingsUpdate

__all__ = [
    "Feed",
    "FeedCreate",
    "FeedUpdate",
    "Article",
    "ArticleCreate",
    "ArticleUpdate",
    "Category",
    "CategoryCreate",
    "CategoryUpdate",
    "UserSettings",
    "UserSettingsCreate",
    "UserSettingsUpdate",
    "Newspaper",
    "NewspaperCreate",
    "NewspaperUpdate",
    "NewspaperStructure",
    "SavedArticle",
    "SavedArticleCreate",
    "SavedArticleUpdateTags",
    "SavedArticleWithArticle",
    "Tag",
    "TagCreate",
]
