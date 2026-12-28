"""
Duplicate detection service using embeddings and cosine similarity.

Embeddings are generated from the combination of article title and LLM summary,
providing better semantic matching than title-only comparison. This helps catch:
- Same story with different headlines
- Rewrites and paraphrased versions
- Content from multiple sources covering the same event
"""

import copy
import json
import logging
from collections.abc import Mapping
from datetime import timedelta

from sqlalchemy import and_
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.models.article import Article
from app.services.llm_client import create_embedding_client
from app.services.source_preference import preference_of, source_preferences

logger = logging.getLogger(__name__)


def lead_key(a: Article, preferences: Mapping[int, int] | None = None) -> tuple:
    """Which article leads a group of duplicates: the highest key wins.

    Not locked behind a paywall for the reader, then the reader's preference
    for its source (``source_preferences``), then relevance score (desc),
    published date (asc), created date (asc). Without preferences, or between
    sources the reader likes equally, the order is score and dates alone.
    """
    return (
        not a.is_paywalled,
        preference_of(a, preferences),
        a.relevance_score or 0.0,
        -(a.published_date.timestamp() if a.published_date else float("inf")),
        -(a.created_at.timestamp() if a.created_at else float("inf")),
    )


def repick_leads_for_user(db: Session, user_id: int, days_back: int = 7) -> int:
    """Choose the lead of the reader's groups of duplicates again.

    Needed when a subscription changes which articles are locked for the
    reader, and before a newspaper is put together, since what the reader
    opened and voted down changes which sources they prefer. Groups with an
    article that already appeared in a newspaper keep their lead, so a story
    does not change or show twice on a page being read.
    Returns the number of groups that got a new lead.
    """
    since = utcnow() - timedelta(days=days_back)
    duplicates = (
        db.query(Article)
        .filter(
            Article.user_id == user_id,
            Article.is_duplicate.is_(True),
            Article.duplicate_of_id.isnot(None),
            Article.created_at >= since,
        )
        .all()
    )
    groups: dict[int, list[Article]] = {}
    for article in duplicates:
        groups.setdefault(article.duplicate_of_id, []).append(article)
    if not groups:
        return 0

    leads = {
        a.id: a
        for a in db.query(Article)
        .filter(Article.user_id == user_id, Article.id.in_(groups.keys()))
        .all()
    }
    preferences = source_preferences(db, user_id)
    changed = 0
    for lead_id, members in groups.items():
        lead = leads.get(lead_id)
        if lead is None or lead.is_duplicate:
            continue
        if any(a.newspaper_appearances for a in [lead, *members]):
            continue
        best = max([lead, *members], key=lambda a: lead_key(a, preferences))
        if best is lead:
            continue
        for article in [lead, *members]:
            if article is best:
                article.is_duplicate = False
                article.duplicate_of_id = None
            else:
                article.is_duplicate = True
                article.duplicate_of_id = best.id
        changed += 1
        logger.info(f"Article {best.id} now leads the group of article {lead_id}")
    if changed:
        db.commit()
    return changed


