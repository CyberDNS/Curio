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
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import timedelta

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.models.article import Article, with_texts
from app.services import ai_usage
from app.services.llm_client import create_embedding_client
from app.services.source_preference import preference_of, source_preferences
from app.services.story_updates import ArticleText

logger = logging.getLogger(__name__)

# How many days back a new article is matched with the reader's stories. A
# story that develops a few days after the reader saw it is still the same
# story, so this is longer than the newspaper's day.
STORY_WINDOW_DAYS = 3

# How many articles of a story the AI sees when it tells an update from a
# repeat: the best of the story's current part
MAX_COMPARED_ARTICLES = 4

# Tells whether a new article adds something substantially new to what the
# reader already saw of a story: True for an update, False for a repeat (also
# when it cannot tell).
UpdateJudge = Callable[[ArticleText, list[ArticleText]], Awaitable[bool]]


def newest_update(members: Iterable[Article]) -> Article | None:
    """The article that last brought a story back as an update, if any."""
    updates = [a for a in members if a.update_of_id is not None]
    return max(updates, key=lambda a: a.update_of_id) if updates else None


def current_part(members: Iterable[Article]) -> list[Article]:
    """The articles of a story from its newest update on.

    A story that came back as an update keeps its earlier articles as members,
    but only the update and the articles that joined after it lead the story
    and decide whether the reader has seen it. Without updates: all of them.
    An update points to the newest article its story had when it came (see
    ``Article.update_of_id``): every article up to that one is earlier.
    """
    members = list(members)
    update = newest_update(members)
    if update is None:
        return members
    return [a for a in members if a is update or a.id > update.update_of_id]


def earlier_ids(members: Iterable[Article]) -> set[int]:
    """The ids of a story's earlier articles: those before its newest update."""
    members = list(members)
    current = {a.id for a in current_part(members)}
    return {a.id for a in members if a.id not in current}


def seen_articles(members: Iterable[Article]) -> list[Article]:
    """The articles of a story's current part that the reader opened or
    dismissed; empty when the reader has not seen the story (yet)."""
    return [a for a in current_part(members) if a.is_read or a.is_dismissed]


def seen_before_update(members: Iterable[Article]) -> Article | None:
    """What the reader saw of a story before its newest update: the earlier
    article they opened or dismissed that was on a newspaper last. None for a
    story without updates."""
    members = list(members)
    update = newest_update(members)
    if update is None:
        return None
    earlier = [a for a in members if a.id in earlier_ids(members)]
    seen = [a for a in earlier if a.is_read or a.is_dismissed]
    if seen:
        return max(
            seen,
            key=lambda a: (max(a.newspaper_appearances or {}, default=""), a.id),
        )
    return next((a for a in earlier if a.id == update.update_of_id), None)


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


def _chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _groups_not_in_a_newspaper(
    db: Session, user_id: int, since
) -> dict[int, list[int]]:
    """The reader's groups with a member added since ``since`` of which none
    of those members appeared in a newspaper yet: the lead's id with the ids
    of those members. Only these groups may still change their lead (the
    lead itself is checked when it is loaded).

    Worked out from indexes, without reading the rows of the articles: most
    groups were in a newspaper already. An article that appeared was changed
    when it did, so of the members added since ``since`` only those changed
    since then can have appeared.
    """
    # All members with the time they came, from the index on the members of
    # a story; the time is compared here, since given to the database it
    # makes SQLite read the rows of all recent articles instead
    groups: dict[int, list[int]] = {}
    for member_id, lead_id, created_at in db.execute(
        select(Article.id, Article.duplicate_of_id, Article.created_at).where(
            Article.user_id == user_id, Article.duplicate_of_id.isnot(None)
        )
    ):
        if created_at is not None and created_at >= since:
            groups.setdefault(lead_id, []).append(member_id)
    if not groups:
        return {}
    appeared = {
        article_id
        for article_id, appearances in db.execute(
            select(Article.id, Article.newspaper_appearances).where(
                Article.user_id == user_id, Article.updated_at >= since
            )
        )
        if appearances
    }
    return {
        lead_id: member_ids
        for lead_id, member_ids in groups.items()
        if lead_id not in appeared and appeared.isdisjoint(member_ids)
    }


