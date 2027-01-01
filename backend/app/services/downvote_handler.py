import json
import logging

import numpy as np
from sklearn.cluster import KMeans
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.article import Article, with_texts
from app.services import ai_usage
from app.services.llm_client import create_chat_client

logger = logging.getLogger(__name__)

# The prototypes last computed per reader, with the down-votes they were
# computed from (id and time of the last change of each). Clustering all
# down-votes again for every newspaper would cost more the more a reader
# votes down; as long as these are the same, the result is the same.
_prototype_cache: dict[int, tuple[tuple, int, list[np.ndarray]]] = {}


def warm_prototypes() -> int:
    """Compute the down-vote prototypes of every active reader, so that the
    first newspaper after a start does not wait for them. Runs in the
    background at startup, in a session of its own; returns the readers done."""
    from app.core.database import SessionLocal
    from app.models.user import User, UserState

    db = SessionLocal()
    try:
        user_ids = [
            user_id
            for (user_id,) in db.query(User.id).filter(User.state == UserState.ACTIVE)
        ]
        for user_id in user_ids:
            DownvoteHandler(db, user_id).get_prototypes()
        return len(user_ids)
    except Exception as e:
        logger.warning(f"Could not prepare the down-vote prototypes: {e!r}")
        return 0
    finally:
        db.close()


