import asyncio
import logging
from collections.abc import Iterable
from datetime import date, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core.clock import local_day_start, utcnow
from app.models.article import Article
from app.models.category import Category
from app.models.newspaper import Newspaper
from app.models.user import User, UserState
from app.services.duplicate_detector import repick_leads_for_user
from app.services.source_preference import source_preferences
from app.services.stories import Story, load_stories, story_language
from app.services.widening import (
    WIDEN_MIN_SCORE,
    WIDEN_OFF,
    DownvoteGuard,
    widen_view,
    widening_count,
)

logger = logging.getLogger(__name__)

# Minimum relevance score for articles to appear in newspapers
# Articles below this threshold are considered too low quality
MIN_NEWSPAPER_SCORE = 0.6


class NewspaperGenerator:
    """
    Generates daily newspapers using rule-based curation (no LLM).

    New approach:
    - Select articles from last 24 hours only
    - One story per subject: only the lead of each story is listed
    - "Today" section: Best articles across all categories (score-based with diversity)
    - Category sections: Remaining articles by category
    - Seen, opened or dismissed articles leave the front page the next time
      it is put together and stay at the bottom of their section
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
        """Put the edition together in a worker thread.

        Putting it together is database work only; on the event loop it would
        hold up every other request (status, menu counts) until it is done.
        The session is not used by anything else while this is awaited.
        """
        return await asyncio.to_thread(
            self.build_newspaper_for_user, user_id, target_date
        )

    def build_newspaper_for_user(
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

        # The sources the reader prefers, worked out once for the whole build
        preferences = source_preferences(self.db, user_id)

        # Lead each story with the article the reader prefers now; stories
        # already in a newspaper keep their lead (the page holds still)
        repick_leads_for_user(self.db, user_id, preferences=preferences)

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
        # One query, whatever the number of articles kept: only the ids of
        # the articles whose appearances name this date. Placing an article in
        # an edition changes its row, so only rows changed since the day
        # before the edition's day can name it. The index on the reader, the
        # time of the last change and the appearances answers this without
        # reading any article's row.
        changed_since = local_day_start(target_date - timedelta(days=1))
        appearing_today = (
            self.db.query(Article.id)
            .filter(
                Article.user_id == user_id,
                Article.updated_at >= changed_since,
                Article.newspaper_appearances[target_date_str].as_string().isnot(None),
            )
            .all()
        )
        existing_article_ids.update(article_id for (article_id,) in appearing_today)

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
            user_id,
            categories,
            existing_newspaper,
            target_date,
            existing_article_ids,
            preferences,
        )

        # Save newspaper (create or update)
        newspaper = self._create_or_update_newspaper(
            user_id, target_date, newspaper_structure
        )

        return newspaper

    def _curate_articles_rule_based(
        self,
        user_id: int,
        categories: list[Category],
        existing_newspaper: Newspaper | None = None,
        target_date: date | None = None,
        existing_article_ids: set = None,
        preferences: dict[int, int] | None = None,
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
        - A fixed number of places per category: 3-9 depending on the best
          score of its stories that were not opened or dismissed, seen ones
          included, so a second look finds as many stories as the first
        - Stories not yet seen fill the places first, then stories that were
          only seen (on screen for a moment) on the edition's day, each the
          best first: new stories push the lowest rated seen ones off
        - Never a story that was opened or dismissed, and never one that was
          seen, opened or dismissed on an earlier day: with few new stories
          Today is shorter
        - Sorted: not yet seen first, then seen, each by importance

        Category Sections:
        - All remaining eligible articles (not in Today)
        - Sorted: not yet seen first, then seen, then opened or dismissed;
          each by importance
        - No article appears in both "Today" and category section

        Important: Stories already in today's edition stay in it for the
        day; they can only move between "today" and category sections. Their
        lead stays, also when an article joins the story or the reader's
        preferred sources change.
        """

        structure = {"today": [], "categories": {}, "widening": []}

        if existing_article_ids is None:
            existing_article_ids = set()

        # STEP 1: Fetch ALL articles from last 24 hours, members of stories too
        date_threshold = utcnow() - timedelta(hours=24)

        recent_articles = (
            self.db.query(Article)
            .filter(
                Article.user_id == user_id,
                Article.created_at >= date_threshold,
                Article.summary.isnot(None),  # Must be processed
            )
            .all()
        )

        # Also fetch articles already in today's edition (they must be preserved)
        if target_date is None:
            target_date = datetime.now().date()
        target_date_str = target_date.isoformat()
        # What the reader dealt with before the edition's day (the server's
        # local day) stays out of it
        day_start = local_day_start(target_date)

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

        # One story per subject: the edition lists only the lead of each story,
        # chosen with the reader's story language
        stories = load_stories(
            self.db,
            user_id,
            [*recent_articles, *existing_articles],
            story_language(self.db, user_id),
            preferences=(
                preferences
                if preferences is not None
                else source_preferences(self.db, user_id)
            ),
            edition_date=target_date_str,
        )
        existing_story_ids = {a.story_id for a in existing_articles}

        # Loosely related stories already on Today stay there like any other
        # story, with two exceptions. Down-votes win: one that is now similar
        # to the reader's down-votes leaves the edition, and so do all of them
        # when the reader set ``widen_view`` to off. Opened or dismissed, or
        # seen on an earlier day, one goes to its section like any other story. Only seen, one keeps its
        # place until a new loosely related story needs it.
        widen_choice = widen_view(self.db, user_id)
        downvotes = DownvoteGuard(self.db, user_id)
        placed_widening_ids = set(
            existing_newspaper.structure.get("widening", [])
            if existing_newspaper
            else []
        )
        # The stories the guard may be asked about: those placed as loosely
        # related, and those scored in the band
        for story in stories.values():
            if WIDEN_MIN_SCORE <= story.score < MIN_NEWSPAPER_SCORE or any(
                a.id in placed_widening_ids for a in story.members
            ):
                downvotes.expect(story.members)
        kept_widening: list[Story] = []
        widening_story_ids: set[int] = set()
        for story in stories.values():
            if not any(a.id in placed_widening_ids for a in story.members):
                continue
            rejected = downvotes.rejects(story.members)
            if (
                story.opened_or_dismissed or story.left_front_page_before(day_start)
            ) and not rejected:
                continue  # it goes to its section, as a regular story
            widening_story_ids.add(story.id)
            if widen_choice == WIDEN_OFF or rejected:
                self._leave_edition(story, target_date_str)
            else:
                kept_widening.append(story)
        logger.info(
            f"Processing {len(stories)} stories ({len(recent_articles)} recent + "
            f"{len(existing_articles)} existing articles)"
        )

        # STEP 2: Apply base filters
        # - Must meet minimum score threshold (OR be already in today's edition)
        # - Exclude stories that were seen, opened or dismissed before the
        #   edition's day: they are neither on Today nor in a section. A story
        #   that came back as an update counts from the update on.
        eligible_stories = []
        for story in stories.values():
            if story.id in widening_story_ids:
                continue  # widening stories are only placed on Today
            # Always include stories already in today's edition (never drop them)
            if story.id in existing_story_ids:
                eligible_stories.append(story)
                continue

            if story.score < MIN_NEWSPAPER_SCORE:
                continue

            if story.left_front_page_before(day_start):
                continue

            eligible_stories.append(story)

        logger.info(
            f"After filtering: {len(eligible_stories)} eligible stories "
            f"(score >= {MIN_NEWSPAPER_SCORE}, not dealt with on an earlier day)"
        )

        if not eligible_stories and not kept_widening:
            logger.info("No eligible articles for newspaper")
            return structure

        # STEP 3: Group eligible stories by the category of their lead
        stories_by_category: dict[int, list[Story]] = {}
        stories_uncategorized: list[Story] = []

        # A story whose section is missing or deleted counts as one without a
        # section (its article keeps the stored section, so a restored section
        # gets its stories back)
        active_category_ids = {c.id for c in categories}

        for story in eligible_stories:
            if story.lead.category_id in active_category_ids:
                stories_by_category.setdefault(story.lead.category_id, []).append(story)
            else:
                stories_uncategorized.append(story)

        # Sort stories within each category by importance (descending): the
        # rating (a paywalled article the reader does not subscribe to is
        # demoted), a little more for each further source, then more sources
        def by_importance(story: Story) -> tuple[float, int]:
            return story.importance_key

        for cat_id in stories_by_category:
            stories_by_category[cat_id].sort(key=by_importance, reverse=True)
        stories_uncategorized.sort(key=by_importance, reverse=True)

        # STEP 4: Select stories for Today section based on quality tiers.
        # The number of places comes from every story that may be on Today
        # (not opened or dismissed, not seen on an earlier day); stories not yet seen take them first, the best first,
        # and seen ones fill what is left, the best first. A story below the
        # score threshold (one already in the edition, such as a loosely
        # related story that was pushed off) stays in its section only.
        today_stories: list[Story] = []
        place_count = 0

        def for_today(candidates: list[Story]) -> list[Story]:
            return [
                s
                for s in candidates
                if not s.opened_or_dismissed
                and not s.left_front_page_before(day_start)
                and s.score >= MIN_NEWSPAPER_SCORE
            ]

        def fill_places(candidates: list[Story], places: int) -> list[Story]:
            unseen = [s for s in candidates if not s.left_front_page]
            seen = [s for s in candidates if s.left_front_page]
            picked = unseen[:places]
            return picked + seen[: places - len(picked)]

        def places_for(group: list[Story]) -> int:
            # Quality-based scaling by the best story score:
            # 0.9+: exceptional quality → take up to 9 stories
            # 0.8-0.9: high quality → take up to 6 stories
            # 0.7-0.8: good quality → take up to 4 stories
            # 0.6-0.7: acceptable quality → take up to 3 stories
            best_score = max(s.score for s in group)
            if best_score >= 0.9:
                max_for_today = 9
            elif best_score >= 0.8:
                max_for_today = 6
            elif best_score >= 0.7:
                max_for_today = 4
            else:  # 0.6-0.7
                max_for_today = 3
            return min(max_for_today, len(group))

        for cat in categories:
            if cat.id not in stories_by_category:
                continue

            cat_stories = for_today(stories_by_category[cat.id])
            if not cat_stories:
                continue

            best_score = max(s.score for s in cat_stories)
            num_for_today = places_for(cat_stories)
            place_count += num_for_today
            today_stories.extend(fill_places(cat_stories, num_for_today))

            logger.debug(
                f"Category '{cat.slug}': {len(cat_stories)} eligible stories, "
                f"best score={best_score:.2f}, taking {num_for_today} for Today"
            )

        # Add top uncategorized stories to Today (up to 5)
        stories_uncategorized = for_today(stories_uncategorized)
        if stories_uncategorized:
            if categories:
                num_uncategorized_today = min(5, len(stories_uncategorized))
            else:
                # Sections are optional: without any, all stories are one
                # group with the places a section would get
                num_uncategorized_today = places_for(stories_uncategorized)
            place_count += num_uncategorized_today
            today_stories.extend(
                fill_places(stories_uncategorized, num_uncategorized_today)
            )
            logger.debug(
                f"Uncategorized: {len(stories_uncategorized)} stories, "
                f"taking {num_uncategorized_today} for Today"
            )

        # Add loosely related stories (score band 0.4-0.6) to Today. Their
        # share follows the number of places, so it stays steady when the
        # reader has looked. New ones take a seen one's place, the lowest
        # rated seen one first; a seen one pushed off goes to its section.
        widening_places = widening_count(widen_choice, place_count)
        kept_unseen = [s for s in kept_widening if not s.left_front_page]
        kept_seen = sorted(
            (s for s in kept_widening if s.left_front_page),
            key=by_importance,
            reverse=True,
        )
        new_widening = self._pick_widening(
            stories.values(),
            existing_story_ids,
            widen_choice,
            widening_places - len(kept_unseen),
            downvotes,
        )
        seen_places = max(0, widening_places - len(kept_unseen) - len(new_widening))
        widening = kept_unseen + new_widening + kept_seen[:seen_places]
        for story in kept_seen[seen_places:]:
            if story.lead.category_id in active_category_ids:
                stories_by_category.setdefault(story.lead.category_id, []).append(story)
        structure["widening"] = [s.lead.id for s in widening]
        today_stories.extend(widening)

        # Sort Today: not yet seen first, then seen, each by importance. The
        # page sizes its cards by this order: the first story is the lead
        # headline.
        today_stories.sort(
            key=lambda s: (s.left_front_page, -s.importance, -s.source_count)
        )

        structure["today"] = [s.lead.id for s in today_stories]
        logger.info(f"Today section: {len(today_stories)} stories")

        # STEP 5: Distribute remaining stories to category sections
        today_story_ids = {s.id for s in today_stories}

        for category in categories:
            cat_slug = category.slug

            # Stories of this category that are NOT in Today
            cat_remaining = [
                s
                for s in stories_by_category.get(category.id, [])
                if s.id not in today_story_ids
            ]

            # Sort: not yet seen first, then seen, then opened or dismissed,
            # each by importance
            cat_remaining.sort(
                key=lambda s: (
                    s.left_front_page,
                    s.opened_or_dismissed,
                    -s.importance,
                    -s.source_count,
                )
            )

            structure["categories"][cat_slug] = [s.lead.id for s in cat_remaining]

            if cat_remaining:
                logger.debug(
                    f"Category '{cat_slug}' section: {len(cat_remaining)} stories"
                )

        return structure

    @staticmethod
    def _pick_widening(
        stories: Iterable[Story],
        existing_story_ids: set[int],
        choice: str,
        count: int,
        downvotes: DownvoteGuard,
    ) -> list[Story]:
        """New loosely related stories for Today: scored in the band, still open (a story of a deleted section counts as
        one without a section), and not like anything the reader voted down. The best first."""
        if choice == WIDEN_OFF or count <= 0:
            return []
        candidates = sorted(
            (
                s
                for s in stories
                if s.id not in existing_story_ids
                and WIDEN_MIN_SCORE <= s.score < MIN_NEWSPAPER_SCORE
                and not s.left_front_page
            ),
            key=lambda s: s.importance_key,
            reverse=True,
        )
        picked = []
        for story in candidates:
            if len(picked) == count:
                break
            if not downvotes.rejects(story.members):
                picked.append(story)
        logger.info(f"Loosely related stories: {len(picked)} added ({choice})")
        return picked

    @staticmethod
    def _leave_edition(story: Story, target_date_str: str) -> None:
        """Takes a widening story out of today's edition for good."""
        for a in story.members:
            appearances = dict(a.newspaper_appearances or {})
            if appearances.pop(target_date_str, None) is not None:
                a.newspaper_appearances = appearances
                flag_modified(a, "newspaper_appearances")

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
        # The articles are loaded in bulk (most are in the session already)
        articles_by_id: dict[int, Article] = {}
        ids = list(article_section_map)
        for i in range(0, len(ids), 500):
            for article in (
                self.db.query(Article)
                .filter(Article.user_id == user_id, Article.id.in_(ids[i : i + 500]))
                .all()
            ):
                articles_by_id[article.id] = article
        for article_id, section in article_section_map.items():
            article = articles_by_id.get(article_id)
            if article:
                appearances = dict(article.newspaper_appearances or {})
                if appearances.get(target_date_str) == section:
                    continue  # already recorded: the row stays as it is
                appearances[target_date_str] = section
                article.newspaper_appearances = appearances
                # Mark as modified for SQLAlchemy to detect JSON change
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
            try:
                with self.db.begin_nested():
                    self.db.add(newspaper)
            except IntegrityError:
                # Another request (a second tab) created it at the same moment
                newspaper = (
                    self.db.query(Newspaper)
                    .filter(Newspaper.user_id == user_id, Newspaper.date == target_date)
                    .one()
                )
                newspaper.structure = structure
                newspaper.updated_at = utcnow()
            self.db.commit()
            self.db.refresh(newspaper)
            logger.info(f"Created newspaper for user {user_id}, date {target_date}")
            return newspaper