class DuplicateDetector:
    """Service for detecting duplicate articles using embedding-based similarity."""

    def __init__(self, db: Session):
        self.db = db
        self.client = create_embedding_client()
        self.embedding_model = settings.EMBEDDING_MODEL
        self.similarity_threshold = settings.DUPLICATE_SIMILARITY_THRESHOLD

    def with_session(self, db: Session) -> "DuplicateDetector":
        """The same detector (and embedding client) working in another session."""
        detector = copy.copy(self)
        detector.db = db
        return detector

    def _build_embedding_text(self, article: Article) -> str:
        """
        Build the text to be embedded for an article.

        The neutral English line about the subject comes first: it is the same
        kind of text whatever the article's language, so stories match across
        languages. Articles without one (processed before it existed, or when
        the AI did not give one) use their title and summary.
        """
        if article.subject_en and article.subject_en.strip():
            return article.subject_en.strip()

        parts = [article.title]

        # Prefer LLM summary (more concise and semantic), fall back to original summary
        summary = article.llm_summary or article.summary
        if summary:
            # Truncate summary to avoid overly long embeddings (keep it focused)
            max_summary_length = 500
            if len(summary) > max_summary_length:
                summary = summary[:max_summary_length] + "..."
            parts.append(summary)

        return ". ".join(parts)

    async def generate_embedding(self, text: str) -> list[float] | None:
        """
        Generate embedding for a text using the configured embedding provider.

        Args:
            text: Text to generate embedding for (title + summary)

        Returns:
            List of floats representing the embedding vector, or None on error
        """
        try:
            response = await self.client.embeddings.create(
                model=self.embedding_model, input=text
            )
            embedding = response.data[0].embedding
            logger.info(
                f"Generated embedding for text: '{text[:80]}...' "
                f"(model: {self.embedding_model}, dims: {len(embedding)})"
            )
            return embedding
        except Exception as e:
            logger.error(f"Failed to generate embedding: {e}")
            return None

    def find_similar_articles(
        self, article: Article, days_back: int = 1
    ) -> list[tuple[Article, float]]:
        """
        Find articles similar to the given article based on content embedding.

        The embedding is generated from the article's title and LLM summary,
        providing better semantic matching than title-only comparison.

        Args:
            article: Article to find duplicates for
            days_back: Only check articles from this many days back

        Returns:
            List of tuples (similar_article, similarity_score) above threshold
        """
        if article.title_embedding is None or (
            isinstance(article.title_embedding, str)
            and not article.title_embedding.strip()
        ):
            logger.warning(
                f"Article {article.id} has no embedding, cannot find duplicates"
            )
            return []

        # Calculate date threshold
        date_threshold = utcnow() - timedelta(days=days_back)

        # Articles of the same reader (never another user's), same timeframe,
        # with embeddings. Members of a story count too: matching any article
        # of a story joins that story.
        candidates = (
            self.db.query(Article)
            .filter(
                and_(
                    Article.user_id == article.user_id,
                    Article.id != article.id,
                    Article.created_at >= date_threshold,
                    Article.title_embedding.isnot(None),
                )
            )
            .all()
        )

        if not candidates:
            logger.info(
                f"No candidate articles found for duplicate detection (article {article.id})"
            )
            return []

        # Calculate cosine similarity using manual calculation
        similar_articles = []

        # Parse article embedding once - handle string, list, or numpy array
        if isinstance(article.title_embedding, str):
            article_embedding = json.loads(article.title_embedding)
        elif hasattr(article.title_embedding, "tolist"):
            # numpy array
            article_embedding = article.title_embedding.tolist()
        else:
            article_embedding = article.title_embedding

        for candidate in candidates:
            try:
                # Skip if candidate has no embedding
                if candidate.title_embedding is None or (
                    isinstance(candidate.title_embedding, str)
                    and not candidate.title_embedding.strip()
                ):
                    continue

                # Parse candidate embedding - handle string, list, or numpy array
                if isinstance(candidate.title_embedding, str):
                    candidate_embedding = json.loads(candidate.title_embedding)
                elif hasattr(candidate.title_embedding, "tolist"):
                    # numpy array
                    candidate_embedding = candidate.title_embedding.tolist()
                else:
                    candidate_embedding = candidate.title_embedding

                similarity = self._cosine_similarity(
                    article_embedding, candidate_embedding
                )

                if similarity >= self.similarity_threshold:
                    similar_articles.append((candidate, similarity))
                    logger.info(
                        f"Found similar article: '{candidate.title[:50]}...' "
                        f"(similarity: {similarity:.3f})"
                    )
            except Exception as e:
                logger.error(
                    f"Error calculating similarity for candidate {candidate.id}: {e}"
                )

        # Sort by similarity (highest first)
        similar_articles.sort(key=lambda x: x[1], reverse=True)

        return similar_articles

    def _cosine_similarity(self, vec1: list[float], vec2: list[float]) -> float:
        """
        Calculate cosine similarity between two vectors.

        Args:
            vec1: First embedding vector
            vec2: Second embedding vector

        Returns:
            Cosine similarity score (0-1)
        """
        import math

        if not vec1 or not vec2 or len(vec1) != len(vec2):
            return 0.0

        dot_product = sum(a * b for a, b in zip(vec1, vec2, strict=True))
        magnitude1 = math.sqrt(sum(a * a for a in vec1))
        magnitude2 = math.sqrt(sum(b * b for b in vec2))

        if magnitude1 == 0 or magnitude2 == 0:
            return 0.0

        return dot_product / (magnitude1 * magnitude2)

    def mark_as_duplicate(
        self, duplicate_article: Article, original_article: Article
    ) -> None:
        """
        Mark an article as a member of the story whose root is another article.

        Args:
            duplicate_article: Article to mark as duplicate
            original_article: Root of the story
        """
        duplicate_article.is_duplicate = True
        duplicate_article.duplicate_of_id = original_article.id
        self.db.commit()

        logger.info(
            f"Marked article {duplicate_article.id} ('{duplicate_article.title[:50]}...') "
            f"as duplicate of article {original_article.id} ('{original_article.title[:50]}...')"
        )

    def _story_members(self, user_id: int, story_ids: set[int]) -> list[Article]:
        """Every article of the reader's stories with these ids."""
        if not story_ids:
            return []
        return (
            self.db.query(Article)
            .filter(
                Article.user_id == user_id,
                (Article.id.in_(story_ids)) | (Article.duplicate_of_id.in_(story_ids)),
            )
            .all()
        )

    def join_story(self, article: Article, matches: list[Article]) -> Article:
        """Put the article and the stories of its matches into one flat story.

        The best article (``lead_key``) becomes the root and every other
        article points straight at it. A story the reader dismissed stays
        dismissed with the articles that join it. Returns the root.
        """
        story_ids = {article.story_id, *(m.story_id for m in matches)}
        members = {a.id: a for a in self._story_members(article.user_id, story_ids)}
        members[article.id] = article
        for match in matches:
            members.setdefault(match.id, match)
        # Only the reader's own articles, whatever the links say
        group = [a for a in members.values() if a.user_id == article.user_id]

        preferences = source_preferences(self.db, article.user_id)
        root = max(group, key=lambda a: lead_key(a, preferences))
        dismissed = any(a.is_dismissed for a in group)
        for member in group:
            if member is root:
                member.is_duplicate = False
                member.duplicate_of_id = None
            else:
                member.is_duplicate = True
                member.duplicate_of_id = root.id
            if dismissed:
                member.is_dismissed = True
        self.db.commit()

        logger.info(
            f"Article {article.id} is in the story of article {root.id} "
            f"({len(group)} articles)"
        )
        return root

    async def process_article_for_duplicates(self, article: Article) -> Article | None:
        """
        Process an article to detect and mark duplicates.

        1. Generates the embedding (English subject line, or title + summary)
        2. Finds similar articles of the same reader
        3. Joins the article and the stories of all matches into one story

        Args:
            article: Article to process

        Returns:
            The root of the story if this article is not its root, None otherwise
        """
        if not self.embedding_model:
            logger.debug("Embeddings are turned off, skipping duplicate detection")
            return None

        # Generate embedding if not present
        if article.title_embedding is None or (
            isinstance(article.title_embedding, str)
            and not article.title_embedding.strip()
        ):
            embedding_text = self._build_embedding_text(article)
            embedding = await self.generate_embedding(embedding_text)
            if embedding:
                # Store as JSON string
                article.title_embedding = json.dumps(embedding)
                self.db.commit()
                logger.debug(
                    f"Article {article.id}: Generated embedding "
                    f"({len(embedding_text)} chars)"
                )
            else:
                logger.error(f"Could not generate embedding for article {article.id}")
                return None

        # Find similar articles
        similar_articles = self.find_similar_articles(article)

        if not similar_articles:
            logger.debug(f"No duplicates found for article {article.id}")
            return None

        root = self.join_story(article, [a for a, _ in similar_articles])
        return root if root.id != article.id else None

    def _select_best_original(
        self, article: Article, similar_articles: list[tuple[Article, float]]
    ) -> Article:
        """
        Select which article should be considered the "original" among duplicates.

        Priority:
        1. Free, or from a source the reader subscribes to, before paywalled
        2. From the source the reader prefers
        3. Highest relevance score
        4. Earliest published date
        5. Earliest created date

        Args:
            article: The new article being checked
            similar_articles: List of (article, similarity) tuples

        Returns:
            The article that should be considered the original
        """
        # Include the current article in consideration
        all_articles = [article] + [a for a, _ in similar_articles]

        preferences = source_preferences(self.db, article.user_id)
        best_article = max(all_articles, key=lambda a: lead_key(a, preferences))

        logger.info(
            f"Selected article {best_article.id} (score: {best_article.relevance_score}) "
            f"as best among {len(all_articles)} duplicates"
        )

        return best_article

    async def reprocess_duplicates_for_user(
        self, user_id: int, days_back: int = 7
    ) -> int:
        """
        Reprocess all articles for a user to detect duplicates.
        Useful for bulk processing or fixing existing data.

        Args:
            user_id: User ID to process articles for
            days_back: Process articles from this many days back

        Returns:
            Number of duplicates found and marked
        """
        date_threshold = utcnow() - timedelta(days=days_back)

        # Get all articles for user in timeframe, ordered by created_at
        articles = (
            self.db.query(Article)
            .filter(
                and_(
                    Article.user_id == user_id,
                    Article.created_at >= date_threshold,
                    Article.is_duplicate.is_(False),
                )
            )
            .order_by(Article.created_at)
            .all()
        )

        duplicates_found = 0

        for article in articles:
            original = await self.process_article_for_duplicates(article)
            if original:
                duplicates_found += 1

        logger.info(
            f"Reprocessed {len(articles)} articles for user {user_id}, "
            f"found {duplicates_found} duplicates"
        )

        return duplicates_found