def repick_leads_for_user(
    db: Session,
    user_id: int,
    days_back: int = 7,
    preferences: Mapping[int, int] | None = None,
) -> int:
    """Choose the lead of the reader's groups of duplicates again.

    Needed when a subscription changes which articles are locked for the
    reader, and before a newspaper is put together, since what the reader
    opened and voted down changes which sources they prefer. Groups with an
    article that already appeared in a newspaper keep their lead, so a story
    does not change or show twice on a page being read.
    ``preferences`` are the reader's ``source_preferences`` when the caller
    has them already. Returns the number of groups that got a new lead.
    """
    since = utcnow() - timedelta(days=days_back)
    open_groups = _groups_not_in_a_newspaper(db, user_id, since)
    if not open_groups:
        return 0
    # The open groups' members and leads, in one statement
    ids = sorted({i for lead_id, ids in open_groups.items() for i in (lead_id, *ids)})
    loaded: dict[int, Article] = {}
    for chunk in _chunks(ids, 500):
        for a in (
            db.query(Article)
            .filter(Article.user_id == user_id, Article.id.in_(chunk))
            .all()
        ):
            loaded[a.id] = a
    leads = {lead_id: loaded.get(lead_id) for lead_id in open_groups}
    groups: dict[int, list[Article]] = {}
    for lead_id, member_ids in open_groups.items():
        members = [
            loaded[i]
            for i in member_ids
            if i in loaded
            and loaded[i].is_duplicate
            and loaded[i].duplicate_of_id == lead_id
        ]
        if members:
            groups[lead_id] = members
    if preferences is None:
        preferences = source_preferences(db, user_id)
    changed = 0
    for lead_id, members in groups.items():
        lead = leads.get(lead_id)
        if lead is None or lead.is_duplicate:
            continue
        if any(a.newspaper_appearances for a in [lead, *members]):
            continue
        best = max(
            current_part([lead, *members]), key=lambda a: lead_key(a, preferences)
        )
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

    async def generate_embedding(
        self, text: str, user_id: int | None = None
    ) -> list[float] | None:
        """
        Generate embedding for a text using the configured embedding provider.

        Args:
            text: Text to generate embedding for (title + summary)
            user_id: The user whose AI usage the call counts for

        Returns:
            List of floats representing the embedding vector, or None on error
        """
        try:
            response = await self.client.embeddings.create(
                model=self.embedding_model, input=text
            )
            ai_usage.record_tokens(
                self.db.get_bind(), user_id, getattr(response, "usage", None)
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
            .options(*with_texts(Article.title_embedding))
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

    def _group(self, article: Article, matches: list[Article]) -> list[Article]:
        """The article and every article of the stories of its matches."""
        story_ids = {article.story_id, *(m.story_id for m in matches)}
        members = {a.id: a for a in self._story_members(article.user_id, story_ids)}
        members[article.id] = article
        for match in matches:
            members.setdefault(match.id, match)
        # Only the reader's own articles, whatever the links say
        return [a for a in members.values() if a.user_id == article.user_id]

    def join_story(self, article: Article, matches: list[Article]) -> Article:
        """Put the article and the stories of its matches into one flat story.

        The best article (``lead_key``) of the story's current part becomes
        the root and every other article points straight at it. A story the
        reader dismissed stays dismissed with the articles that join it.
        Returns the root.
        """
        group = self._group(article, matches)
        current = current_part(group)

        preferences = source_preferences(self.db, article.user_id)
        root = max(current, key=lambda a: lead_key(a, preferences))
        dismissed = any(a.is_dismissed for a in current)
        self._point_at(root, group, dismissed)
        self.db.commit()

        logger.info(
            f"Article {article.id} is in the story of article {root.id} "
            f"({len(group)} articles)"
        )
        return root

    @staticmethod
    def _point_at(root: Article, group: list[Article], dismissed: bool) -> None:
        for member in group:
            if member is root:
                member.is_duplicate = False
                member.duplicate_of_id = None
            else:
                member.is_duplicate = True
                member.duplicate_of_id = root.id
            if dismissed:
                member.is_dismissed = True
                if member.seen_at is None:
                    member.seen_at = utcnow()

    def start_update(self, article: Article, matches: list[Article]) -> None:
        """Bring the stories of the matches back with the article as an update.

        The article leads the story from now on; every other article of the
        story becomes its earlier part. The article points to the newest of
        them, which marks where the earlier part ends: an article rated late
        can have a lower id than the article the reader saw.
        """
        group = self._group(article, matches)
        newest = max((a for a in group if a is not article), key=lambda a: a.id)
        article.update_of_id = newest.id
        self._point_at(article, group, dismissed=False)
        self.db.commit()

        logger.info(
            f"Article {article.id} brings back the story of article {newest.id} "
            f"as an update ({len(group)} articles)"
        )

    def _seen_story_texts(
        self, article: Article, matches: list[Article]
    ) -> list[ArticleText]:
        """What the reader already saw of the stories of the matches: the best
        articles of the current part of each seen story. Empty when the reader
        has seen none of them."""
        group = [a for a in self._group(article, matches) if a is not article]
        by_story: dict[int, list[Article]] = {}
        for a in group:
            by_story.setdefault(a.story_id, []).append(a)
        preferences = source_preferences(self.db, article.user_id)
        compared: list[Article] = []
        for members in by_story.values():
            if seen_articles(members):
                compared.extend(current_part(members))
        compared.sort(key=lambda a: lead_key(a, preferences), reverse=True)
        return [ArticleText.of(a) for a in compared[:MAX_COMPARED_ARTICLES]]

    async def process_article_for_duplicates(
        self, article: Article, judge: UpdateJudge | None = None
    ) -> Article | None:
        """
        Process an article to detect and mark duplicates.

        1. Generates the embedding (English subject line, or title + summary)
        2. Finds similar articles of the same reader
        3. Joins the article and the stories of all matches into one story,
           as a repeat, or as an update when the reader has already seen the
           story and ``judge`` says the article adds something substantially
           new

        Args:
            article: Article to process
            judge: Tells an update from a repeat (one AI call); without it,
                every article joins its story as a repeat

        Returns:
            The root of the story if this article is not its root, None
            otherwise (also when it brought its story back as an update)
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
            embedding = await self.generate_embedding(embedding_text, article.user_id)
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
        similar_articles = self.find_similar_articles(
            article, days_back=STORY_WINDOW_DAYS
        )

        if not similar_articles:
            logger.debug(f"No duplicates found for article {article.id}")
            return None

        matches = [a for a, _ in similar_articles]
        if judge is not None and await self._is_update(article, matches, judge):
            self.start_update(article, matches)
            return None

        root = self.join_story(article, matches)
        return root if root.id != article.id else None

    async def _is_update(
        self, article: Article, matches: list[Article], judge: UpdateJudge
    ) -> bool:
        """Whether the article brings a story the reader has seen back as an
        update. Only a story the reader has seen costs an AI call; whatever
        goes wrong counts as a repeat."""
        try:
            earlier = self._seen_story_texts(article, matches)
            if not earlier:
                return False
            new = ArticleText.of(article)
            # No database connection is held while waiting for the AI
            self.db.commit()
            return await judge(new, earlier) is True
        except Exception as e:
            self.db.rollback()
            logger.error(
                f"Could not tell whether article {article.id} is an update: {e!r}"
            )
            return False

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
