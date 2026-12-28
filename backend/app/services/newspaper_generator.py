import logging
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.newspaper import Newspaper
from app.models.user import User, UserState
from app.services.duplicate_detector import repick_leads_for_user
from app.services.subscriptions import ranking_score

logger = logging.getLogger(__name__)

# Minimum relevance score for articles to appear in newspapers
# Articles below this threshold are considered too low quality
MIN_NEWSPAPER_SCORE = 0.6


class NewspaperGenerator:
    """
    Generates daily newspapers using rule-based curation (no LLM).

    New approach:
    - Select articles from last 24 hours only
    - Exclude duplicates (is_duplicate=True)
    - "Today" section: Best articles across all categories (score-based with diversity)
    - Category sections: Remaining articles by category
    - Opened or dismissed articles leave the front page and stay in their section
    - Articles already shown on screen sort after the ones not shown yet
    """

    def __init__(self, db: Session):
        self.db = db

    async def generate_newspapers_for_all_users(self) -> dict[str, int]:
        """Generate newspapers for all active users."""
        users = self.db.query(User).filter(User.state == UserState.ACTIVE).all()

        results = {"total_users": len(users), "successful": 0, "failed": 0}

        for user in users:
            try:
                await self.generate_newspaper_for_user(user.id)
                results["successful"] += 1
                logger.info(f"Generated newspaper for user {user.id}")
            except Exception as e:
                results["failed"] += 1
                logger.error(
                    f"Failed to generate newspaper for user {user.id}: {str(e)}"
                )

        return results

    async def generate_newspaper_for_user(
        self, user_id: int, target_date: date | None = None
    ) -> Newspaper:
        """
        Generate or update newspaper for a specific user and date.

        New behavior:
        - Only processes articles from last 24 hours
        - Uses rule-based selection (no LLM)
        - Incremental updates during the day
        """

        if target_date is None:
            target_date = datetime.now().date()

        target_date_str = target_date.isoformat()

        # Lead each story with the article the reader prefers now; stories
        # already in a newspaper keep their lead (the page holds still)
        repick_leads_for_user(self.db, user_id)

        # Get existing newspaper if it exists
        existing_newspaper = (
            self.db.query(Newspaper)
            .filter(Newspaper.user_id == user_id, Newspaper.date == target_date)
            .first()
        )

        # Get articles already in today's edition (they stay in it for the day,
        # in their section if they leave the front page)
        # Check both the newspaper structure AND newspaper_appearances field
        existing_article_ids = set()
        if existing_newspaper:
            existing_article_ids.update(existing_newspaper.structure.get("today", []))
            for cat_articles in existing_newspaper.structure.get(
                "categories", {}
            ).values():
                existing_article_ids.update(cat_articles)

        # Also check for articles that have newspaper_appearances for today
        # (in case newspaper structure and appearances are out of sync)
        articles_with_appearances = (
            self.db.query(Article.id)
            .filter(
                Article.user_id == user_id,
                Article.newspaper_appearances.isnot(None),
            )
            .all()
        )

        for (article_id,) in articles_with_appearances:
            article = self.db.query(Article).filter(Article.id == article_id).first()
            if (
                article
                and article.newspaper_appearances
                and target_date_str in article.newspaper_appearances
            ):
                existing_article_ids.add(article_id)

        logger.info(
            f"Existing newspaper has {len(existing_article_ids)} articles for {target_date}"
        )

        # Get user's active (non-deleted) categories (ordered by display_order)
        categories = (
            self.db.query(Category)
            .filter(Category.user_id == user_id, Category.is_deleted.is_(False))
            .order_by(Category.display_order)
            .all()
        )

        # Curate articles using rule-based algorithm
        # Pass existing article IDs so they are preserved
        newspaper_structure = self._curate_articles_rule_based(
            categories, existing_newspaper, target_date, existing_article_ids
        )

        # Save newspaper (create or update)
        newspaper = self._create_or_update_newspaper(
            user_id, target_date, newspaper_structure
        )

        return newspaper

    def _curate_articles_rule_based(
        self,
        categories: list[Category],
        existing_newspaper: Newspaper | None = None,
        target_date: date | None = None,
        existing_article_ids: set = None,
    ) -> dict:
        """
        Rule-based curation algorithm.

        Process:
        1. Keep all articles already in today's edition
        2. Fetch eligible articles from last 24 hours
        3. Apply base filters: score threshold, not read if previously appeared
        4. Distribute articles between Today and category sections based on quality

        "Today" Section Rules:
        - Best articles from each category (score-based selection)
        - Never an article that was opened or dismissed
        - Articles already shown on screen after the ones not shown yet
        - Quality-based scaling: 3-9 articles per category depending on scores
        - Higher quality categories get more articles on Today page
        - Not yet shown articles first, then sorted by score

        Category Sections:
        - All remaining eligible articles (not in Today)
        - Sorted: still open before opened or dismissed, not yet shown before
          shown, then score DESC
        - No article appears in both "Today" and category section

        Important: Articles already in today's edition stay in it for the
        day; they can only move between "today" and category sections.
        """

        structure = {"today": [], "categories": {}}

        if existing_article_ids is None:
            existing_article_ids = set()

        # Get user_id from categories
        user_id = categories[0].user_id if categories else None

        if user_id is None:
            logger.info("No categories available")
            return structure

        # STEP 1: Fetch ALL eligible articles from last 24 hours
        date_threshold = utcnow() - timedelta(hours=24)

        # Fetch articles from last 24 hours
        recent_articles = (
            self.db.query(Article)
            .filter(
                Article.user_id == user_id,
                Article.is_duplicate.is_(False),
                Article.created_at >= date_threshold,
                Article.summary.isnot(None),  # Must be processed
            )
            .all()
        )

        # Also fetch articles already in today's edition (they must be preserved)
        if target_date is None:
            target_date = datetime.now().date()
        target_date_str = target_date.isoformat()

        existing_articles = []
        if existing_article_ids:
            existing_articles = (
                self.db.query(Article)
                .filter(
                    Article.user_id == user_id,
                    Article.id.in_(existing_article_ids),
                )
                .all()
            )
            logger.info(
                f"Preserving {len(existing_articles)} articles already in today's edition"
            )

        # Combine: recent + existing (avoid duplicates)
        all_articles_dict = {a.id: a for a in recent_articles}
        for a in existing_articles:
            if a.id not in all_articles_dict:
                all_articles_dict[a.id] = a

        all_articles = list(all_articles_dict.values())
        logger.info(
            f"Processing {len(all_articles)} total articles ({len(recent_articles)} recent + {len(existing_articles)} existing)"
        )

        # STEP 2: Apply base filters
        # - Must meet minimum score threshold (OR be already in today's edition)
        # - Exclude articles that appeared in PREVIOUS editions AND are now read

        eligible_articles = []
        for a in all_articles:
            # Always include articles already in today's edition (never remove them)
            if a.id in existing_article_ids:
                eligible_articles.append(a)
                continue

            # For new articles: check score threshold
            score = a.adjusted_relevance_score or a.relevance_score or 0.0
            if score < MIN_NEWSPAPER_SCORE:
                continue

            # Exclude articles that appeared in PREVIOUS editions (not today) and are read
            if a.newspaper_appearances and a.is_read:
                # Get all dates this article appeared in (excluding today)
                previous_dates = [
                    d for d in a.newspaper_appearances.keys() if d != target_date_str
                ]
                if previous_dates:
                    # Article appeared in previous editions and is now read - exclude it
                    continue

            eligible_articles.append(a)

        logger.info(
            f"After filtering: {len(eligible_articles)} eligible articles "
            f"(score >= {MIN_NEWSPAPER_SCORE}, not previously read)"
        )

        if not eligible_articles:
            logger.info("No eligible articles for newspaper")
            return structure

        # STEP 3: Group eligible articles by category
        articles_by_category = {}
        articles_uncategorized = []

        for article in eligible_articles:
            if article.category_id:
                if article.category_id not in articles_by_category:
                    articles_by_category[article.category_id] = []
                articles_by_category[article.category_id].append(article)
            else:
                articles_uncategorized.append(article)

        def left_front_page(a: Article) -> bool:
            """Opened or dismissed: it goes to its section, not the front page."""
            return bool(a.is_read or a.is_dismissed)

        # Sort articles within each category by score (descending); a
        # paywalled article the reader does not subscribe to is demoted
        for cat_id in articles_by_category:
            articles_by_category[cat_id] = sorted(
                articles_by_category[cat_id], key=ranking_score, reverse=True
            )

        # Sort uncategorized articles by score
        articles_uncategorized = sorted(
            articles_uncategorized, key=ranking_score, reverse=True
        )

        # STEP 4: Select articles for Today section based on quality tiers
        today_articles = []

        for cat in categories:
            if cat.id not in articles_by_category:
                continue

            cat_articles = [
                a for a in articles_by_category[cat.id] if not left_front_page(a)
            ]
            if not cat_articles:
                continue

            # Determine quality tier based on best article score
            best_score = max(
                (a.adjusted_relevance_score or a.relevance_score or 0.0)
                for a in cat_articles
            )

            # Quality-based scaling:
            # 0.9+: exceptional quality → take up to 9 articles
            # 0.8-0.9: high quality → take up to 6 articles
            # 0.7-0.8: good quality → take up to 4 articles
            # 0.6-0.7: acceptable quality → take up to 3 articles
            if best_score >= 0.9:
                max_for_today = 9
            elif best_score >= 0.8:
                max_for_today = 6
            elif best_score >= 0.7:
                max_for_today = 4
            else:  # 0.6-0.7
                max_for_today = 3

            # Take best N articles for Today
            num_for_today = min(max_for_today, len(cat_articles))
            today_articles.extend(cat_articles[:num_for_today])

            logger.debug(
                f"Category '{cat.slug}': {len(cat_articles)} eligible articles, "
                f"best score={best_score:.2f}, taking {num_for_today} for Today"
            )

        # Add top uncategorized articles to Today (up to 5)
        articles_uncategorized = [
            a for a in articles_uncategorized if not left_front_page(a)
        ]
        if articles_uncategorized:
            num_uncategorized_today = min(5, len(articles_uncategorized))
            today_articles.extend(articles_uncategorized[:num_uncategorized_today])
            logger.debug(
                f"Uncategorized: {len(articles_uncategorized)} articles, "
                f"taking {num_uncategorized_today} for Today"
            )

        # Sort Today articles: not yet shown first, then by score
        # (paywalled articles the reader does not subscribe to demoted)
        today_articles = sorted(
            today_articles,
            key=lambda a: (
                bool(a.is_shown),  # False (not shown yet) sorts before True
                -ranking_score(a),  # Descending score, paywalled demoted
            ),
        )

        structure["today"] = [a.id for a in today_articles]
        logger.info(f"Today section: {len(today_articles)} articles")

        # STEP 5: Distribute remaining articles to category sections
        today_article_ids = set(structure["today"])

        for category in categories:
            cat_slug = category.slug

            if category.id not in articles_by_category:
                structure["categories"][cat_slug] = []
                continue

            # Get articles for this category that are NOT in Today
            cat_remaining = [
                a
                for a in articles_by_category[category.id]
                if a.id not in today_article_ids
            ]

            # Sort: still open first, not yet shown first, then by score
            cat_remaining = sorted(
                cat_remaining,
                key=lambda a: (
                    left_front_page(a),
                    bool(a.is_shown),
                    -ranking_score(a),
                ),
            )

            structure["categories"][cat_slug] = [a.id for a in cat_remaining]

            if cat_remaining:
                logger.debug(
                    f"Category '{cat_slug}' section: {len(cat_remaining)} articles"
                )

        return structure

    def _create_or_update_newspaper(
        self, user_id: int, target_date: date, structure: dict
    ) -> Newspaper:
        """Create or update newspaper for the given date."""

        # Check if newspaper already exists for this date
        existing = (
            self.db.query(Newspaper)
            .filter(Newspaper.user_id == user_id, Newspaper.date == target_date)
            .first()
        )

        target_date_str = target_date.isoformat()

        # Track which articles appear in which sections
        article_section_map = {}

        # Collect all articles and their sections
        if "today" in structure:
            for article_id in structure["today"]:
                article_section_map[article_id] = "today"

        if "categories" in structure:
            for section_slug, article_ids in structure["categories"].items():
                for article_id in article_ids:
                    # Only track if not already in "today" (today takes priority)
                    if article_id not in article_section_map:
                        article_section_map[article_id] = section_slug

        # Update newspaper_appearances for all articles in this edition
        for article_id, section in article_section_map.items():
            article = self.db.query(Article).filter(Article.id == article_id).first()
            if article:
                appearances = article.newspaper_appearances or {}
                appearances[target_date_str] = section
                article.newspaper_appearances = appearances
                # Mark as modified for SQLAlchemy to detect JSON change
                from sqlalchemy.orm.attributes import flag_modified

                flag_modified(article, "newspaper_appearances")
                logger.debug(
                    f"Tracked article {article_id} in section '{section}' for {target_date_str}"
                )

        if existing:
            # Update existing newspaper
            existing.structure = structure
            existing.updated_at = utcnow()
            self.db.commit()
            self.db.refresh(existing)
            logger.info(f"Updated newspaper for user {user_id}, date {target_date}")
            return existing
        else:
            # Create new newspaper
            newspaper = Newspaper(
                user_id=user_id, date=target_date, structure=structure
            )
            self.db.add(newspaper)
            self.db.commit()
            self.db.refresh(newspaper)
            logger.info(f"Created newspaper for user {user_id}, date {target_date}")
            return newspaper