class DownvoteHandler:
    """
    Handles downvote-based content filtering using embedding similarity.

    Uses prototype vectors (cluster centroids) to efficiently match new articles
    against downvoted content without exploding token costs or memory usage.
    """

    def __init__(self, db: Session, user_id: int):
        self.db = db
        self.user_id = user_id
        self._client = None
        self._prototypes: list[np.ndarray] | None = None
        self._downvote_count: int = 0

    @property
    def client(self):
        """The AI client, made only when an explanation is asked for."""
        if self._client is None:
            self._client = create_chat_client()
        return self._client

    def _load_downvoted_articles(self) -> list[Article]:
        """Load all downvoted articles with embeddings for this user."""
        return (
            self.db.query(Article)
            .options(*with_texts(Article.title_embedding))
            .filter(
                Article.user_id == self.user_id,
                Article.user_vote == -1,
                Article.title_embedding.isnot(None),
            )
            .all()
        )

    def _downvote_versions(self) -> tuple:
        """The reader's down-votes as (id, time of the last change), read from
        an index alone: whether the prototypes can be reused."""
        return tuple(
            sorted(
                self.db.query(Article.id, Article.updated_at)
                .filter(Article.user_id == self.user_id, Article.user_vote == -1)
                .all()
            )
        )

    def _cached_prototypes(self, force_rebuild: bool = False) -> list[np.ndarray]:
        """The prototypes, computed again only when the down-votes changed."""
        versions = self._downvote_versions()
        cached = _prototype_cache.get(self.user_id)
        if cached is not None and cached[0] == versions and not force_rebuild:
            self._downvote_count = cached[1]
            return list(cached[2])
        prototypes = self._compute_prototypes()
        _prototype_cache[self.user_id] = (
            versions,
            self._downvote_count,
            list(prototypes),
        )
        return prototypes

    def _compute_prototypes(self, max_prototypes: int = 10) -> list[np.ndarray]:
        """
        Compute prototype vectors representing clusters of downvoted content.

        Uses k-means clustering to find representative vectors, reducing
        memory footprint and comparison cost from O(N) to O(k) where k ≈ 10.

        Embeddings of different lengths (left over from another embedding model)
        cannot be compared, so each length gets its own prototypes.
        """
        downvoted = self._load_downvoted_articles()
        self._downvote_count = len(downvoted)

        if not downvoted:
            logger.info(f"User {self.user_id}: No downvoted articles yet")
            return []

        # Parse embeddings from JSON
        embeddings = []
        for article in downvoted:
            try:
                embedding = json.loads(article.title_embedding)
                embeddings.append(embedding)
            except (json.JSONDecodeError, TypeError) as e:
                logger.warning(
                    f"Failed to parse embedding for article {article.id}: {e}"
                )
                continue

        if not embeddings:
            return []

        embeddings_by_length = {}
        for embedding in embeddings:
            embeddings_by_length.setdefault(len(embedding), []).append(embedding)

        prototypes = []
        for group in embeddings_by_length.values():
            prototypes.extend(self._cluster_embeddings(group, max_prototypes))
        return prototypes

    def _cluster_embeddings(
        self, embeddings: list[list[float]], max_prototypes: int
    ) -> list[np.ndarray]:
        """Reduce embeddings of the same length to at most max_prototypes vectors."""
        embeddings_array = np.array(embeddings)

        # If we have fewer articles than max_prototypes, use all as prototypes
        if len(embeddings) <= max_prototypes:
            logger.debug(
                f"User {self.user_id}: Using all {len(embeddings)} downvoted articles as prototypes"
            )
            return [emb for emb in embeddings_array]

        # Use k-means to find representative prototypes
        n_clusters = min(
            max_prototypes, len(embeddings) // 3
        )  # At least 3 articles per cluster
        n_clusters = max(1, n_clusters)  # At least 1 cluster

        logger.debug(
            f"User {self.user_id}: Computing {n_clusters} prototypes from {len(embeddings)} downvoted articles"
        )

        kmeans = KMeans(n_clusters=n_clusters, random_state=42, n_init=10)
        kmeans.fit(embeddings_array)

        return [center for center in kmeans.cluster_centers_]

    def get_prototypes(self, force_rebuild: bool = False) -> list[np.ndarray]:
        """
        Get prototype vectors, computing them if needed.

        Prototypes are kept in memory, and computed again when the reader's
        down-votes change. Call with force_rebuild=True to recompute anyway.
        """
        if self._prototypes is None or force_rebuild:
            self._prototypes = self._cached_prototypes(force_rebuild)
        return self._prototypes

    def cosine_similarity(self, vec1: np.ndarray, vec2: np.ndarray) -> float:
        """Calculate cosine similarity between two vectors."""
        dot_product = np.dot(vec1, vec2)
        norm1 = np.linalg.norm(vec1)
        norm2 = np.linalg.norm(vec2)

        if norm1 == 0 or norm2 == 0:
            return 0.0

        return float(dot_product / (norm1 * norm2))

    def find_most_similar_downvote(
        self, article: Article
    ) -> tuple[float | None, Article | None]:
        """
        Find the most similar downvoted article to the given article.

        Returns:
            (max_similarity, most_similar_article) or (None, None) if no comparison possible
        """
        if not article.title_embedding:
            return None, None

        prototypes = self.get_prototypes()
        if not prototypes:
            return None, None

        # Parse article embedding
        try:
            article_embedding = np.array(json.loads(article.title_embedding))
        except (json.JSONDecodeError, TypeError) as e:
            logger.warning(f"Failed to parse embedding for article {article.id}: {e}")
            return None, None

        # Find maximum similarity to any prototype
        similarities = [
            self.cosine_similarity(article_embedding, prototype)
            for prototype in prototypes
            if prototype.shape == article_embedding.shape
        ]
        if not similarities:
            # All downvoted articles were embedded with another model
            return None, None
        max_similarity = max(similarities)

        # Find the actual most similar downvoted article for reference
        # (We compare to prototypes for performance, but return actual article for context)
        downvoted_articles = self._load_downvoted_articles()
        if not downvoted_articles:
            return max_similarity, None

        most_similar_article = None
        max_actual_similarity = 0.0

        for downvoted in downvoted_articles[:20]:  # Check top 20 for performance
            try:
                downvoted_embedding = np.array(json.loads(downvoted.title_embedding))
                if downvoted_embedding.shape != article_embedding.shape:
                    continue
                similarity = self.cosine_similarity(
                    article_embedding, downvoted_embedding
                )
                if similarity > max_actual_similarity:
                    max_actual_similarity = similarity
                    most_similar_article = downvoted
            except (json.JSONDecodeError, TypeError):
                continue

        return max_similarity, most_similar_article

    def apply_downvote_penalty(self, article: Article) -> bool:
        """
        Adjust article relevance score based on similarity to downvoted content.

        Returns:
            True if penalty was applied, False otherwise
        """
        if not article.relevance_score or not article.title_embedding:
            # No score or embedding to work with
            article.adjusted_relevance_score = article.relevance_score
            article.score_adjustment_reason = None
            return False

        max_similarity, most_similar_article = self.find_most_similar_downvote(article)

        if max_similarity is None:
            # No downvoted articles to compare against
            article.adjusted_relevance_score = article.relevance_score
            article.score_adjustment_reason = None
            return False

        # Apply progressive penalty based on similarity threshold
        # Use configurable thresholds from settings
        SIMILARITY_THRESHOLD = settings.DOWNVOTE_SIMILARITY_THRESHOLD
        MAX_PENALTY = settings.DOWNVOTE_MAX_PENALTY

        if max_similarity > SIMILARITY_THRESHOLD:
            # Scale penalty progressively: at threshold -> penalty ~0, at 1.0 -> MAX_PENALTY
            # Formula: penalty scales from 0 to MAX_PENALTY as similarity goes from threshold to 1.0
            penalty = min(
                MAX_PENALTY,
                (max_similarity - SIMILARITY_THRESHOLD)
                / (1.0 - SIMILARITY_THRESHOLD)
                * MAX_PENALTY,
            )
            adjusted_score = max(0.0, article.relevance_score - penalty)

            # Store adjustment
            article.adjusted_relevance_score = adjusted_score

            # Create brief explanation for UI
            if most_similar_article:
                similar_title = (
                    most_similar_article.llm_title or most_similar_article.title
                )
                article.score_adjustment_reason = (
                    f"Similar to downvoted: '{similar_title[:60]}...' "
                    f"(similarity: {max_similarity:.0%})"
                )
            else:
                article.score_adjustment_reason = (
                    f"Similar to downvoted content (similarity: {max_similarity:.0%})"
                )

            logger.debug(
                f"Article {article.id} penalty: similarity={max_similarity:.3f}, "
                f"penalty={penalty:.3f}, {article.relevance_score:.2f} → {adjusted_score:.2f}"
            )

            return True
        else:
            # Below threshold, no penalty
            article.adjusted_relevance_score = article.relevance_score
            article.score_adjustment_reason = None
            return False

    async def explain_adjustment(self, article: Article) -> dict:
        """
        Generate human-readable explanation of why the score was adjusted.

        Uses LLM to create a natural language explanation by comparing the
        article to the most similar downvoted content. Also extracts key
        similarity points using embedding analysis.

        Returns:
            dict with:
                - explanation: Natural language explanation
                - key_points: List of specific similarity points
                - similarity_score: Numeric similarity (0-1)
                - similar_article_title: Title of most similar downvoted article
        """
        if not article.score_adjustment_reason:
            return {
                "explanation": "No score adjustment was applied to this article.",
                "key_points": [],
                "similarity_score": None,
                "similar_article_title": None,
            }

        max_similarity, most_similar_article = self.find_most_similar_downvote(article)

        if not most_similar_article or max_similarity is None:
            return {
                "explanation": article.score_adjustment_reason,
                "key_points": [],
                "similarity_score": None,
                "similar_article_title": None,
            }

        # Get article content for comparison
        current_title = article.llm_title or article.title
        current_summary = (
            article.llm_summary or article.summary or article.description or ""
        )

        similar_title = most_similar_article.llm_title or most_similar_article.title
        similar_summary = (
            most_similar_article.llm_summary
            or most_similar_article.summary
            or most_similar_article.description
            or ""
        )

        system_prompt = """You are a helpful assistant explaining content filtering decisions to users.

Your task is to explain why an article's relevance score was adjusted downward based on similarity to previously downvoted content.

Be:
- Clear and concise (2-3 sentences max for main explanation)
- Specific about what makes them similar
- Helpful in understanding the filtering logic
- Not judgmental about user preferences

Focus on explaining the SIMILARITY, not criticizing either article.

You will provide:
1. A natural language explanation (2-3 sentences)
2. A list of 3-5 specific key similarity points (short phrases)"""

        user_prompt = f"""The user downvoted this article in the past:

Title: {similar_title}
Summary: {similar_summary[:300]}

Now they received this new article:

Title: {current_title}
Summary: {current_summary[:300]}

The system detected {max_similarity:.0%} similarity and reduced the relevance score from {article.relevance_score:.2f} to {article.adjusted_relevance_score:.2f}.

Provide a JSON response with:
1. "explanation": 2-3 sentences explaining why these articles are similar
2. "key_points": array of 3-5 specific similarity points (e.g., "Same company/topic", "Similar technology focus", "Related policy discussion")

Be specific about the common themes, topics, angles, or entities they share."""

        try:
            response = await self.client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={"type": "json_object"},
            )
            ai_usage.record_tokens(
                self.db.get_bind(), self.user_id, getattr(response, "usage", None)
            )

            result_text = response.choices[0].message.content.strip()
            result = json.loads(result_text)

            explanation = result.get("explanation", "")
            key_points = result.get("key_points", [])

            logger.info(
                f"Generated explanation for article {article.id} with {len(key_points)} key points"
            )

            return {
                "explanation": explanation,
                "key_points": key_points,
                "similarity_score": max_similarity,
                "similar_article_title": similar_title,
            }

        except Exception as e:
            logger.error(f"Failed to generate explanation: {e}")
            # Fallback to simple explanation
            return {
                "explanation": (
                    f"This article was scored lower because it's {max_similarity:.0%} similar "
                    f"to '{similar_title[:60]}...', which you previously downvoted. "
                    f"Both articles appear to cover related topics or themes."
                ),
                "key_points": [
                    "Similar to previously downvoted content",
                    f"{max_similarity:.0%} embedding similarity",
                ],
                "similarity_score": max_similarity,
                "similar_article_title": similar_title,
            }

    def rebuild_prototypes(self) -> int:
        """
        Force rebuild of prototype vectors.

        Call this after new downvotes to update the filtering model.

        Returns:
            Number of downvoted articles used to build prototypes
        """
        self._prototypes = None
        self.get_prototypes(force_rebuild=True)
        return self._downvote_count
